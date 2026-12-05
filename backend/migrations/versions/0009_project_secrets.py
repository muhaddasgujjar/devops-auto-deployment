"""Project secrets: encrypted, immutable value rows; a new row per change so deployments can pin exact versions."""
from alembic import op

revision = '0009_project_secrets'
down_revision = '0008_users'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        r'''CREATE TABLE project_secrets (
          id text PRIMARY KEY, project text NOT NULL REFERENCES projects(slug),
          name text NOT NULL CHECK(name ~ '^[A-Z_][A-Z0-9_]{0,63}$'),
          key_id text NOT NULL CHECK(key_id ~ '^[a-z0-9-]{1,32}$'),
          nonce bytea NOT NULL CHECK(length(nonce) = 12),
          ciphertext bytea NOT NULL CHECK(length(ciphertext) BETWEEN 16 AND 16400),
          created_by text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          replaced_by text, replaced_at timestamptz,
          CHECK((replaced_at IS NULL) = (replaced_by IS NULL)))''',
        # One current value per name; replaced rows stay for deployments that still reference them.
        '''CREATE UNIQUE INDEX project_secrets_current ON project_secrets(project, name) WHERE replaced_at IS NULL''',
        '''ALTER TABLE project_audit DROP CONSTRAINT project_audit_action_check''',
        '''ALTER TABLE project_audit ADD CONSTRAINT project_audit_action_check CHECK(action IN
          ('project_created','project_updated','project_archived','build_requested','build_cancel_requested','deploy_requested',
           'member_added','member_role_changed','member_removed','secret_added','secret_changed','secret_removed'))''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
