"""Repository tokens: an encrypted, build-only credential for private Git repositories.

Kept apart from project_secrets on purpose: app secrets are handed to running containers, a repository token must
only ever reach `git` on the build host. Rows are immutable like secrets; builds record the token version they use.
"""
from alembic import op

revision = '0011_repository_tokens'
down_revision = '0010_app_folder_start_command'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        r'''CREATE TABLE project_repo_tokens (
          id text PRIMARY KEY, project text NOT NULL REFERENCES projects(slug),
          username text NOT NULL CHECK(username ~ '^[A-Za-z0-9._-]{1,100}$'),
          key_id text NOT NULL CHECK(key_id ~ '^[a-z0-9-]{1,32}$'),
          nonce bytea NOT NULL CHECK(length(nonce) = 12),
          ciphertext bytea NOT NULL CHECK(length(ciphertext) BETWEEN 16 AND 2100),
          created_by text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          replaced_by text, replaced_at timestamptz,
          CHECK((replaced_at IS NULL) = (replaced_by IS NULL)))''',
        '''CREATE UNIQUE INDEX project_repo_tokens_current ON project_repo_tokens(project) WHERE replaced_at IS NULL''',
        '''ALTER TABLE project_builds ADD COLUMN repo_token_id text REFERENCES project_repo_tokens(id)''',
        '''ALTER TABLE project_audit DROP CONSTRAINT project_audit_action_check''',
        '''ALTER TABLE project_audit ADD CONSTRAINT project_audit_action_check CHECK(action IN
          ('project_created','project_updated','project_archived','build_requested','build_cancel_requested','deploy_requested',
           'member_added','member_role_changed','member_removed','secret_added','secret_changed','secret_removed',
           'repo_token_set','repo_token_removed'))''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
