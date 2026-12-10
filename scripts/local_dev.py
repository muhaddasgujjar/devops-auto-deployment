"""Run the whole platform on one computer (Windows, macOS or Linux) for development and demos.

    python scripts/local_dev.py check   # are the required tools installed?
    python scripts/local_dev.py up      # start PostgreSQL, registry and cluster; set up the database and config
    python scripts/local_dev.py run     # run the API + portal, build worker and deploy worker (Ctrl+C stops them)
    python scripts/local_dev.py status  # what is running
    python scripts/local_dev.py down    # stop everything, keeping data
    python scripts/local_dev.py reset --yes   # delete the local database, registry, cluster and .local/

Run it from the repository root with the project's virtual environment (see docs/RUN_LOCALLY.md).
Everything it creates lives in .local/ (ignored by Git) and in Docker: containers rl-postgres and rl-registry,
volume rl-pgdata and the k3d cluster release-lab. Keys and passwords are generated per machine on the first `up`
and kept; nothing secret is committed.

Optional Google / GitHub sign-in: set GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET and/or GITHUB_CLIENT_ID +
GITHUB_CLIENT_SECRET in the environment before `up` (see docs/accounts.md for creating the OAuth apps).
"""
import argparse
import base64
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / '.local'
CFG = LOCAL / 'cfg'
LOGS = LOCAL / 'logs'
VERSIONS = json.loads((ROOT / 'versions.json').read_text())

PG_CONTAINER, PG_VOLUME, PG_PORT = 'rl-postgres', 'rl-pgdata', 55432
PG_IMAGE = 'postgres:17-alpine'
REGISTRY_CONTAINER, REGISTRY_PORT = 'rl-registry', 5001
CLUSTER, API_PORT, APPS_PORT = 'release-lab', 8090, 8081
ROLES = ('read', 'developer', 'admin', 'builder', 'deployer')
TOOLS = {'docker': 'Docker Desktop (or Docker Engine on Linux)', 'k3d': 'k3d (local Kubernetes)',
         'kubectl': 'kubectl', 'git': 'Git', 'node': 'Node.js 20+', 'npm': 'npm (comes with Node.js)',
         'trivy': 'Trivy (image scanner; optional, see scan setting)'}


def sh(*args, check=True, capture=False, **kwargs):
    result = subprocess.run(list(args), text=True, capture_output=capture, **kwargs)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip() if capture else ''
        raise SystemExit(f"Command failed: {' '.join(args)}\n{detail}")
    return result


def docker_ok(*args):
    return sh('docker', *args, check=False, capture=True).returncode == 0


def write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) if not isinstance(data, str) else data)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


# ---------------------------------------------------------------- check

def cmd_check(_args=None, quiet=False):
    missing = []
    for tool, label in TOOLS.items():
        found = shutil.which(tool)
        if not quiet:
            print(f"  {'ok ' if found else 'MISSING'}  {tool:8} {label}")
        if not found and tool != 'trivy':
            missing.append(tool)
    if shutil.which('docker') and not docker_ok('info'):
        print('  Docker is installed but not running: start Docker Desktop and wait until it says "Engine running".')
        missing.append('docker (not running)')
    if sys.version_info < (3, 12):
        print(f'  Python {sys.version.split()[0]} found; 3.12 or newer is required.')
        missing.append('python>=3.12')
    try:
        import fastapi, psycopg, alembic  # noqa: F401
    except ImportError:
        print('  Backend Python packages are missing: pip install -r requirements-backend.txt (inside .venv).')
        missing.append('python packages')
    if missing:
        raise SystemExit('Install the missing tools first (docs/RUN_LOCALLY.md, step 1): ' + ', '.join(missing))
    if not quiet:
        print('All required tools found.' + ('' if shutil.which('trivy') else
              ' Trivy is missing, so builds will skip the vulnerability scan.'))


# ---------------------------------------------------------------- containers and cluster

