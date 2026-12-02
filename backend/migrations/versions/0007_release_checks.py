"""Per-project release-check limits, and the public address and check results of each deployment."""
from alembic import op

revision = '0007_release_checks'
down_revision = '0006_project_deployments'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        r'''ALTER TABLE project_settings
          ADD COLUMN check_path text NOT NULL DEFAULT '/' CHECK(check_path ~ '^/[A-Za-z0-9._~/-]{0,200}$'),
          ADD COLUMN max_error_percent integer NOT NULL DEFAULT 5 CHECK(max_error_percent BETWEEN 0 AND 50),
          ADD COLUMN max_p95_ms integer NOT NULL DEFAULT 1000 CHECK(max_p95_ms BETWEEN 50 AND 10000)''',
        r'''ALTER TABLE project_deployments
          ADD COLUMN url text CHECK(url IS NULL OR url ~ '^https?://[a-z0-9.-]+(:[0-9]{1,5})?/?$'),
          ADD COLUMN checks jsonb''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
