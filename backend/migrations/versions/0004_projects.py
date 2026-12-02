"""Managed project configuration and its append-only change log."""
from alembic import op

revision = '0004_projects'
down_revision = '0003_monitoring'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        # One row per onboarded project. The lab's legacy project keeps only its projects row.
        r'''CREATE TABLE project_settings (
          slug text PRIMARY KEY REFERENCES projects(slug),
          display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 80),
          state text NOT NULL DEFAULT 'active' CHECK(state IN ('active','archived')),
          version bigint NOT NULL CHECK(version >= 1),
          repository_url text CHECK(repository_url IS NULL OR repository_url ~ '^https://[^/@?#[:space:]]+/[^?#[:space:]]+$'),
          branch text CHECK(branch IS NULL OR length(branch) BETWEEN 1 AND 200),
          port integer NOT NULL CHECK(port BETWEEN 1024 AND 65535),
          health_path text NOT NULL CHECK(health_path ~ '^/[A-Za-z0-9._~/-]{0,200}$'),
          readiness_path text NOT NULL CHECK(readiness_path ~ '^/[A-Za-z0-9._~/-]{0,200}$'),
          replicas integer NOT NULL CHECK(replicas BETWEEN 1 AND 5),
          cpu_millicores integer NOT NULL CHECK(cpu_millicores BETWEEN 50 AND 2000),
          memory_mib integer NOT NULL CHECK(memory_mib BETWEEN 64 AND 2048),
          env jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(env) = 'object'),
          created_by text NOT NULL, updated_by text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now())''',
        '''CREATE TABLE project_audit (
          id bigserial PRIMARY KEY, project text NOT NULL REFERENCES projects(slug),
          action text NOT NULL CHECK(action IN ('project_created','project_updated','project_archived')),
          version bigint NOT NULL CHECK(version >= 1), actor text NOT NULL, data jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now())''',
        '''CREATE INDEX project_audit_project_idx ON project_audit(project,id)''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