def ensure_container(name, run_args):
    state = sh('docker', 'inspect', '-f', '{{.State.Running}}', name, check=False, capture=True)
    if state.returncode != 0:
        print(f'Creating container {name} ...')
        sh('docker', 'run', '-d', '--name', name, '--restart', 'unless-stopped', *run_args)
    elif state.stdout.strip() != 'true':
        print(f'Starting container {name} ...')
        sh('docker', 'start', name)


def start_postgres(password):
    ensure_container(PG_CONTAINER, ['-e', f'POSTGRES_PASSWORD={password}', '-v', f'{PG_VOLUME}:/var/lib/postgresql/data',
                                    '-p', f'127.0.0.1:{PG_PORT}:5432', PG_IMAGE])
    for _ in range(60):
        if docker_ok('exec', PG_CONTAINER, 'pg_isready', '-U', 'postgres', '-h', '127.0.0.1'):
            return
        time.sleep(1)
    raise SystemExit('PostgreSQL did not become ready; see: docker logs rl-postgres')


def cluster_exists():
    listed = sh('k3d', 'cluster', 'list', '-o', 'json', capture=True)
    return any(c.get('name') == CLUSTER for c in json.loads(listed.stdout or '[]'))


def start_cluster():
    config = LOCAL / 'k3d.yaml'
    config.write_text(f"""apiVersion: k3d.io/v1alpha5
kind: Simple
metadata:
  name: {CLUSTER}
servers: 1
agents: 0
image: {VERSIONS['k3s_image']}
kubeAPI:
  hostIP: 127.0.0.1
  hostPort: "6550"
ports:
  - port: 127.0.0.1:{APPS_PORT}:80
    nodeFilters: [loadbalancer]
registries:
  config: |
    mirrors:
      "localhost:{REGISTRY_PORT}":
        endpoint:
          - http://{REGISTRY_CONTAINER}:5000
options:
  k3d:
    wait: true
  k3s:
    extraArgs:
      - arg: --disable=metrics-server
        nodeFilters: [server:*]
  kubeconfig:
    updateDefaultKubeconfig: false
    switchCurrentContext: false
""")
    if not cluster_exists():
        print('Creating the k3d cluster (first time: downloads ~200 MB, takes a few minutes) ...')
        sh('k3d', 'cluster', 'create', '--config', str(config))
    else:
        print('Starting the k3d cluster ...')
        sh('k3d', 'cluster', 'start', CLUSTER)
    # The cluster pulls built images from the registry container by name.
    joined = sh('docker', 'network', 'connect', f'k3d-{CLUSTER}', REGISTRY_CONTAINER, check=False, capture=True)
    if joined.returncode != 0 and 'already exists' not in (joined.stderr or ''):
        raise SystemExit('Could not connect the registry to the cluster network: ' + joined.stderr.strip())
    kubeconfig = sh('k3d', 'kubeconfig', 'get', CLUSTER, capture=True).stdout
    write_private(LOCAL / 'kubeconfig.yaml', kubeconfig)
    print('Waiting for the cluster node ...')
    sh('kubectl', '--kubeconfig', str(LOCAL / 'kubeconfig.yaml'), 'wait', '--for=condition=Ready', 'node', '--all',
       '--timeout=180s')


# ---------------------------------------------------------------- database and configuration

def load_or_make_secrets():
    path = CFG / 'local-secrets.json'
    data = read_json(path, {})
    changed = False
    def need(key, make):
        nonlocal changed
        if key not in data:
            data[key], changed = make(), True
    need('postgres_password', lambda: secrets.token_urlsafe(18))
    need('runtime_password', lambda: secrets.token_urlsafe(18))
    need('migrator_password', lambda: secrets.token_urlsafe(18))
    need('callback_secret', lambda: secrets.token_urlsafe(36))
    need('api_keys', lambda: {role: f'rl-{role}-' + secrets.token_hex(16) for role in ROLES})
    # Encrypts project secrets in the database: never change it once secrets are stored.
    need('secrets_key', lambda: base64.b64encode(secrets.token_bytes(32)).decode())
    if changed:
        write_private(path, data)
    return data


