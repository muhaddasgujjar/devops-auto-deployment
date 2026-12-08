"""Project app folder (build a subfolder of a monorepo) and start command; builds record both at request time."""
from alembic import op

revision = '0010_app_folder_start_command'
down_revision = '0009_project_secrets'
branch_labels = depends_on = None

# A relative folder: segments of safe characters, no '.', '..', leading or trailing slash.
FOLDER = r"^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$"


def upgrade():
    for table in ('project_settings', 'project_builds'):
        op.execute(f'''ALTER TABLE {table}
          ADD COLUMN root_directory text CHECK(root_directory IS NULL OR (length(root_directory) <= 200 AND root_directory ~ '{FOLDER}'
                                                                          AND root_directory !~ '(^|/)\\.\\.?(/|$)')),
          ADD COLUMN start_command text CHECK(start_command IS NULL OR (length(start_command) BETWEEN 1 AND 1000
                                                                        AND start_command !~ '[[:cntrl:]]'))''')


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
