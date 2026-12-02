"""Project deployments: digest-pinned images rolled out per project, with diagnosis and rollback."""
from alembic import op

revision = '0006_project_deployments'
down_revision = '0005_project_builds'
branch_labels = depends_on = None

ACTIVE = "('queued','applying','verifying')"


def upgrade():
    for statement in [
        r'''CREATE TABLE project_deployments (
          id text PRIMARY KEY, project text NOT NULL REFERENCES projects(slug),
          number bigint NOT NULL CHECK(number > 0),
          build_id text NOT NULL REFERENCES project_builds(id), build_number bigint NOT NULL,
          image text NOT NULL CHECK(image ~ '^[A-Za-z0-9._/:-]+@sha256:[a-f0-9]{64}$'),
          state text NOT NULL CHECK(state IN ('queued','applying','verifying','live','failed','rolled_back','superseded')),
          settings jsonb NOT NULL, settings_version bigint NOT NULL,
          previous_id text REFERENCES project_deployments(id),
          manifest_sha256 text CHECK(manifest_sha256 IS NULL OR manifest_sha256 ~ '^[a-f0-9]{64}$'),
          diagnosis jsonb, failure_stage text, failure_reason text CHECK(failure_reason IS NULL OR length(failure_reason) <= 800),
          requested_by text NOT NULL, deployer text, lease_id text, lease_until timestamptz,
          requested_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz, live_at timestamptz,
          log_lines integer NOT NULL DEFAULT 0 CHECK(log_lines >= 0),
          UNIQUE(project, number),
          CHECK((state IN ('failed','rolled_back')) = (failure_reason IS NOT NULL)))''',
        f'''CREATE UNIQUE INDEX project_deployments_one_active ON project_deployments(project) WHERE state IN {ACTIVE}''',
        # Exactly one version of a project serves at a time.
        '''CREATE UNIQUE INDEX project_deployments_one_live ON project_deployments(project) WHERE state = 'live' ''',
        f'''CREATE INDEX project_deployments_queue ON project_deployments(requested_at) WHERE state IN {ACTIVE}''',
        '''CREATE TABLE project_deployment_logs (
          deployment_id text NOT NULL REFERENCES project_deployments(id), seq integer NOT NULL CHECK(seq > 0),
          stage text NOT NULL CHECK(stage IN ('queued','applying','verifying','rollback','finished')),
          stream text NOT NULL CHECK(stream IN ('system','output','warning','error')),
          line text NOT NULL CHECK(length(line) <= 2000), created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY(deployment_id, seq))''',
        '''ALTER TABLE project_audit DROP CONSTRAINT project_audit_action_check''',
        '''ALTER TABLE project_audit ADD CONSTRAINT project_audit_action_check CHECK(action IN
          ('project_created','project_updated','project_archived','build_requested','build_cancel_requested','deploy_requested'))''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
