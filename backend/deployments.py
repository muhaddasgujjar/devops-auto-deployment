"""Project deployments: request a built image, deployer leases, ordered stages, one live version per project."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.builds import BuildNotFound
from backend.projects import ProjectNotFound
from backend.secrets_store import SecretService, SecretsUnavailable, SecretUnreadable
from backend.service import Conflict

ACTIVE = ('queued', 'applying', 'verifying')
TERMINAL = ('live', 'failed', 'rolled_back', 'superseded')
NEXT = {'applying': {'verifying'}, 'verifying': {'live'}}
LEASE_SECONDS = 120
MAX_LOG_LINES = 5000
SETTINGS = ('port', 'health_path', 'readiness_path', 'replicas', 'cpu_millicores', 'memory_mib', 'env',
            'check_path', 'max_error_percent', 'max_p95_ms')


class DeploymentNotFound(LookupError):
    pass


def public(row):
    return {key: value for key, value in dict(row).items() if key != 'lease_id'}


class DeploymentService:
    def __init__(self, service):
        self.db, self.t = service.db, service.t
        self.secrets = SecretService(service)

    def _settings(self, conn, slug, lock=False):
        table = self.t('project_settings')
        query = select(table).where(table.c.slug == slug)
        row = conn.execute(query.with_for_update() if lock else query).mappings().first()
        if row is None:
            raise ProjectNotFound(slug)
        return row

    def _get(self, conn, slug, number, lock=False):
        table = self.t('project_deployments')
        query = select(table).where(table.c.project == slug, table.c.number == number)
        row = conn.execute(query.with_for_update() if lock else query).mappings().first()
        if row is None:
            raise DeploymentNotFound(f'{slug}#{number}')
        return dict(row)

    def _live(self, conn, slug):
        table = self.t('project_deployments')
        row = conn.execute(select(table).where(table.c.project == slug, table.c.state == 'live')).mappings().first()
        return dict(row) if row else None

    def _log(self, conn, item, entries):
        room = MAX_LOG_LINES - item['log_lines']
        if room <= 0 or not entries:
            return
        if len(entries) > room:
            entries = entries[:room - 1] + [('finished', 'warning', f'Log limit of {MAX_LOG_LINES} lines reached; further output omitted.')]
        conn.execute(self.t('project_deployment_logs').insert(), [
            {'deployment_id': item['id'], 'seq': item['log_lines'] + i + 1, 'stage': s, 'stream': k, 'line': l[:2000]}
            for i, (s, k, l) in enumerate(entries)])
        item['log_lines'] += len(entries)

    # ------------------------------------------------------------------ people
    def request(self, slug, build_number, actor):
        table, builds = self.t('project_deployments'), self.t('project_builds')
        try:
            with self.db.engine.begin() as conn:
                settings = self._settings(conn, slug, lock=True)
                if settings['state'] != 'active':
                    raise Conflict('Archived projects cannot be deployed')
                build = conn.execute(select(builds).where(builds.c.project == slug, builds.c.number == build_number)).mappings().first()
                if build is None:
                    raise BuildNotFound(f'{slug}#{build_number}')
                if build['state'] != 'succeeded':
                    raise Conflict(f"Build #{build_number} did not succeed ({build['state']}); only successful builds can be deployed")
                if '@sha256:' not in (build['image'] or ''):
                    raise Conflict(f'Build #{build_number} was not pushed to a registry. Deployment needs a registry image: '
                                   'configure the builder with a registry and push, then build again.')
                active = conn.scalar(select(table.c.number).where(table.c.project == slug, table.c.state.in_(ACTIVE)))
                if active is not None:
                    raise Conflict(f'Deployment #{active} is still in progress for this project; wait for it to finish')
                live = self._live(conn, slug)
                # Pin the exact secret versions: a later change or rollback never silently swaps values under this deployment.
                secret_ids = self.secrets.current_ids(conn, slug)
                if (live and live['build_id'] == build['id'] and live['settings_version'] == settings['version']
                        and (live['settings'].get('secrets') or {}) == secret_ids):
                    raise Conflict(f'Build #{build_number} with the current settings and secrets is already live')
                number = (conn.scalar(select(func.max(table.c.number)).where(table.c.project == slug)) or 0) + 1
                item = {'id': str(uuid.uuid4()), 'project': slug, 'number': number, 'build_id': build['id'], 'build_number': build_number,
                        'image': build['image'], 'state': 'queued', 'settings': {**{k: settings[k] for k in SETTINGS}, 'secrets': secret_ids},
                        'settings_version': settings['version'], 'previous_id': live['id'] if live else None,
                        'requested_by': actor, 'log_lines': 0}
                conn.execute(table.insert().values(**item))
                self._log(conn, item, [('queued', 'system', f"Deployment #{number} of build #{build_number} queued by {actor} "
                                        f"(settings v{settings['version']}, {len(secret_ids)} secret(s), {settings['replicas']} replica(s), port {settings['port']})."
                                        + (f" Currently live: deployment #{live['number']} (build #{live['build_number']})." if live else ' First deployment.'))])
                conn.execute(table.update().where(table.c.id == item['id']).values(log_lines=item['log_lines']))
                conn.execute(self.t('project_audit').insert().values(project=slug, action='deploy_requested', version=settings['version'],
                                                                     actor=actor, data={'deployment': number, 'build': build_number}))
                return public(self._get(conn, slug, number))
        except IntegrityError:
            raise Conflict('Another deployment was started for this project at the same time; refresh and try again')

    def list(self, slug, limit=50):
        table = self.t('project_deployments')
        with self.db.engine.connect() as conn:
            self._settings(conn, slug)
            return [public(x) for x in conn.execute(select(table).where(table.c.project == slug).order_by(table.c.number.desc()).limit(limit)).mappings()]

    def get(self, slug, number):
        with self.db.engine.connect() as conn:
            return public(self._get(conn, slug, number))

    def logs(self, slug, number, after=0, limit=500):
        table = self.t('project_deployment_logs')
        with self.db.engine.connect() as conn:
            item = self._get(conn, slug, number)
            lines = [dict(x) for x in conn.execute(select(table.c.seq, table.c.stage, table.c.stream, table.c.line, table.c.created_at)
                     .where(table.c.deployment_id == item['id'], table.c.seq > after).order_by(table.c.seq).limit(limit)).mappings()]
            return {'state': item['state'], 'total': item['log_lines'], 'lines': lines}

    # ------------------------------------------------------------------ deployer service
    def claim(self, actor):
        table, now = self.t('project_deployments'), datetime.now(timezone.utc)
        with self.db.engine.begin() as conn:
            for stale in conn.execute(select(table).where(table.c.state.in_(ACTIVE[1:]), table.c.lease_until < now)
                                      .with_for_update(skip_locked=True)).mappings().all():
                item = dict(stale)
                reason = ('The deploy worker stopped responding during this deployment, so the cluster may be partly updated. '
                          'Check the project namespace, then deploy again.')
                self._log(conn, item, [(item['state'], 'error', reason)])
                conn.execute(table.update().where(table.c.id == item['id']).values(state='failed', failure_stage=item['state'],
                             failure_reason=reason, lease_id=None, lease_until=None, finished_at=now, log_lines=item['log_lines']))
            row = conn.execute(select(table).where(table.c.state == 'queued').order_by(table.c.requested_at)
                               .with_for_update(skip_locked=True).limit(1)).mappings().first()
            if row is None:
                return None
            item, lease = dict(row), str(uuid.uuid4())
            try:
                values = self.secrets.reveal(conn, item['settings'].get('secrets') or {})
            except (SecretsUnavailable, SecretUnreadable) as error:
                reason = f'{error}. Nothing was deployed.'
                self._log(conn, item, [('applying', 'error', reason)])
                conn.execute(table.update().where(table.c.id == item['id']).values(state='failed', failure_stage='applying',
                             failure_reason=reason[:800], deployer=actor, started_at=now, finished_at=now, log_lines=item['log_lines']))
                return None
            self._log(conn, item, [('applying', 'system', 'Picked up by the deploy worker.')])
            conn.execute(table.update().where(table.c.id == item['id']).values(state='applying', deployer=actor, lease_id=lease,
                         lease_until=now + timedelta(seconds=LEASE_SECONDS), started_at=now, log_lines=item['log_lines']))
            claimed = self._get(conn, item['project'], item['number'])
            claimed['secret_values'] = values
            previous = conn.execute(select(table.c.number, table.c.build_number, table.c.image, table.c.settings).where(table.c.id == item['previous_id'])).mappings().first() if item['previous_id'] else None
            claimed['previous'] = dict(previous) if previous else None
            if previous:
                try:
                    claimed['previous']['secret_values'] = self.secrets.reveal(conn, previous['settings'].get('secrets') or {})
                except (SecretsUnavailable, SecretUnreadable) as error:
                    # Without its secrets the previous version cannot be restored as it was; say so instead of restoring it wrongly.
                    claimed['previous'] = None
                    self._log(conn, claimed, [('applying', 'warning', f'{error}; automatic rollback is not possible for this deployment.')])
                    conn.execute(table.update().where(table.c.id == item['id']).values(log_lines=claimed['log_lines']))
            return claimed

    def event(self, deployment_id, envelope, actor):
        table, now = self.t('project_deployments'), datetime.now(timezone.utc)
        with self.db.engine.begin() as conn:
            row = conn.execute(select(table).where(table.c.id == deployment_id).with_for_update()).mappings().first()
            if row is None:
                raise DeploymentNotFound(deployment_id)
            item = dict(row)
            if item['state'] not in ACTIVE or item['lease_id'] != envelope.lease_id or item['lease_until'] < now:
                raise Conflict('This deployment lease is no longer owned; stop work on it')
            target = envelope.state
            if target in ('verifying', 'live') and target not in NEXT.get(item['state'], set()):
                raise Conflict(f"A deployment cannot move from {item['state']} to {target}")
            if target == 'verifying' and not (envelope.manifest_sha256 or item['manifest_sha256']):
                raise Conflict('Record the applied manifest before verifying')
            if target == 'rolled_back' and not item['previous_id']:
                raise Conflict('There is no previous live deployment to roll back to')
            self._log(conn, item, [(x.stage, x.stream, x.line) for x in envelope.logs])
            values = {'log_lines': item['log_lines']}
            if envelope.manifest_sha256:
                values['manifest_sha256'] = envelope.manifest_sha256
            if envelope.diagnosis is not None:
                values['diagnosis'] = envelope.diagnosis
            if envelope.url is not None:
                values['url'] = envelope.url
            if envelope.checks is not None:
                values['checks'] = envelope.checks
            if target in TERMINAL:
                values.update(state=target, lease_id=None, lease_until=None, finished_at=now)
                if target == 'live':
                    # Atomically retire the previous live version; the partial unique index guarantees one live row.
                    conn.execute(table.update().where(table.c.project == item['project'], table.c.state == 'live')
                                 .values(state='superseded'))
                    values['live_at'] = now
                else:
                    values.update(failure_stage=envelope.failure_stage, failure_reason=envelope.failure_reason)
            else:
                values['lease_until'] = now + timedelta(seconds=LEASE_SECONDS)
                if target:
                    values['state'] = target
            conn.execute(table.update().where(table.c.id == deployment_id).values(**values))
            return {'state': values.get('state', item['state'])}
