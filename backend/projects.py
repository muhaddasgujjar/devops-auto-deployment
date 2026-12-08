"""Project onboarding state: versioned configuration with an append-only change log."""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.service import Conflict

FIELDS = ('display_name', 'repository_url', 'branch', 'port', 'health_path', 'readiness_path',
          'replicas', 'cpu_millicores', 'memory_mib', 'env', 'check_path', 'max_error_percent', 'max_p95_ms',
          'root_directory', 'start_command', 'auto_deploy')


class ProjectNotFound(LookupError):
    pass


class ProjectService:
    def __init__(self, service):
        self.service, self.db, self.t = service, service.db, service.t

    def _row(self, conn, slug, lock=False):
        table = self.t('project_settings')
        query = select(table).where(table.c.slug == slug)
        row = conn.execute(query.with_for_update() if lock else query).mappings().first()
        if row is None:
            raise ProjectNotFound(slug)
        return dict(row)

    def _log(self, conn, slug, action, version, actor, data):
        conn.execute(self.t('project_audit').insert().values(project=slug, action=action, version=version,
                                                             actor=actor, data=data))

    def list(self, include_archived=False, limit=100, only=None):
        """only: None for every project, or the set of slugs the caller may see."""
        table = self.t('project_settings')
        query = select(table).order_by(table.c.slug).limit(limit)
        if only is not None:
            query = query.where(table.c.slug.in_(sorted(only)))
        if not include_archived:
            query = query.where(table.c.state == 'active')
        with self.db.engine.connect() as conn:
            return [dict(x) for x in conn.execute(query).mappings()]

    def get(self, slug):
        with self.db.engine.connect() as conn:
            return self._row(conn, slug)

    def create(self, request, actor, owner=None):
        values = request.model_dump(include={'slug', *FIELDS})
        with self.db.engine.begin() as conn:
            # The projects row may pre-exist only for the legacy lab project, which is reserved by the contract.
            created = conn.execute(insert(self.t('projects')).values(slug=request.slug)
                                   .on_conflict_do_nothing().returning(self.t('projects').c.slug)).first()
            if created is None:
                raise Conflict('A project with this name already exists')
            conn.execute(self.t('project_settings').insert().values(**values, version=1, state='active',
                                                                    created_by=actor, updated_by=actor))
            self._log(conn, request.slug, 'project_created', 1, actor, {'settings': values})
            if owner is not None:
                owner(conn, request.slug)
            return self._row(conn, request.slug)

    def update(self, slug, request, actor):
        changes = {key: getattr(request, key) for key in request.model_fields_set if key in FIELDS}
        with self.db.engine.begin() as conn:
            row = self._row(conn, slug, lock=True)
            if row['state'] != 'active':
                raise Conflict('Archived projects cannot be changed')
            if row['version'] != request.expected_version:
                raise Conflict('Project version changed; read current settings and retry')
            diff = {key: {'from': row[key], 'to': value} for key, value in changes.items() if row[key] != value}
            if not diff:
                return row
            if 'env' in diff:
                secrets = self.t('project_secrets')
                clash = sorted(set(changes['env']) & set(conn.scalars(select(secrets.c.name).where(
                    secrets.c.project == slug, secrets.c.replaced_at.is_(None)))))
                if clash:
                    raise Conflict(f"{', '.join(clash)} already exist(s) as project secret(s); remove the secret first or use another name")
            version = row['version'] + 1
            conn.execute(self.t('project_settings').update().where(self.t('project_settings').c.slug == slug).values(
                **{key: changes[key] for key in diff}, version=version, updated_by=actor,
                updated_at=datetime.now(timezone.utc)))
            self._log(conn, slug, 'project_updated', version, actor, {'changes': diff})
            return self._row(conn, slug)

    def archive(self, slug, request, actor):
        with self.db.engine.begin() as conn:
            row = self._row(conn, slug, lock=True)
            if row['state'] == 'archived':
                raise Conflict('Project is already archived')
            if row['version'] != request.expected_version:
                raise Conflict('Project version changed; read current settings and retry')
            version = row['version'] + 1
            conn.execute(self.t('project_settings').update().where(self.t('project_settings').c.slug == slug).values(
                state='archived', version=version, updated_by=actor, updated_at=datetime.now(timezone.utc)))
            self._log(conn, slug, 'project_archived', version, actor, {})
            return self._row(conn, slug)

    def audit(self, slug, limit=50):
        table = self.t('project_audit')
        with self.db.engine.connect() as conn:
            self._row(conn, slug)
            return [dict(x) for x in conn.execute(select(table).where(table.c.project == slug)
                                                 .order_by(table.c.id.desc()).limit(limit)).mappings()]