def oauth_blocks():
    blocks = {}
    for name in ('google', 'github'):
        client_id, secret = os.environ.get(f'{name.upper()}_CLIENT_ID'), os.environ.get(f'{name.upper()}_CLIENT_SECRET')
        if client_id and secret:
            blocks[name] = {'client_id': client_id, 'client_secret': secret,
                            'redirect_uri': f'http://127.0.0.1:{API_PORT}/auth/{name}/callback'}
    return blocks


def write_configs(s):
    url = 'postgresql+psycopg://{}:{}@127.0.0.1:' + str(PG_PORT) + '/release_state'
    runtime = {'database_url': url.format('release_state_runtime', s['runtime_password']),
               'api_keys': {hashlib.sha256(key.encode()).hexdigest(): role for role, key in s['api_keys'].items()},
               'callback_secret': s['callback_secret'],
               'secrets': {'active': 'k1', 'keys': {'k1': s['secrets_key']}},
               'accounts': {'signup': True, 'admins': ['admin']}}
    previous = read_json(CFG / 'runtime.json', {})
    runtime.update({k: previous[k] for k in ('google', 'github') if k in previous})   # keep sign-in set up earlier
    runtime.update(oauth_blocks())
    write_private(CFG / 'runtime.json', runtime)
    write_private(CFG / 'migration.json', {'database_url': url.format('release_state_migrator', s['migrator_password'])})
    write_private(CFG / 'bootstrap.json', {'database_url': url.format('postgres', s['postgres_password'])})
    builder = {'api_url': f'http://127.0.0.1:{API_PORT}', 'api_key': s['api_keys']['builder'],
               'registry': f'localhost:{REGISTRY_PORT}', 'push': True,
               'scan': 'required' if shutil.which('trivy') else 'off'}
    write_private(CFG / 'builder.json', builder)
    write_private(CFG / 'deployer.json', {
        'api_url': f'http://127.0.0.1:{API_PORT}', 'api_key': s['api_keys']['deployer'],
        'kubeconfig': str(LOCAL / 'kubeconfig.yaml'),
        'ingress': {'class_name': 'traefik', 'base_domain': 'localtest.me', 'controller_namespace': 'kube-system',
                    'controller_labels': {'app.kubernetes.io/name': 'traefik'}, 'public_scheme': 'http',
                    'public_port': APPS_PORT, 'probe_origin': f'http://127.0.0.1:{APPS_PORT}'}})
    write_private(CFG / 'keys.json', s['api_keys'])
    return runtime


def env_for_backend():
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUNBUFFERED='1',
               RELEASE_CONFIG_FILE=str(CFG / 'runtime.json'), RELEASE_MIGRATION_CONFIG_FILE=str(CFG / 'migration.json'),
               RELEASE_BOOTSTRAP_CONFIG_FILE=str(CFG / 'bootstrap.json'),
               RELEASE_BUILDER_CONFIG_FILE=str(CFG / 'builder.json'),
               RELEASE_DEPLOYER_CONFIG_FILE=str(CFG / 'deployer.json'))
    return env


