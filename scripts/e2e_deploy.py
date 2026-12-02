"""End-to-end check of onboarding, build and deployment against real services.

Needs PostgreSQL, Docker, a registry the cluster can pull from, a Kubernetes context, kubectl, git and trivy.
Starts the real API, build worker and deploy worker, then drives them only through the public API:

  1. register a project for a public Git branch
  2. build: fetch, docker build, Trivy scan, push to the registry
  3. deploy: the new version must become ready, pass the release check and answer on its public address
  4. switch the app into error mode: pods stay healthy, the release check (error rate) fails, the previous version is restored
  5. remove a required setting and redeploy: the app crashes, the cause is diagnosed, the previous version is restored
  6. a build of a missing branch fails while fetching with a clear reason

Writes a JSON summary and the service logs to E2E_OUTPUT (default output/e2e). Exits non-zero on any failed check.
"""
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get('E2E_OUTPUT', ROOT / 'output' / 'e2e'))
PG = {k: os.environ.get('E2E_PG_' + k.upper(), d) for k, d in (('host', '127.0.0.1'), ('port', '5432'), ('user', 'postgres'), ('password', 'postgres'))}
REPO = os.environ.get('E2E_REPOSITORY', 'https://github.com/muhaddasgujjar/devops-auto-deployment.git')
BRANCH = os.environ.get('E2E_BRANCH', 'e2e/sample-app')
REGISTRY = os.environ.get('E2E_REGISTRY', 'k3d-registry.localhost:5001')
CONTEXT = os.environ.get('E2E_KUBE_CONTEXT')
INGRESS_PORT = int(os.environ.get('E2E_INGRESS_PORT', '8081'))
BASE_DOMAIN = os.environ.get('E2E_BASE_DOMAIN', 'localtest.me')
API = 'http://127.0.0.1:8090'
SLUG = 'e2e-sample'
checks, processes = [], []


def check(name, ok, detail=''):
    checks.append({'check': name, 'passed': bool(ok), 'detail': detail})
    print(('PASS ' if ok else 'FAIL ') + name + (f' — {detail}' if detail else ''), flush=True)
    return ok


def url(user, password, db='release_state'):
    return f"postgresql+psycopg://{user}:{password}@{PG['host']}:{PG['port']}/{db}"


def prepare_database(secrets_dir):
    from backend.security import configure_database, connect, provision_roles
    with psycopg.connect(host=PG['host'], port=PG['port'], user=PG['user'], password=PG['password'], dbname='postgres', autocommit=True) as conn:
        conn.execute('DROP DATABASE IF EXISTS release_state WITH (FORCE)')
        conn.execute('CREATE DATABASE release_state')
    bootstrap = url(PG['user'], PG['password'])
    runtime, migration = url('release_state_runtime', secrets.token_urlsafe(18)), url('release_state_migrator', secrets.token_urlsafe(18))
    with connect(bootstrap) as conn:
        provision_roles(conn, runtime, migration); configure_database(conn)
    (secrets_dir / 'migration.json').write_text(json.dumps({'database_url': migration}))
    env = {**os.environ, 'RELEASE_MIGRATION_CONFIG_FILE': str(secrets_dir / 'migration.json')}
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], cwd=ROOT, env=env, check=True)
    with connect(bootstrap) as conn:
        configure_database(conn)
    return runtime


def start(name, args, env):
    log = open(OUT / f'{name}.log', 'w', encoding='utf-8')
    process = subprocess.Popen(args, cwd=ROOT, env={**os.environ, **env}, stdout=log, stderr=subprocess.STDOUT)
    processes.append(process)
    return process


def wait(client, path, done, timeout, label):
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        last = client.get(path).json()
        if last.get('state') in done:
            return last
        time.sleep(3)
    raise TimeoutError(f'{label} did not finish within {timeout}s (last state {last and last.get("state")})')


def logs(client, path):
    return [x['line'] for x in client.get(path + '/logs', params={'limit': 1000}).json()['lines']]


def http_check(namespace):
    """Fetch the app from inside its namespace (the NetworkPolicy allows same-namespace clients)."""
    name = 'probe-' + secrets.token_hex(3)
    args = ['kubectl'] + (['--context', CONTEXT] if CONTEXT else []) + ['-n', namespace, 'run', name, '--rm', '-i', '--restart=Never',
            '--image=busybox:1.37.0', '--quiet', '--', 'wget', '-qO-', '-T', '5', 'http://app/']
    result = subprocess.run(args, capture_output=True, text=True, timeout=120)
    return result.stdout + result.stderr


