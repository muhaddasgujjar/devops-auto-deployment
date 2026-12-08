"""Project build jobs: queue, builder leases, ordered stage transitions and bounded logs."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.projects import ProjectNotFound
from backend.repo_tokens import RepoTokenService
from backend.secrets_store import SecretUnreadable, SecretsUnavailable
from backend.service import Conflict

ACTIVE = ('queued', 'fetching', 'building', 'scanning')
TERMINAL = ('succeeded', 'failed', 'cancelled')
# Allowed forward moves reported by a builder. failed/cancelled are handled separately.
NEXT = {'fetching': {'building'}, 'building': {'scanning', 'succeeded'}, 'scanning': {'succeeded'}}
LEASE_SECONDS = 120
MAX_LOG_LINES = 5000
PUBLIC_HIDDEN = ('lease_id', 'repo_token_id')


class BuildNotFound(LookupError):
    pass


def public(row):
    row = dict(row)
    return {**{key: value for key, value in row.items() if key not in PUBLIC_HIDDEN},
            'uses_repository_token': bool(row.get('repo_token_id'))}


class BuildService:
    def __init__(self, service):
        self.service, self.db, self.t = service, service.db, service.t

    # ------------------------------------------------------------------ helpers
    def _settings(self, conn, slug, lock=False):
        table = self.t('project_settings')
        query = select(table).where(table.c.slug == slug)
        row = conn.execute(query.with_for_update() if lock else query).mappings().first()
        if row is None:
            raise ProjectNotFound(slug)
        return row

    def _build(self, conn, slug, number, lock=False):
        table = self.t('project_builds')
        query = select(table).where(table.c.project == slug, table.c.number == number)
        row = conn.execute(query.with_for_update() if lock else query).mappings().first()
        if row is None:
            raise BuildNotFound(f'{slug}#{number}')
        return dict(row)

    def _log(self, conn, build, entries):
        """Append log lines in order, keeping at most MAX_LOG_LINES per build."""
        room = MAX_LOG_LINES - build['log_lines']
        if room <= 0 or not entries:
            return build['log_lines']
        if len(entries) > room:
            entries = entries[:room - 1] + [('finished', 'warning', f'Log limit of {MAX_LOG_LINES} lines reached; further output omitted.')]
        rows = [{'build_id': build['id'], 'seq': build['log_lines'] + index + 1, 'stage': stage, 'stream': stream, 'line': line[:2000]}
                for index, (stage, stream, line) in enumerate(entries)]
        conn.execute(self.t('project_build_logs').insert(), rows)
        build['log_lines'] += len(rows)
        return build['log_lines']

    def _audit(self, conn, slug, action, version, actor, data):
        conn.execute(self.t('project_audit').insert().values(project=slug, action=action, version=version, actor=actor, data=data))

    def _expire(self, conn, now, actor):
        """Fail builds whose builder stopped renewing its lease; they are not silently retried."""
        table = self.t('project_builds')
        stale = conn.execute(select(table).where(table.c.state.in_(ACTIVE[1:]), table.c.lease_until < now)
                             .with_for_update(skip_locked=True)).mappings().all()
        for item in stale:
            build = dict(item)
            reason = 'The build worker stopped responding, so this build was abandoned. Start a new build.'
            self._log(conn, build, [(build['state'], 'error', reason)])
            conn.execute(table.update().where(table.c.id == build['id']).values(
                state='failed', failure_stage=build['state'], failure_reason=reason, lease_id=None, lease_until=None,
                finished_at=now, log_lines=build['log_lines']))

    # ------------------------------------------------------------------ people
    def request(self, slug, actor, trigger='manual', expect_commit=None):
        table = self.t('project_builds')
        try:
            with self.db.engine.begin() as conn:
                settings = self._settings(conn, slug, lock=True)   # serialises numbering per project
                if settings['state'] != 'active':
                    raise Conflict('Archived projects cannot be built')
                if not settings['repository_url'] or not settings['branch']:
                    raise Conflict('Set a Git repository and branch before building')
                active = conn.scalar(select(table.c.number).where(table.c.project == slug, table.c.state.in_(ACTIVE)))
                if active is not None:
                    raise Conflict(f'Build #{active} is still running for this project; wait for it or cancel it')
                number = (conn.scalar(select(func.max(table.c.number)).where(table.c.project == slug)) or 0) + 1
                build = {'id': str(uuid.uuid4()), 'project': slug, 'number': number, 'state': 'queued',
                         'repository_url': settings['repository_url'], 'branch': settings['branch'],
                         'root_directory': settings['root_directory'], 'start_command': settings['start_command'],
                         # The token version is pinned like the branch: replacing the token later does not change this build.
                         'repo_token_id': RepoTokenService(self.service).current_id(conn, slug),
                         'settings_version': settings['version'], 'requested_by': actor, 'log_lines': 0, 'trigger': trigger}
                conn.execute(table.insert().values(**build))
                why = f' because {settings["branch"]} moved to {expect_commit[:12]} (auto-deploy)' if trigger == 'auto' and expect_commit else ''
                self._log(conn, build, [('queued', 'system', f"Build #{number} queued by {actor} for {settings['repository_url']} @ {settings['branch']} (settings v{settings['version']}){why}.")])
                conn.execute(table.update().where(table.c.id == build['id']).values(log_lines=build['log_lines']))
                self._audit(conn, slug, 'build_requested', settings['version'], actor, {'build': number, 'branch': settings['branch']})
                return public(self._build(conn, slug, number))
        except IntegrityError:
            raise Conflict('Another build was started for this project at the same time; refresh and try again')

    def list(self, slug, limit=50):
        table = self.t('project_builds')
        with self.db.engine.connect() as conn:
            self._settings(conn, slug)
            return [public(x) for x in conn.execute(select(table).where(table.c.project == slug)
                                                   .order_by(table.c.number.desc()).limit(limit)).mappings()]

    def get(self, slug, number):
        with self.db.engine.connect() as conn:
            return public(self._build(conn, slug, number))

    def logs(self, slug, number, after=0, limit=500):
        table = self.t('project_build_logs')
        with self.db.engine.connect() as conn:
            build = self._build(conn, slug, number)
            lines = [dict(x) for x in conn.execute(select(table.c.seq, table.c.stage, table.c.stream, table.c.line, table.c.created_at)
                     .where(table.c.build_id == build['id'], table.c.seq > after).order_by(table.c.seq).limit(limit)).mappings()]
            return {'state': build['state'], 'total': build['log_lines'], 'lines': lines}

    def cancel(self, slug, number, actor):
        table = self.t('project_builds')
        now = datetime.now(timezone.utc)
        with self.db.engine.begin() as conn:
            settings = self._settings(conn, slug)
            build = self._build(conn, slug, number, lock=True)
            if build['state'] in TERMINAL:
                raise Conflict(f"Build #{number} already finished ({build['state']})")
            if build['state'] == 'queued':
                self._log(conn, build, [('finished', 'system', f'Cancelled by {actor} before it started.')])
                conn.execute(table.update().where(table.c.id == build['id']).values(
                    state='cancelled', finished_at=now, cancel_requested=True, log_lines=build['log_lines']))
            elif not build['cancel_requested']:
                self._log(conn, build, [(build['state'], 'system', f'Cancellation requested by {actor}; stopping at the next safe point.')])
                conn.execute(table.update().where(table.c.id == build['id']).values(cancel_requested=True, log_lines=build['log_lines']))
            self._audit(conn, slug, 'build_cancel_requested', settings['version'], actor, {'build': number})
            return public(self._build(conn, slug, number))

    # ------------------------------------------------------------------ builder service
    def claim(self, actor):
        table, now = self.t('project_builds'), datetime.now(timezone.utc)
        with self.db.engine.begin() as conn:
            self._expire(conn, now, actor)
            row = conn.execute(select(table).where(table.c.state == 'queued').order_by(table.c.requested_at)
                               .with_for_update(skip_locked=True).limit(1)).mappings().first()
            if row is None:
                return None
            build = dict(row)
            lease = str(uuid.uuid4())
            self._log(conn, build, [('fetching', 'system', 'Picked up by the build worker.')])
            conn.execute(table.update().where(table.c.id == build['id']).values(
                state='fetching', builder=actor, lease_id=lease, lease_until=now + timedelta(seconds=LEASE_SECONDS),
                started_at=now, log_lines=build['log_lines']))
            settings = self._settings(conn, build['project'])
            claimed = self._build(conn, build['project'], build['number'])
            # The builder needs the runtime expectations, not the whole project record.
            claimed['runtime'] = {'port': settings['port'], 'health_path': settings['health_path']}
            if claimed.pop('repo_token_id', None):
                try:
                    username, token = RepoTokenService(self.service).reveal_token(conn, build['repo_token_id'])
                except (SecretUnreadable, SecretsUnavailable) as error:
                    reason = f'The repository token could not be read ({error}). Save the token again, then start a new build.'
                    self._log(conn, build, [('fetching', 'error', reason)])
                    conn.execute(table.update().where(table.c.id == build['id']).values(
                        state='failed', failure_stage='fetching', failure_reason=reason, lease_id=None, lease_until=None,
                        finished_at=now, log_lines=build['log_lines']))
                    return None
                # Sent only to the builder, only in this response; never stored on the build or written to its log.
                claimed['repository_credentials'] = {'username': username, 'token': token}
            return claimed

    def event(self, build_id, envelope, actor):
        table, now = self.t('project_builds'), datetime.now(timezone.utc)
        with self.db.engine.begin() as conn:
            row = conn.execute(select(table).where(table.c.id == build_id).with_for_update()).mappings().first()
            if row is None:
                raise BuildNotFound(build_id)
            build = dict(row)
            if build['state'] in TERMINAL or build['lease_id'] != envelope.lease_id or build['lease_until'] < now:
                raise Conflict('This build lease is no longer owned; stop work on it')
            if envelope.source_commit:
                if build['source_commit'] and build['source_commit'] != envelope.source_commit:
                    raise Conflict('Source commit was already recorded and cannot change')
                build['source_commit'] = envelope.source_commit
            for field in ('image', 'image_digest', 'scan'):
                if getattr(envelope, field) is not None:
                    build[field] = getattr(envelope, field)
            target = envelope.state
            if target == 'cancelled' and not build['cancel_requested']:
                raise Conflict('Only a requested cancellation can end a build as cancelled')
            if target in ('building', 'scanning', 'succeeded') and target not in NEXT.get(build['state'], set()):
                raise Conflict(f"A build cannot move from {build['state']} to {target}")
            if target == 'building' and not build['source_commit']:
                raise Conflict('Record the fetched source commit before building')
            if target == 'succeeded' and not (build['source_commit'] and build['image'] and build['image_digest']):
                raise Conflict('A successful build must record its commit, image and digest')
            self._log(conn, build, [(x.stage, x.stream, x.line) for x in envelope.logs])
            values = {key: build[key] for key in ('source_commit', 'image', 'image_digest', 'scan', 'log_lines')}
            if target in TERMINAL:
                values.update(state=target, lease_id=None, lease_until=None, finished_at=now)
                if target == 'failed':
                    values.update(failure_stage=envelope.failure_stage, failure_reason=envelope.failure_reason)
            else:
                values['lease_until'] = now + timedelta(seconds=LEASE_SECONDS)   # every report renews the lease
                if target:
                    values['state'] = target
            conn.execute(table.update().where(table.c.id == build_id).values(**values))
            result = {'state': values.get('state', build['state']), 'cancel_requested': build['cancel_requested']}
        if result['state'] == 'succeeded' and build['trigger'] == 'auto':
            # Outside the build transaction: the build is recorded as succeeded whatever happens to the deployment request.
            # If it cannot start now, the next branch poll retries (auto_deploy.WatchService.reconcile).
            from backend.auto_deploy import WatchService
            WatchService(self.service).reconcile(build['project'])
        return result
