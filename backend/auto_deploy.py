"""Auto-deploy by polling: the build worker reads each opted-in project's branch head and reports it here.

When the head is a commit that has not been built (and was not already tried), a build is requested on the project's
behalf. When an auto build succeeds and is the project's newest build, it is deployed through the normal deployment
path, so every existing check (registry image, one deployment at a time, scan gate in the builder) still applies.
A commit whose auto build failed is not retried until the branch moves again; a build that was ever deployed, or
rolled back from, is never deployed again automatically.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert

from backend.projects import ProjectNotFound
from backend.repo_tokens import RepoTokenService
from backend.secrets_store import SecretUnreadable, SecretsUnavailable
from backend.service import Conflict

ACTOR = 'auto-deploy'
ACTIVE_BUILD = ('queued', 'fetching', 'building', 'scanning')


def public(settings, watch):
    watch = watch or {}
    return {'enabled': bool(settings['auto_deploy']), 'checked_at': watch.get('checked_at'), 'head_commit': watch.get('head_commit'),
            'triggered_commit': watch.get('triggered_commit'), 'triggered_at': watch.get('triggered_at'), 'error': watch.get('error')}


class WatchService:
    def __init__(self, service):
        self.service, self.db, self.t = service, service.db, service.t

    def _settings(self, conn, slug):
        table = self.t('project_settings')
        row = conn.execute(select(table).where(table.c.slug == slug)).mappings().first()
        if row is None:
            raise ProjectNotFound(slug)
        return dict(row)

    def _watch(self, conn, slug):
        table = self.t('project_watch')
        row = conn.execute(select(table).where(table.c.project == slug)).mappings().first()
        return dict(row) if row else None

    def _set(self, conn, slug, **values):
        table, now = self.t('project_watch'), datetime.now(timezone.utc)
        values['updated_at'] = now
        conn.execute(insert(table).values(project=slug, **values).on_conflict_do_update(index_elements=['project'], set_=values))

    def status(self, slug):
        with self.db.engine.connect() as conn:
            return public(self._settings(conn, slug), self._watch(conn, slug))

    # ------------------------------------------------------------------ builder service
    def claim_due(self, interval_seconds, limit=5):
        """Projects whose branch should be read now. Each claim marks the project checked, so no two workers poll it."""
        settings, watch = self.t('project_settings'), self.t('project_watch')
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=interval_seconds)
        with self.db.engine.begin() as conn:
            candidates = conn.execute(
                select(settings.c.slug, settings.c.repository_url, settings.c.branch)
                .select_from(settings.outerjoin(watch, watch.c.project == settings.c.slug))
                .where(settings.c.auto_deploy.is_(True), settings.c.state == 'active', settings.c.repository_url.is_not(None),
                       or_(watch.c.checked_at.is_(None), watch.c.checked_at < cutoff))
                .order_by(watch.c.checked_at.asc().nulls_first()).limit(limit)).mappings().all()
            due = []
            for row in candidates:
                won = conn.execute(insert(watch).values(project=row['slug'], checked_at=now, updated_at=now)
                                   .on_conflict_do_update(index_elements=['project'], set_={'checked_at': now, 'updated_at': now},
                                                          where=or_(watch.c.checked_at.is_(None), watch.c.checked_at < cutoff))
                                   .returning(watch.c.project)).first()
                if won is None:
                    continue
                item = {'project': row['slug'], 'repository_url': row['repository_url'], 'branch': row['branch']}
                tokens = RepoTokenService(self.service)
                token_id = tokens.current_id(conn, row['slug'])
                if token_id:
                    try:
                        username, token = tokens.reveal_token(conn, token_id)
                    except (SecretUnreadable, SecretsUnavailable):
                        self._set(conn, row['slug'], error='The repository token could not be read. Save it again.')
                        continue
                    item['repository_credentials'] = {'username': username, 'token': token}
                due.append(item)
            return due

    def report(self, slug, commit=None, error=None):
        """Record what the worker saw on the branch; start a build when there is a new commit to deploy."""
        builds = self.t('project_builds')
        with self.db.engine.begin() as conn:
            settings = self._settings(conn, slug)
            if error is not None:
                self._set(conn, slug, error=error)
                return {'action': 'none'}
            self._set(conn, slug, head_commit=commit, error=None)
            if not settings['auto_deploy'] or settings['state'] != 'active' or not settings['repository_url']:
                return {'action': 'none'}
            watch = self._watch(conn, slug)
            active = conn.scalar(select(builds.c.number).where(builds.c.project == slug, builds.c.state.in_(ACTIVE_BUILD)))
            built = conn.scalar(select(builds.c.number).where(builds.c.project == slug, builds.c.source_commit == commit,
                                                              builds.c.state == 'succeeded').limit(1))
            start = active is None and built is None and watch['triggered_commit'] != commit
        result = {'action': 'none'}
        if start:
            from backend.builds import BuildService
            try:
                build = BuildService(self.service).request(slug, ACTOR, trigger='auto', expect_commit=commit)
            except Conflict as conflict:     # a build started meanwhile; the next poll looks again
                with self.db.engine.begin() as conn:
                    self._set(conn, slug, error=f'Waiting to build {commit[:12]}: {conflict}'[:500])
                return result
            with self.db.engine.begin() as conn:
                self._set(conn, slug, triggered_commit=commit, triggered_at=datetime.now(timezone.utc))
            result = {'action': 'build_requested', 'build': build['number']}
        self.reconcile(slug)
        return result

    def reconcile(self, slug):
        """Deploy the newest build if auto-deploy made it, it succeeded and it was never deployed."""
        builds, deployments = self.t('project_builds'), self.t('project_deployments')
        with self.db.engine.connect() as conn:
            settings = self._settings(conn, slug)
            if not settings['auto_deploy'] or settings['state'] != 'active':
                return None
            newest = conn.execute(select(builds).where(builds.c.project == slug).order_by(builds.c.number.desc()).limit(1)).mappings().first()
            if newest is None or newest['trigger'] != 'auto' or newest['state'] != 'succeeded':
                return None
            if conn.scalar(select(deployments.c.number).where(deployments.c.build_id == newest['id']).limit(1)) is not None:
                return None
        from backend.deployments import DeploymentService
        try:
            deployment = DeploymentService(self.service).request(slug, newest['number'], ACTOR)
        except Conflict as conflict:
            with self.db.engine.begin() as conn:
                self._set(conn, slug, error=f"Build #{newest['number']} is ready; deploying it when possible: {conflict}"[:500])
            return None
        with self.db.engine.begin() as conn:
            self._set(conn, slug, error=None)
        return deployment
