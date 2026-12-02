"""People who sign in with GitHub, and their role on each project."""
from alembic import op

revision = '0008_users'
down_revision = '0007_release_checks'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        r'''CREATE TABLE users (
          id text PRIMARY KEY, github_id bigint NOT NULL UNIQUE CHECK(github_id > 0),
          login text NOT NULL CHECK(login ~ '^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$'),
          name text CHECK(name IS NULL OR length(name) <= 200),
          avatar_url text CHECK(avatar_url IS NULL OR avatar_url ~ '^https://avatars\.githubusercontent\.com/'),
          created_at timestamptz NOT NULL DEFAULT now(), last_login_at timestamptz NOT NULL DEFAULT now())''',
        # GitHub logins are case-insensitive.
        '''CREATE UNIQUE INDEX users_login_key ON users (lower(login))''',
        r'''CREATE TABLE project_members (
          project text NOT NULL REFERENCES projects(slug), user_id text NOT NULL REFERENCES users(id),
          role text NOT NULL CHECK(role IN ('owner','developer','viewer')),
          added_by text NOT NULL, added_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
          removed_at timestamptz,
          PRIMARY KEY(project, user_id))''',
        '''CREATE INDEX project_members_user ON project_members(user_id) WHERE removed_at IS NULL''',
        '''ALTER TABLE project_audit DROP CONSTRAINT project_audit_action_check''',
        '''ALTER TABLE project_audit ADD CONSTRAINT project_audit_action_check CHECK(action IN
          ('project_created','project_updated','project_archived','build_requested','build_cancel_requested','deploy_requested',
           'member_added','member_role_changed','member_removed'))''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