def migrate(s):
    print('Preparing the database (roles + migrations) ...')
    import psycopg
    for _ in range(20):
        try:
            conn = psycopg.connect(host='127.0.0.1', port=PG_PORT, dbname='postgres', user='postgres',
                                   password=s['postgres_password'], autocommit=True, connect_timeout=5)
            break
        except psycopg.OperationalError:
            time.sleep(1)
    else:
        raise SystemExit('Cannot reach PostgreSQL on 127.0.0.1:%d. If rl-pgdata was created with another password, '
                         'run `python scripts/local_dev.py reset --yes` and `up` again.' % PG_PORT)
    with conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname='release_state'").fetchone():
            conn.execute('CREATE DATABASE release_state')
    code = ("from backend.security import configure_database, connect, provision_roles\n"
            "from backend.config import load_settings\n"
            "import json, os\n"
            "boot = json.load(open(os.environ['RELEASE_BOOTSTRAP_CONFIG_FILE']))['database_url']\n"
            "runtime = json.load(open(os.environ['RELEASE_CONFIG_FILE']))['database_url']\n"
            "migration = json.load(open(os.environ['RELEASE_MIGRATION_CONFIG_FILE']))['database_url']\n"
            "with connect(boot) as c:\n    provision_roles(c, runtime, migration); configure_database(c)\n"
            "from alembic import command\nfrom alembic.config import Config\n"
            "command.upgrade(Config('alembic.ini'), 'head')\n"
            "with connect(boot) as c:\n    configure_database(c)\n")
    sh(sys.executable, '-c', code, cwd=ROOT, env=env_for_backend())


def ensure_admin():
    marker = LOCAL / 'admin-password.txt'
    if marker.exists():
        return
    password = 'Rl-' + secrets.token_urlsafe(15)
    env = dict(env_for_backend(), RELEASE_NEW_PASSWORD=password)
    made = sh(sys.executable, '-m', 'backend.create_user', '--username', 'admin', '--email', 'admin@example.com',
              '--name', 'Platform admin', cwd=ROOT, env=env, check=False, capture=True)
    if made.returncode == 0:
        write_private(marker, password + '\n')
        print('Created the platform admin account "admin".')
    else:
        print('Note: admin account not created (' + (made.stderr or made.stdout).strip().splitlines()[-1] + ').'
              ' Create one with: python -m backend.create_user --username admin --email you@example.com')


def build_frontend(force=False):
    dist = ROOT / 'frontend' / 'dist' / 'index.html'
    if dist.exists() and not force:
        return
    npm = shutil.which('npm') or 'npm'
    print('Building the web portal (npm ci + npm run build) ...')
    sh(npm, 'ci', cwd=ROOT / 'frontend')
    sh(npm, 'run', 'build', cwd=ROOT / 'frontend')


def cmd_up(args):
    cmd_check(quiet=True)
    LOCAL.mkdir(exist_ok=True)
    s = load_or_make_secrets()
    start_postgres(s['postgres_password'])
    ensure_container(REGISTRY_CONTAINER, ['-p', f'127.0.0.1:{REGISTRY_PORT}:5000', 'registry:2'])
    if not args.no_cluster:
        start_cluster()
    runtime = write_configs(s)
    migrate(s)
    ensure_admin()
    build_frontend(force=args.rebuild_frontend)
    signin = ', '.join(k for k in ('google', 'github') if k in runtime) or 'username + password only'
    print(f"""
Ready. Next: python scripts/local_dev.py run
  Portal:      http://127.0.0.1:{API_PORT}/
  Admin login: admin / {(LOCAL / 'admin-password.txt').read_text().strip() if (LOCAL / 'admin-password.txt').exists() else '(see note above)'}
  Sign-in:     {signin}
  Apps go live at http://<project>.localtest.me:{APPS_PORT}""")


# ---------------------------------------------------------------- run

def pump(name, stream, log):
    for line in stream:
        log.write(line)
        log.flush()
        sys.stdout.write(f'[{name}] {line}')
        sys.stdout.flush()


def wait_for_api(timeout=60):
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{API_PORT}/', timeout=2):
                return True
        except Exception:
            time.sleep(1)
    return False


