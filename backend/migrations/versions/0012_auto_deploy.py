"""Auto-deploy: a project setting, a build trigger column, and per-project branch-poll state.

Poll state lives in its own table so a poll never bumps the project's settings version or change history.
"""
from alembic import op

revision = '0012_auto_deploy'
down_revision = '0011_repository_tokens'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        '''ALTER TABLE project_settings ADD COLUMN auto_deploy boolean NOT NULL DEFAULT false''',
        '''ALTER TABLE project_builds ADD COLUMN trigger text NOT NULL DEFAULT 'manual' CHECK(trigger IN ('manual','auto'))''',
        r'''CREATE TABLE project_watch (
          project text PRIMARY KEY REFERENCES projects(slug),
          checked_at timestamptz,
          head_commit text CHECK(head_commit ~ '^[0-9a-f]{40}$'),
          triggered_commit text CHECK(triggered_commit ~ '^[0-9a-f]{40}$'),
          triggered_at timestamptz,
          error text CHECK(length(error) <= 500),
          updated_at timestamptz NOT NULL DEFAULT now())''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
