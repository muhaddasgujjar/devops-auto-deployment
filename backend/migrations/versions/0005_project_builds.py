"""Project builds: queued source intake and container build jobs with append-only logs."""
from alembic import op

revision = '0005_project_builds'
down_revision = '0004_projects'
branch_labels = depends_on = None

ACTIVE = "('queued','fetching','building','scanning')"


def upgrade():
    for statement in [
        r'''CREATE TABLE project_builds (
          id text PRIMARY KEY, project text NOT NULL REFERENCES projects(slug),
          number bigint NOT NULL CHECK(number > 0),
          state text NOT NULL CHECK(state IN ('queued','fetching','building','scanning','succeeded','failed','cancelled')),
          repository_url text NOT NULL, branch text NOT NULL, settings_version bigint NOT NULL CHECK(settings_version >= 1),
          source_commit text CHECK(source_commit IS NULL OR source_commit ~ '^[a-f0-9]{40}$'),
          image text CHECK(image IS NULL OR length(image) <= 512),
          image_digest text CHECK(image_digest IS NULL OR image_digest ~ '^sha256:[a-f0-9]{64}$'),
          scan jsonb, failure_stage text, failure_reason text CHECK(failure_reason IS NULL OR length(failure_reason) <= 500),
          cancel_requested boolean NOT NULL DEFAULT false,
          requested_by text NOT NULL, builder text, lease_id text, lease_until timestamptz,
          requested_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz,
          log_lines integer NOT NULL DEFAULT 0 CHECK(log_lines >= 0),
          UNIQUE(project, number),
          CHECK((state = 'failed') = (failure_reason IS NOT NULL)),
          CHECK(state <> 'succeeded' OR (source_commit IS NOT NULL AND image IS NOT NULL AND image_digest IS NOT NULL)))''',
        # At most one active build per project, enforced by the database rather than the API alone.
        f'''CREATE UNIQUE INDEX project_builds_one_active ON project_builds(project) WHERE state IN {ACTIVE}''',
        f'''CREATE INDEX project_builds_queue ON project_builds(requested_at) WHERE state IN {ACTIVE}''',
        '''CREATE TABLE project_build_logs (
          build_id text NOT NULL REFERENCES project_builds(id), seq integer NOT NULL CHECK(seq > 0),
          stage text NOT NULL CHECK(stage IN ('queued','fetching','building','scanning','finished')),
          stream text NOT NULL CHECK(stream IN ('system','output','warning','error')),
          line text NOT NULL CHECK(length(line) <= 2000), created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY(build_id, seq))''',
        '''ALTER TABLE project_audit DROP CONSTRAINT project_audit_action_check''',
        '''ALTER TABLE project_audit ADD CONSTRAINT project_audit_action_check CHECK(action IN
          ('project_created','project_updated','project_archived','build_requested','build_cancel_requested'))''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