def cmd_run(args):
    if not (CFG / 'runtime.json').exists():
        raise SystemExit('Run `python scripts/local_dev.py up` first.')
    LOGS.mkdir(parents=True, exist_ok=True)
    env = env_for_backend()
    services = [('api', [sys.executable, '-m', 'uvicorn', 'backend.api:create_app', '--factory', '--host', '127.0.0.1',
                         '--port', str(API_PORT)])]
    if not args.api_only:
        services += [('builder', [sys.executable, '-u', '-m', 'backend.build_worker']),
                     ('deployer', [sys.executable, '-u', '-m', 'backend.deploy_worker'])]
    procs, threads = [], []
    for i, (name, command) in enumerate(services):
        log = open(LOGS / f'{name}.log', 'a', encoding='utf-8')
        proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding='utf-8', errors='replace')
        procs.append((name, proc))
        t = threading.Thread(target=pump, args=(name, proc.stdout, log), daemon=True)
        t.start()
        threads.append(t)
        if i == 0 and not wait_for_api():
            print('[run] The API did not answer within 60 s; see the [api] lines above.')
    print(f'\n[run] Portal: http://127.0.0.1:{API_PORT}/   (Ctrl+C stops everything; logs in .local/logs/)\n')
    try:
        while all(p.poll() is None for _, p in procs):
            time.sleep(1)
        for name, p in procs:
            if p.poll() is not None:
                print(f'[run] {name} exited with code {p.returncode}; stopping the others.')
    except KeyboardInterrupt:
        print('\n[run] Stopping ...')
    finally:
        for _, p in procs:
            if p.poll() is None:
                p.terminate()
        for _, p in procs:
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()


# ---------------------------------------------------------------- status / down / reset

def cmd_status(_args):
    for name in (PG_CONTAINER, REGISTRY_CONTAINER):
        state = sh('docker', 'inspect', '-f', '{{.State.Status}}', name, check=False, capture=True)
        print(f'  {name:12} {state.stdout.strip() if state.returncode == 0 else "not created"}')
    print(f"  {'cluster':12} {'created' if shutil.which('k3d') and cluster_exists() else 'not created'}")
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{API_PORT}/', timeout=2):
            print(f'  {"api":12} running at http://127.0.0.1:{API_PORT}/')
    except Exception:
        print(f'  {"api":12} not running (python scripts/local_dev.py run)')


def cmd_down(_args):
    if shutil.which('k3d') and cluster_exists():
        sh('k3d', 'cluster', 'stop', CLUSTER, check=False)
    for name in (REGISTRY_CONTAINER, PG_CONTAINER):
        sh('docker', 'stop', name, check=False, capture=True)
    print('Stopped. Data is kept; `up` starts it again.')


def cmd_reset(args):
    if not args.yes:
        raise SystemExit('This deletes the local database, registry images, cluster and .local/. Add --yes to confirm.')
    if shutil.which('k3d') and cluster_exists():
        sh('k3d', 'cluster', 'delete', CLUSTER, check=False)
    for name in (REGISTRY_CONTAINER, PG_CONTAINER):
        sh('docker', 'rm', '-f', name, check=False, capture=True)
    sh('docker', 'volume', 'rm', PG_VOLUME, check=False, capture=True)
    shutil.rmtree(LOCAL, ignore_errors=True)
    print('Reset complete.')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('check').set_defaults(func=cmd_check)
    up = sub.add_parser('up')
    up.add_argument('--no-cluster', action='store_true', help='skip Kubernetes (builds work, deploys will not)')
    up.add_argument('--rebuild-frontend', action='store_true')
    up.set_defaults(func=cmd_up)
    run = sub.add_parser('run')
    run.add_argument('--api-only', action='store_true', help='only the API + portal, no workers')
    run.set_defaults(func=cmd_run)
    sub.add_parser('status').set_defaults(func=cmd_status)
    sub.add_parser('down').set_defaults(func=cmd_down)
    reset = sub.add_parser('reset')
    reset.add_argument('--yes', action='store_true')
    reset.set_defaults(func=cmd_reset)
    args = parser.parse_args()
    os.chdir(ROOT)
    args.func(args)


if __name__ == '__main__':
    if hasattr(signal, 'SIGINT'):
        signal.signal(signal.SIGINT, signal.default_int_handler)
    main()
