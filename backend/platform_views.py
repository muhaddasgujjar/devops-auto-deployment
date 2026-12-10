"""Platform-wide views behind the console sidebar: overview, builds, releases (deployments), recoveries
(automatic rollbacks), live health and the audit trail, across every project the caller may see.

`only` is the set of project slugs the caller belongs to, or None for every project (admins and access keys).
"""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import false, func, select, true

PROBE_TIMEOUT = 4.0
MAX_PROBES = 50


def _visible(column, only):
    if only is None:
        return true()
    return column.in_(sorted(only)) if only else false()


class PlatformService:
    def __init__(self, service):
        self.db, self.t = service.db, service.t

    # ------------------------------------------------------------------ shared pieces
    def _names(self, conn, only):
        settings = self.t('project_settings')
        return {r.slug: r.display_name for r in conn.execute(select(settings.c.slug, settings.c.display_name)
                                                             .where(_visible(settings.c.slug, only)))}

    @staticmethod
    def _build(row, names):
        scan = row['scan'] or None
        return {'project': row['project'], 'project_name': names.get(row['project'], row['project']), 'number': row['number'],
                'state': row['state'], 'trigger': row.get('trigger', 'manual'), 'branch': row['branch'], 'source_commit': row['source_commit'],
                'image': row['image'], 'image_digest': row['image_digest'],
                'scan': {'tool': scan.get('tool'), 'high': scan.get('high', 0), 'critical': scan.get('critical', 0)} if scan else None,
                'failure_stage': row['failure_stage'], 'failure_reason': row['failure_reason'], 'requested_by': row['requested_by'],
                'requested_at': row['requested_at'], 'started_at': row['started_at'], 'finished_at': row['finished_at']}

    @staticmethod
    def _deployment(row, names, previous=None):
        checks = row['checks'] or None
        return {'project': row['project'], 'project_name': names.get(row['project'], row['project']), 'number': row['number'],
                'build_number': row['build_number'], 'state': row['state'], 'image': row['image'], 'url': row['url'],
                'checks': {k: checks.get(k) for k in ('passed', 'requests', 'error_percent', 'p95_ms', 'summary')} if checks else None,
                'failure_stage': row['failure_stage'], 'failure_reason': row['failure_reason'],
                'summary': (row['diagnosis'] or {}).get('summary') if row['diagnosis'] else None,
                'previous_number': previous, 'requested_by': row['requested_by'], 'requested_at': row['requested_at'],
                'started_at': row['started_at'], 'finished_at': row['finished_at'], 'live_at': row['live_at']}

    # ------------------------------------------------------------------ pages
    def builds(self, only, limit=100):
        builds = self.t('project_builds')
        with self.db.engine.connect() as conn:
            names = self._names(conn, only)
            rows = conn.execute(select(builds).where(_visible(builds.c.project, only))
                                .order_by(builds.c.requested_at.desc()).limit(limit)).mappings()
            return [self._build(dict(r), names) for r in rows]

    def deployments(self, only, limit=100, states=None):
        table = self.t('project_deployments')
        previous = table.alias('previous')
        query = (select(table, previous.c.number.label('previous_number'))
                 .select_from(table.outerjoin(previous, previous.c.id == table.c.previous_id))
                 .where(_visible(table.c.project, only)))
        if states:
            query = query.where(table.c.state.in_(states))
        with self.db.engine.connect() as conn:
            names = self._names(conn, only)
            rows = conn.execute(query.order_by(table.c.requested_at.desc()).limit(limit)).mappings()
            return [self._deployment(dict(r), names, r['previous_number']) for r in rows]

    def recoveries(self, only, limit=100):
        """Releases that failed after reaching the cluster: rolled back automatically, or failed with nothing to restore."""
        items = self.deployments(only, limit, states=('rolled_back', 'failed'))
        for item in items:
            item['outcome'] = ('restored' if item['state'] == 'rolled_back'
                               else 'not_restored' if item['previous_number'] else 'first_release_failed')
        return items

    def overview(self, only):
        settings, builds, deploys = self.t('project_settings'), self.t('project_builds'), self.t('project_deployments')
        since = datetime.now(timezone.utc) - timedelta(days=7)
        with self.db.engine.connect() as conn:
            projects = [dict(r) for r in conn.execute(
                select(settings.c.slug, settings.c.display_name, settings.c.state, settings.c.repository_url, settings.c.branch,
                       settings.c.auto_deploy, settings.c.updated_at)
                .where(_visible(settings.c.slug, only), settings.c.state == 'active').order_by(settings.c.display_name)).mappings()]
            slugs = {p['slug'] for p in projects}
            latest_build = {r.project: r for r in conn.execute(
                select(builds.c.project, builds.c.number, builds.c.state, builds.c.finished_at, builds.c.requested_at)
                .distinct(builds.c.project).where(_visible(builds.c.project, only))
                .order_by(builds.c.project, builds.c.number.desc()))}
            latest_deploy = {r.project: r for r in conn.execute(
                select(deploys.c.project, deploys.c.number, deploys.c.state, deploys.c.requested_at, deploys.c.failure_reason)
                .distinct(deploys.c.project).where(_visible(deploys.c.project, only))
                .order_by(deploys.c.project, deploys.c.number.desc()))}
            live = {r.project: r for r in conn.execute(
                select(deploys.c.project, deploys.c.number, deploys.c.url, deploys.c.live_at, deploys.c.build_number)
                .where(_visible(deploys.c.project, only), deploys.c.state == 'live'))}
            week_builds = dict(conn.execute(select(builds.c.state, func.count()).where(
                _visible(builds.c.project, only), builds.c.requested_at >= since).group_by(builds.c.state)).all())
            week_deploys = dict(conn.execute(select(deploys.c.state, func.count()).where(
                _visible(deploys.c.project, only), deploys.c.requested_at >= since).group_by(deploys.c.state)).all())
            # Lead time: from the build request to the version serving, for releases that went live this week.
            lead = conn.scalar(select(func.percentile_cont(0.5).within_group(
                func.extract('epoch', deploys.c.live_at - builds.c.requested_at)))
                .select_from(deploys.join(builds, builds.c.id == deploys.c.build_id))
                .where(_visible(deploys.c.project, only), deploys.c.live_at >= since))
        rows = []
        for p in projects:
            b, d, l = latest_build.get(p['slug']), latest_deploy.get(p['slug']), live.get(p['slug'])
            status = ('deploying' if d and d.state in ('queued', 'applying', 'verifying') else
                      'building' if b and b.state in ('queued', 'fetching', 'building', 'scanning') else
                      'attention' if d and d.state in ('failed', 'rolled_back') else
                      'live' if l else 'not_deployed')
            rows.append({**p, 'status': status,
                         'latest_build': {'number': b.number, 'state': b.state, 'at': b.finished_at or b.requested_at} if b else None,
                         'latest_deployment': {'number': d.number, 'state': d.state, 'at': d.requested_at, 'reason': d.failure_reason} if d else None,
                         'live': {'number': l.number, 'url': l.url, 'since': l.live_at, 'build_number': l.build_number} if l else None})
        finished = sum(v for k, v in week_deploys.items() if k in ('live', 'superseded', 'failed', 'rolled_back'))
        failed = sum(v for k, v in week_deploys.items() if k in ('failed', 'rolled_back'))
        done_builds = sum(v for k, v in week_builds.items() if k in ('succeeded', 'failed'))
        return {'projects': rows, 'counts': {
            'projects': len(slugs), 'live': sum(1 for r in rows if r['live']), 'attention': sum(1 for r in rows if r['status'] == 'attention'),
            'in_progress': sum(1 for r in rows if r['status'] in ('building', 'deploying'))},
            'week': {'builds': sum(week_builds.values()), 'builds_failed': week_builds.get('failed', 0),
                     'build_success_percent': round(100 * week_builds.get('succeeded', 0) / done_builds, 1) if done_builds else None,
                     'deployments': sum(week_deploys.values()), 'deployments_failed': failed,
                     'change_failure_percent': round(100 * failed / finished, 1) if finished else None,
                     'rollbacks': week_deploys.get('rolled_back', 0),
                     'lead_time_seconds': round(float(lead)) if lead is not None else None}}

    async def health(self, only):
        """Probe every live version's health path now, from the platform's side, with the release check thresholds."""
        deploys, settings = self.t('project_deployments'), self.t('project_settings')

        def load():
            with self.db.engine.connect() as conn:
                return [dict(r) for r in conn.execute(
                    select(deploys.c.project, deploys.c.number, deploys.c.url, deploys.c.settings, deploys.c.live_at, deploys.c.checks,
                           settings.c.display_name, settings.c.health_path)
                    .join(settings, settings.c.slug == deploys.c.project)
                    .where(_visible(deploys.c.project, only), deploys.c.state == 'live')
                    .order_by(settings.c.display_name).limit(MAX_PROBES)).mappings()]

        from starlette.concurrency import run_in_threadpool
        rows = await run_in_threadpool(load)

        async def probe(client, row):
            path = row['health_path'] or (row['settings'] or {}).get('health_path') or '/'
            result = {'project': row['project'], 'project_name': row['display_name'], 'deployment': row['number'], 'url': row['url'],
                      'path': path, 'live_since': row['live_at'],
                      'release_check': {k: (row['checks'] or {}).get(k) for k in ('passed', 'error_percent', 'p95_ms')} if row['checks'] else None}
            if not row['url']:
                return {**result, 'healthy': None, 'status': None, 'latency_ms': None, 'error': 'No public address was recorded'}
            started = time.perf_counter()
            try:
                response = await client.get(row['url'].rstrip('/') + path)
                elapsed = round((time.perf_counter() - started) * 1000)
                return {**result, 'healthy': response.status_code < 400, 'status': response.status_code, 'latency_ms': elapsed,
                        'error': None if response.status_code < 400 else f'Health path answered HTTP {response.status_code}'}
            except httpx.TimeoutException:
                return {**result, 'healthy': False, 'status': None, 'latency_ms': None, 'error': f'No answer within {PROBE_TIMEOUT:g} s'}
            except httpx.HTTPError as error:
                return {**result, 'healthy': False, 'status': None, 'latency_ms': None,
                        'error': 'Could not connect: ' + (type(error).__name__.replace('Error', ' error').strip())}

        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            results = await asyncio.gather(*(probe(client, r) for r in rows))
        return {'checked_at': datetime.now(timezone.utc), 'apps': results,
                'healthy': sum(1 for r in results if r['healthy']), 'unhealthy': sum(1 for r in results if r['healthy'] is False)}

    def audit(self, only, limit=100):
        audit, settings = self.t('project_audit'), self.t('project_settings')
        with self.db.engine.connect() as conn:
            rows = conn.execute(select(audit, settings.c.display_name).join(settings, settings.c.slug == audit.c.project)
                                .where(_visible(audit.c.project, only)).order_by(audit.c.id.desc()).limit(limit)).mappings()
            return [{'id': r['id'], 'project': r['project'], 'project_name': r['display_name'], 'action': r['action'],
                     'version': r['version'], 'actor': r['actor'], 'created_at': r['created_at'],
                     'data': {k: v for k, v in (r['data'] or {}).items() if k in ('build', 'deployment', 'branch', 'login', 'role', 'previous', 'name', 'changes')}}
                    for r in rows]
