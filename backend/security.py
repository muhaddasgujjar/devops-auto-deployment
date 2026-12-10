"""Explicit PostgreSQL ownership and runtime grants for the release-state database."""
import json
import os
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

RUNTIME = 'release_state_runtime'
MIGRATOR = 'release_state_migrator'
TABLES = ('projects', 'environments', 'builds', 'artifacts', 'releases', 'analyses',
          'observations', 'incoming_events', 'audit', 'alembic_version', 'recoveries', 'health_windows', 'recovery_events',
          'monitoring_state', 'monitoring_alerts', 'monitoring_events', 'notification_outbox', 'notification_events',
          'project_settings', 'project_audit', 'project_builds', 'project_build_logs',
          'project_deployments', 'project_deployment_logs', 'users', 'project_members', 'project_secrets',
          'project_repo_tokens', 'project_watch', 'account_events')
UPDATES = {
    # Secret values are immutable: the runtime may only mark a row as replaced.
    'project_secrets': ('replaced_by', 'replaced_at'),
    'project_repo_tokens': ('replaced_by', 'replaced_at'),
    'project_watch': ('checked_at', 'head_commit', 'triggered_commit', 'triggered_at', 'error', 'updated_at'),
    'users': ('login', 'name', 'avatar_url', 'last_login_at', 'email', 'password_hash', 'password_changed_at', 'github_id',
              'github_login', 'google_sub', 'google_email', 'disabled_at'),
    'project_members': ('role', 'added_by', 'added_at', 'updated_at', 'removed_at'),
    'project_deployments': ('state', 'manifest_sha256', 'diagnosis', 'failure_stage', 'failure_reason', 'deployer', 'lease_id',
                            'lease_until', 'started_at', 'finished_at', 'live_at', 'log_lines', 'url', 'checks'),
    'project_builds': ('state', 'source_commit', 'image', 'image_digest', 'scan', 'failure_stage', 'failure_reason',
                       'cancel_requested', 'builder', 'lease_id', 'lease_until', 'started_at', 'finished_at', 'log_lines'),
    'project_settings': ('display_name', 'state', 'version', 'repository_url', 'branch', 'port', 'health_path',
                         'readiness_path', 'replicas', 'cpu_millicores', 'memory_mib', 'env', 'check_path', 'max_error_percent',
                         'max_p95_ms', 'root_directory', 'start_command', 'auto_deploy', 'updated_by', 'updated_at'),
    'monitoring_state': ('checked_at','telemetry_available','native_alerts'),
    'monitoring_alerts': ('state','generation','data','updated_at'),
    'notification_outbox': ('state','attempts','next_attempt_at','lease_id','lease_until','delivered_at'),
    'environments': ('version', 'desired_release_id', 'stable_release_id', 'stable_revision', 'stable_hash',
                     'stable_image', 'source_uid', 'last_observed_at', 'freshness', 'detail', 'observation_sequence'),
    'artifacts': ('scanned_image_id', 'reported_high_critical', 'refs'),
    'releases': ('candidate_hash', 'status', 'observation_sequence', 'source_uid', 'observed_at', 'promoted_at'),
    'recoveries': ('phase', 'version', 'recovery_commit', 'outcome', 'evidence', 'updated_at'),
    'analyses': ('phase', 'data'), 'incoming_events': ('result',),
}


def connect(url, **kwargs):
    value = make_url(url)
    return psycopg.connect(host=value.host, port=value.port, dbname=value.database,
                           user=value.username, password=value.password, connect_timeout=5, **kwargs)


def private_json(path, payload):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(payload, stream)


def provision_roles(conn, runtime_url, migration_url):
    for name, url in ((RUNTIME, runtime_url), (MIGRATOR, migration_url)):
        value = make_url(url)
        if value.username != name:
            raise ValueError('Role URL does not match the expected managed role')
        row = conn.execute('SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls '
                           'FROM pg_roles WHERE rolname=%s', (name,)).fetchone()
        if row is None:
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT '
                                 'NOREPLICATION NOBYPASSRLS PASSWORD {}').format(
                                     sql.Identifier(name), sql.Literal(value.password)))
        elif any(row):
            raise RuntimeError('Refusing to reuse an unexpectedly privileged role')
        memberships = conn.execute('SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON m.member=r.oid '
                                   'WHERE r.rolname=%s', (name,)).fetchone()[0]
        if memberships:
            raise RuntimeError('Managed role has unexpected memberships')


def configure_database(conn):
    database = conn.execute('SELECT current_database()').fetchone()[0]
    if database != 'release_state' and not database.startswith(('release_state_test_', 'release_state_restore_')):
        raise ValueError('Only the named backend, isolated test or new restore databases are supported')
    conn.execute(sql.SQL('REVOKE CREATE, TEMPORARY ON DATABASE {} FROM PUBLIC').format(sql.Identifier(database)))
    conn.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}, {}').format(
        sql.Identifier(database), sql.Identifier(RUNTIME), sql.Identifier(MIGRATOR)))
    conn.execute('REVOKE ALL ON SCHEMA public FROM PUBLIC')
    conn.execute(sql.SQL('ALTER SCHEMA public OWNER TO {}').format(sql.Identifier(MIGRATOR)))
    conn.execute(sql.SQL('GRANT USAGE ON SCHEMA public TO {}').format(sql.Identifier(RUNTIME)))
    for table in TABLES:
        if conn.execute('SELECT to_regclass(%s)', ('public.' + table,)).fetchone()[0] is None:
            continue
        conn.execute(sql.SQL('ALTER TABLE public.{} OWNER TO {}').format(sql.Identifier(table), sql.Identifier(MIGRATOR)))
        conn.execute(sql.SQL('REVOKE ALL ON public.{} FROM PUBLIC, {}').format(sql.Identifier(table), sql.Identifier(RUNTIME)))
        conn.execute(sql.SQL('GRANT SELECT ON public.{} TO {}').format(sql.Identifier(table), sql.Identifier(RUNTIME)))
        if table != 'alembic_version':
            conn.execute(sql.SQL('GRANT INSERT ON public.{} TO {}').format(sql.Identifier(table), sql.Identifier(RUNTIME)))
        if table in UPDATES:
            existing = {r[0] for r in conn.execute('SELECT column_name FROM information_schema.columns '
                         "WHERE table_schema='public' AND table_name=%s", (table,)).fetchall()}
            conn.execute(sql.SQL('GRANT UPDATE ({}) ON public.{} TO {}').format(
                sql.SQL(',').join(sql.Identifier(c) for c in UPDATES[table] if c in existing), sql.Identifier(table), sql.Identifier(RUNTIME)))
    for sequence in ('audit_id_seq','notification_outbox_sequence_seq','project_audit_id_seq','account_events_id_seq'):
        if conn.execute('SELECT to_regclass(%s)',('public.'+sequence,)).fetchone()[0]:
            conn.execute(sql.SQL('ALTER SEQUENCE public.{} OWNER TO {}').format(sql.Identifier(sequence),sql.Identifier(MIGRATOR)))
            conn.execute(sql.SQL('GRANT USAGE, SELECT ON SEQUENCE public.{} TO {}').format(sql.Identifier(sequence),sql.Identifier(RUNTIME)))
    # Future migrations must explicitly grant write access to new tables/columns.
    conn.execute(sql.SQL('ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public GRANT SELECT ON TABLES TO {}').format(
        sql.Identifier(MIGRATOR), sql.Identifier(RUNTIME)))


def load_url(variable):
    path = os.environ.get(variable)
    if not path:
        raise RuntimeError('Set ' + variable + ' to its protected configuration file')
    return json.loads(Path(path).read_text())['database_url']