def public_get(path='/'):
    """Fetch through the ingress controller exactly as a visitor of the public address would."""
    try:
        response = httpx.get(f'http://127.0.0.1:{INGRESS_PORT}{path}', headers={'Host': f'{SLUG}.{BASE_DOMAIN}'}, timeout=10, trust_env=False)
        return response.status_code, response.text
    except httpx.HTTPError as error:
        return None, str(error)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    secrets_dir = OUT / 'secrets'; secrets_dir.mkdir(exist_ok=True)
    sys.path.insert(0, str(ROOT))
    runtime = prepare_database(secrets_dir)
    keys = {role: secrets.token_urlsafe(32) for role in ('developer', 'admin', 'builder', 'deployer')}
    (secrets_dir / 'runtime.json').write_text(json.dumps({'database_url': runtime, 'callback_secret': secrets.token_urlsafe(40),
        'api_keys': {hashlib.sha256(v.encode()).hexdigest(): k for k, v in keys.items()}}))
    (secrets_dir / 'builder.json').write_text(json.dumps({'api_url': API, 'api_key': keys['builder'], 'registry': REGISTRY,
                                                          'push': True, 'scan': 'required'}))
    (secrets_dir / 'deployer.json').write_text(json.dumps({'api_url': API, 'api_key': keys['deployer'], 'context': CONTEXT,
        'progress_seconds': 90, 'stability_seconds': 15, 'check_requests': 40,
        'ingress': {'class_name': 'traefik', 'base_domain': BASE_DOMAIN, 'controller_namespace': 'kube-system',
                    'controller_labels': {'app.kubernetes.io/name': 'traefik'}, 'public_port': INGRESS_PORT,
                    'probe_origin': f'http://127.0.0.1:{INGRESS_PORT}'}}))
    start('api', [sys.executable, '-m', 'uvicorn', 'backend.api:create_app', '--factory', '--host', '127.0.0.1', '--port', '8090'],
          {'RELEASE_CONFIG_FILE': str(secrets_dir / 'runtime.json')})
    client = httpx.Client(base_url=API, headers={'X-API-Key': keys['developer']}, timeout=30, trust_env=False)
    for _ in range(60):
        try:
            if client.get('/health/live').status_code == 200: break
        except httpx.HTTPError: pass
        time.sleep(1)
    start('build-worker', [sys.executable, '-u', '-m', 'backend.build_worker'], {'RELEASE_BUILDER_CONFIG_FILE': str(secrets_dir / 'builder.json')})
    start('deploy-worker', [sys.executable, '-u', '-m', 'backend.deploy_worker'], {'RELEASE_DEPLOYER_CONFIG_FILE': str(secrets_dir / 'deployer.json')})
    summary = {'repository': REPO, 'branch': BRANCH, 'registry': REGISTRY}
    try:
        # 1. onboarding
        created = client.post('/projects', json={'slug': SLUG, 'display_name': 'E2E sample', 'repository_url': REPO, 'branch': BRANCH,
                                                'port': 8080, 'replicas': 2, 'cpu_millicores': 100, 'memory_mib': 64, 'env': {'GREETING': 'hello'},
                                                'check_path': '/cgi-bin/check', 'max_error_percent': 5, 'max_p95_ms': 1000})
        check('project registered', created.status_code == 201, created.text[:200])

        # 2. build
        build = client.post(f'/projects/{SLUG}/builds').json()
        build = wait(client, f"/projects/{SLUG}/builds/{build['number']}", {'succeeded', 'failed', 'cancelled'}, 900, 'build')
        summary['build'] = {k: build[k] for k in ('number', 'state', 'source_commit', 'image', 'image_digest', 'scan', 'failure_stage', 'failure_reason')}
        build_logs = logs(client, f"/projects/{SLUG}/builds/{build['number']}")
        (OUT / 'build-1.log').write_text('\n'.join(build_logs), encoding='utf-8')
        check('build succeeded', build['state'] == 'succeeded', build.get('failure_reason') or build['image'])
        check('image pinned by registry digest', (build['image'] or '').startswith(REGISTRY + f'/{SLUG}@sha256:'), build['image'] or '')
        check('vulnerability scan recorded', bool(build.get('scan')) and build['scan'].get('tool') == 'trivy', json.dumps(build.get('scan'))[:200])
        check('exact commit recorded', bool(build.get('source_commit')), build.get('source_commit') or '')
        if build['state'] != 'succeeded':
            raise RuntimeError('build failed; later steps need an image')

        # 3. deploy
        first = client.post(f'/projects/{SLUG}/deployments', json={'build': build['number']}).json()
        first = wait(client, f"/projects/{SLUG}/deployments/{first['number']}", {'live', 'failed', 'rolled_back'}, 600, 'deployment')
        summary['deployment_live'] = {k: first[k] for k in ('number', 'state', 'image', 'manifest_sha256', 'url', 'checks', 'failure_reason', 'diagnosis')}
        (OUT / 'deploy-1.log').write_text('\n'.join(logs(client, f"/projects/{SLUG}/deployments/{first['number']}")), encoding='utf-8')
        check('deployment went live', first['state'] == 'live', first.get('failure_reason') or '')
        measured = first.get('checks') or {}
        check('release check passed with measured numbers', measured.get('passed') is True and measured.get('requests') == 40,
              f"errors {measured.get('error_percent')}%, p95 {measured.get('p95_ms')} ms, statuses {measured.get('statuses')}")
        check('public address recorded', first.get('url') == f'http://{SLUG}.{BASE_DOMAIN}:{INGRESS_PORT}', str(first.get('url')))
        status, page = public_get('/')
        check('live app answers on its public address', status == 200 and 'release-lab-e2e-sample: deployed' in page, f'{status} {page.strip()[:120]}')
        page = http_check('rl-' + SLUG)
        check('live app answers HTTP inside the cluster', 'release-lab-e2e-sample: deployed' in page, page.strip()[:160])

        # 4. healthy pods but failing requests: only the release check can catch this
        version = client.get(f'/projects/{SLUG}').json()['version']
        client.patch(f'/projects/{SLUG}', json={'expected_version': version, 'env': {'GREETING': 'hello', 'MODE': 'error'}})
        erroring = client.post(f'/projects/{SLUG}/deployments', json={'build': build['number']}).json()
        erroring = wait(client, f"/projects/{SLUG}/deployments/{erroring['number']}", {'live', 'failed', 'rolled_back'}, 600, 'error-mode deployment')
        summary['deployment_error_mode'] = {k: erroring[k] for k in ('number', 'state', 'checks', 'failure_reason', 'diagnosis')}
        (OUT / 'deploy-error-mode.log').write_text('\n'.join(logs(client, f"/projects/{SLUG}/deployments/{erroring['number']}")), encoding='utf-8')
        bad = erroring.get('checks') or {}
        check('error-mode version was rolled back by the release check', erroring['state'] == 'rolled_back'
              and (erroring.get('diagnosis') or {}).get('cause') == 'release_check', erroring.get('failure_reason') or '')
        check('release check measured the errors', (bad.get('error_percent') or 0) >= 50 and bad.get('passed') is False,
              f"errors {bad.get('error_percent')}%, statuses {bad.get('statuses')}")
        status, body = public_get('/cgi-bin/check')
        check('public address serves the previous healthy version again', status == 200 and body.strip() == 'ok', f'{status} {body.strip()[:60]}')

        # 5. broken update is diagnosed and rolled back
        version = client.get(f'/projects/{SLUG}').json()['version']
        client.patch(f'/projects/{SLUG}', json={'expected_version': version, 'env': {}})
        broken = client.post(f'/projects/{SLUG}/deployments', json={'build': build['number']}).json()
        broken = wait(client, f"/projects/{SLUG}/deployments/{broken['number']}", {'live', 'failed', 'rolled_back'}, 600, 'broken deployment')
        summary['deployment_broken'] = {k: broken[k] for k in ('number', 'state', 'failure_reason', 'diagnosis')}
        (OUT / 'deploy-2.log').write_text('\n'.join(logs(client, f"/projects/{SLUG}/deployments/{broken['number']}")), encoding='utf-8')
        diagnosis = broken.get('diagnosis') or {}
        check('broken update was rolled back', broken['state'] == 'rolled_back', broken.get('failure_reason') or '')
        check('diagnosis names the crash', diagnosis.get('cause') == 'crashing', diagnosis.get('summary', ''))
        check('diagnosis includes the app error line', any('Missing required environment variable GREETING' in l for l in diagnosis.get('logs', [])),
              ' | '.join(diagnosis.get('logs', [])[-3:]))
        states = {d['number']: d['state'] for d in client.get(f'/projects/{SLUG}/deployments').json()}
        check('previous version is still the live one', states.get(first['number']) == 'live', json.dumps(states))
        status, page = public_get('/')
        check('previous version still answers on its public address after rollback',
              status == 200 and 'release-lab-e2e-sample: deployed' in page, f'{status} {page.strip()[:120]}')

        # 6. missing branch fails clearly while fetching
        version = client.get(f'/projects/{SLUG}').json()['version']
        client.patch(f'/projects/{SLUG}', json={'expected_version': version, 'repository_url': REPO, 'branch': 'e2e/does-not-exist'})
        missing = client.post(f'/projects/{SLUG}/builds').json()
        missing = wait(client, f"/projects/{SLUG}/builds/{missing['number']}", {'succeeded', 'failed', 'cancelled'}, 300, 'missing-branch build')
        check('missing branch fails while fetching', missing['state'] == 'failed' and missing['failure_stage'] == 'fetching'
              and 'was not found' in (missing['failure_reason'] or ''), missing.get('failure_reason') or '')
    except Exception as error:
        check('scenario completed', False, f'{type(error).__name__}: {error}')
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try: process.wait(10)
            except subprocess.TimeoutExpired: process.kill()
        summary['checks'] = checks
        summary['passed'] = all(c['passed'] for c in checks) and bool(checks)
        (OUT / 'summary.json').write_text(json.dumps(summary, indent=2, default=str), encoding='utf-8')
        print(f"\n{sum(c['passed'] for c in checks)}/{len(checks)} checks passed", flush=True)
    sys.exit(0 if summary['passed'] else 1)


if __name__ == '__main__':
    main()
