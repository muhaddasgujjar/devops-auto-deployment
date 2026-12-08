"""Build worker behaviour with a real local Git repository and stand-ins for Docker, Trivy and the API."""
import base64
import json
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

from backend.build_worker import BuildFailure, BuildWorker, Runner, check_repository_host, clean, network_reason

DIGEST = 'sha256:' + 'c' * 64


def public_dns(host, port, proto=None):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('140.82.112.3', port))]


class FakeResponse:
    def __init__(self, status, body): self.status_code, self.body = status, body
    def json(self): return self.body
    def raise_for_status(self):
        if self.status_code >= 400: raise AssertionError(f'unexpected HTTP {self.status_code}')


class FakeApi:
    """Records builder reports; can simulate a cancellation request or a lost lease."""
    def __init__(self, cancel_after=None, lose_lease=False):
        self.events, self.cancel_after, self.lose_lease = [], cancel_after, lose_lease
    def post(self, path, json=None):
        if path == '/builder/claim': return FakeResponse(200, None)
        if self.lose_lease: return FakeResponse(409, {'detail': 'lease lost'})
        self.events.append(json)
        cancel = self.cancel_after is not None and len(self.events) > self.cancel_after
        return FakeResponse(200, {'state': json.get('state') or 'x', 'cancel_requested': cancel})
    @property
    def states(self): return [(e['state']) for e in self.events if e.get('state')]
    @property
    def final(self): return [e for e in self.events if e.get('state')][-1]
    @property
    def lines(self): return [l['line'] for e in self.events for l in e['logs']]


class ToolRunner(Runner):
    """Real subprocesses for Git; scripted output for docker and trivy."""
    def __init__(self, build_exit=0, vulnerabilities=(), slow=False, build_output=()):
        self.build_exit, self.vulnerabilities, self.slow, self.commands = build_exit, list(vulnerabilities), slow, []
        self.build_output = list(build_output)
    def run(self, args, *, on_line, timeout, cwd=None, env=None, should_stop=lambda: False, tick=lambda: None):
        self.commands.append(args)
        if args[0] == 'git':
            return super().run(args, on_line=on_line, timeout=timeout, cwd=cwd, env=env, should_stop=should_stop, tick=tick)
        if args[0] == 'docker' and args[1] == 'build':
            for step in ('#1 [internal] load build definition from Dockerfile', '#5 [2/3] RUN pip install -r requirements.txt'):
                on_line(step); tick()
                if should_stop(): from backend.build_worker import Cancelled; raise Cancelled()
            for line in self.build_output:
                on_line(line)
            return self.build_exit
        if args[:3] == ['docker', 'image', 'inspect']:
            on_line(DIGEST); return 0
        if args[0] == 'trivy':
            Path(args[args.index('--output') + 1]).write_text(json.dumps({'Results': [{'Vulnerabilities': self.vulnerabilities}]}))
            return 0
        raise AssertionError(f'unexpected command {args}')


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='build-worker-test-')
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def repo(self, files, branch='main'):
        path = self.root / 'origin'
        path.mkdir()
        for name, content in files.items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(content)
        git = ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'init.defaultBranch=' + branch, '-c', 'commit.gpgsign=false']
        subprocess.run(git + ['init', '-q', str(path)], check=True)
        subprocess.run(git + ['-C', str(path), 'add', '.'], check=True)
        subprocess.run(git + ['-C', str(path), 'commit', '-qm', 'init'], check=True)
        return path.resolve().as_uri(), subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()

    def worker(self, api, runner=None, scan='required', which=lambda name: '/usr/bin/' + name):
        return BuildWorker({'work_dir': str(self.root), 'scan': scan}, client=api, runner=runner or ToolRunner(),
                           resolve=public_dns, allow_file_urls=True, which=which)

    def build(self, url, branch='main', port=8080):
        return {'id': 'build-1', 'lease_id': 'l' * 36, 'project': 'shop-api', 'number': 7, 'repository_url': url,
                'branch': branch, 'runtime': {'port': port, 'health_path': '/healthz'}}

    APP = {'Dockerfile': 'FROM python:3.12-slim\nCOPY . /app\nEXPOSE 8080\nCMD ["python","/app/app.py"]\n', 'app.py': 'print(1)\n'}

    def test_successful_build_reports_each_stage_in_order(self):
        url, commit = self.repo(self.APP)
        api, runner = FakeApi(), ToolRunner()
        self.assertEqual(self.worker(api, runner).process(self.build(url)), 'succeeded')
        self.assertEqual(api.states, ['building', 'scanning', 'succeeded'])
        self.assertEqual(api.events[[e.get('state') for e in api.events].index('building')]['source_commit'], commit)
        self.assertEqual(api.final['image'], f'release-lab/shop-api:{commit[:12]}-b7')
        self.assertEqual((api.final['image_digest'], api.final['scan']['high']), (DIGEST, 0))
        self.assertTrue(any('exposes the configured port 8080' in l for l in api.lines))
        build_cmd = next(c for c in runner.commands if c[:2] == ['docker', 'build'])
        self.assertFalse((Path(build_cmd[-1]) / '.git').exists() if Path(build_cmd[-1]).exists() else False)
        self.assertEqual(list(self.root.glob('release-build-*')), [], 'work directory is removed')

    def test_git_metadata_is_not_in_build_context(self):
        url, _ = self.repo(self.APP)
        seen = {}
        class Inspecting(ToolRunner):
            def run(inner, args, **kw):
                if args[:2] == ['docker', 'build']: seen['git'] = (Path(args[-1]) / '.git').exists(); seen['app'] = (Path(args[-1]) / 'app.py').exists()
                return super().run(args, **kw)
        self.worker(FakeApi(), Inspecting()).process(self.build(url))
        self.assertEqual(seen, {'git': False, 'app': True})

    def test_host_paths_never_reach_the_log(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        self.worker(api).process(self.build(url))
        joined = '\n'.join(api.lines)
        self.assertNotIn(str(self.root), joined)
        self.assertNotIn(str(self.root).replace('\\', '/'), joined)
        self.assertIn('<workspace>', joined)

    def test_unrecognised_project_without_dockerfile_fails_with_actionable_reason(self):
        url, _ = self.repo({'README.md': 'hello\n', 'main.go': 'package main\n'})
        api = FakeApi()
        self.assertEqual(self.worker(api).process(self.build(url)), 'failed')
        self.assertEqual((api.final['failure_stage'], api.states), ('building', ['building', 'failed']))
        self.assertIn('No Dockerfile', api.final['failure_reason'])
        self.assertIn('Node.js', api.final['failure_reason'])

    def test_project_without_dockerfile_builds_with_generated_one(self):
        url, _ = self.repo({'package.json': json.dumps({'scripts': {'start': 'node server.js'}}), 'package-lock.json': '{}',
                            'server.js': '', '.env': 'SECRET=1\n'})
        seen = {}
        class Inspecting(ToolRunner):
            def run(inner, args, **kw):
                if args[:2] == ['docker', 'build']:
                    dockerfile = Path(args[args.index('-f') + 1])
                    seen.update(dockerfile=dockerfile.read_text(), ignore=Path(str(dockerfile) + '.dockerignore').read_text(),
                                outside_context=Path(args[-1]) not in dockerfile.parents, label='release-lab.dockerfile=node' in args)
                return super().run(args, **kw)
        api = FakeApi()
        self.assertEqual(self.worker(api, Inspecting()).process(self.build(url, port=3000)), 'succeeded')
        self.assertIn('FROM node:22-alpine', seen['dockerfile'])
        self.assertIn('EXPOSE 3000', seen['dockerfile'])
        self.assertNotIn('\r', seen['dockerfile'])
        self.assertIn('.env', seen['ignore'].splitlines())
        self.assertTrue(seen['outside_context'] and seen['label'], 'generated files never enter the build context')
        self.assertTrue(any('Detected Node.js 22 (npm)' in l for l in api.lines))
        self.assertTrue(any(l.strip() == 'CMD ["sh", "-c", "exec node server.js"]' for l in api.lines), 'the generated Dockerfile is shown in the log')

    def test_failed_generated_build_suggests_own_dockerfile(self):
        url, _ = self.repo({'app.py': 'print(1)\n'})
        api = FakeApi()
        self.assertEqual(self.worker(api, ToolRunner(build_exit=1)).process(self.build(url)), 'failed')
        self.assertIn('generated by the platform', api.final['failure_reason'])

    def test_app_folder_is_the_build_context(self):
        url, _ = self.repo({'README.md': 'monorepo', 'apps/web/package.json': '{"scripts": {"start": "node server.js"}}',
                            'apps/web/server.js': '', 'apps/api/secret.txt': 'not for web'})
        api, runner = FakeApi(), ToolRunner()
        build = {**self.build(url), 'root_directory': 'apps/web', 'start_command': 'node server.js --web'}
        seen = {}
        class Inspecting(ToolRunner):
            def run(inner, args, **kw):
                if args[:2] == ['docker', 'build']:
                    seen['files'] = sorted(p.name for p in Path(args[-1]).iterdir())
                    seen['dockerfile'] = Path(args[args.index('-f') + 1]).read_text()
                return super().run(args, **kw)
        self.assertEqual(self.worker(api, Inspecting()).process(build), 'succeeded')
        self.assertEqual(seen['files'], ['package.json', 'server.js'])
        self.assertIn('exec node server.js --web', seen['dockerfile'])
        self.assertTrue(any('Building the app in apps/web/' in l for l in api.lines))

    def test_missing_app_folder_fails_with_the_setting_named(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        self.worker(api).process({**self.build(url), 'root_directory': 'apps/web'})
        self.assertEqual(api.final['failure_stage'], 'building')
        self.assertIn('App folder setting', api.final['failure_reason'])

    def test_start_command_with_own_dockerfile_is_reported_as_unused(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        self.worker(api).process({**self.build(url), 'start_command': 'python other.py'})
        self.assertTrue(any('Start command setting is not used' in l for l in api.lines))

    def test_own_dockerfile_is_used_without_generated_one(self):
        url, _ = self.repo(self.APP)
        runner = ToolRunner()
        self.worker(FakeApi(), runner).process(self.build(url))
        build_cmd = next(c for c in runner.commands if c[:2] == ['docker', 'build'])
        self.assertNotIn('-f', build_cmd)
        self.assertIn('release-lab.dockerfile=dockerfile', build_cmd)

    def test_unknown_branch_fails_while_fetching(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        self.worker(api).process(self.build(url, branch='release/9'))
        self.assertEqual((api.states, api.final['failure_stage']), (['failed'], 'fetching'))
        self.assertIn("Branch 'release/9' was not found", api.final['failure_reason'])

    def test_docker_missing_is_reported_honestly(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        self.worker(api, which=lambda name: None).process(self.build(url))
        self.assertIn('Docker is not available', api.final['failure_reason'])

    def test_failed_docker_build_points_to_the_log(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        self.worker(api, ToolRunner(build_exit=1)).process(self.build(url))
        self.assertEqual(api.final['failure_stage'], 'building')
        self.assertIn('RUN pip install', ' '.join(api.lines))

    # Seen on a real build when Docker Desktop had just started: BuildKit could not resolve Docker Hub's CDN.
    DNS_FAILURE = ('#8 ERROR: failed to copy: httpReadSeeker: failed open: failed to do request: Get "https://production.cloudfront.'
                   'docker.com/registry-v2/blobs/x": dial tcp: lookup production.cloudfront.docker.com: no such host')

    def test_network_failure_during_build_says_try_again_not_fix_the_dockerfile(self):
        url, _ = self.repo({'app.py': 'print(1)\n'})
        api = FakeApi()
        self.worker(api, ToolRunner(build_exit=1, build_output=[self.DNS_FAILURE])).process(self.build(url))
        reason = api.final['failure_reason']
        self.assertEqual(api.final['failure_stage'], 'building')
        self.assertIn('could not reach the network', reason)
        self.assertIn('not a problem with your project', reason)
        self.assertNotIn('Dockerfile', reason)

    def test_repository_token_reaches_git_only_through_its_environment_and_is_masked(self):
        url, _ = self.repo(self.APP)
        token, seen = 'ghp_hunter2TestToken0123456789abcdef', []
        class Recording(ToolRunner):
            def run(inner, args, **kw):
                seen.append((list(args), dict(kw.get('env') or {})))
                if args[0] == 'git' and 'ls-remote' in args:
                    kw['on_line'](f'remote: echoing {token} back')    # a server or tool that prints the credential
                return super().run(args, **kw)
        api = FakeApi()
        job = {**self.build(url), 'repository_credentials': {'username': 'x-access-token', 'token': token}}
        self.assertEqual(self.worker(api, Recording()).process(job), 'succeeded')
        pair = base64.b64encode(f'x-access-token:{token}'.encode()).decode()
        git_calls = [(a, e) for a, e in seen if a[0] == 'git' and ('ls-remote' in a or 'clone' in a)]
        self.assertEqual(len(git_calls), 2)
        for args, env in git_calls:
            self.assertFalse(any(token in x or pair in x for x in args), 'never in argv or the URL')
            self.assertEqual(env['GIT_CONFIG_VALUE_0'], f'Authorization: Basic {pair}')
            self.assertTrue(env['GIT_CONFIG_KEY_0'].startswith('http.file:'))
            self.assertEqual(args[args.index('http.followRedirects=false') - 1], '-c')
        for args, env in seen:
            if args[0] != 'git':
                self.assertFalse(any(token in v or pair in v for v in env.values()), f'{args[:2]} must not see the token')
                self.assertFalse(any(token in x for x in args))
        self.assertTrue(any('remote: echoing [secret] back' in l for l in api.lines))
        self.assertFalse(any(token in l or pair in l for l in api.lines))
        self.assertTrue(any('Using the project repository token' in l for l in api.lines))

    def test_unreadable_private_repository_suggests_a_token(self):
        api = FakeApi()
        self.worker(api).process(self.build((self.root / 'missing').as_uri()))
        self.assertIn('add a repository token', api.final['failure_reason'])

    def test_registry_rate_limit_is_explained(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        line = 'ERROR: toomanyrequests: You have reached your unauthenticated pull rate limit.'
        self.worker(api, ToolRunner(build_exit=1, build_output=[line])).process(self.build(url))
        self.assertIn('rate limiting', api.final['failure_reason'])

    def test_project_error_keeps_the_dockerfile_reason(self):
        url, _ = self.repo({'app.py': 'print(1)\n'})
        api = FakeApi()
        output = ['ERROR: Could not find a version that satisfies the requirement flask==99.0', 'npm ERR! code E404']
        self.worker(api, ToolRunner(build_exit=1, build_output=output)).process(self.build(url))
        self.assertIn('generated by the platform', api.final['failure_reason'])
        self.assertNotIn('network', api.final['failure_reason'])

    def test_network_reason_recognises_git_pip_npm_and_apk_errors(self):
        for line in ("fatal: unable to access 'https://github.com/a/b.git/': Failed to connect to github.com port 443",
                     "fatal: unable to access 'https://github.com/a/b.git/': Could not resolve host: github.com",
                     'Temporary failure in name resolution', 'npm error request to https://registry.npmjs.org/x failed, reason: getaddrinfo EAI_AGAIN',
                     'WARNING: fetching https://dl-cdn.alpinelinux.org/alpine/v3.24/main: DNS lookup error',
                     'net/http: TLS handshake timeout'):
            self.assertIsNotNone(network_reason([line], 'Cloning the repository'), line)
        for line in ("fatal: repository 'https://github.com/a/b.git/' not found", 'error: failed to solve: process "/bin/sh -c npm ci" did not complete',
                     'ModuleNotFoundError: No module named flask'):
            self.assertIsNone(network_reason([line], 'The image build'), line)

    def test_vulnerabilities_block_the_build_and_are_recorded(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        vulns = [{'VulnerabilityID': 'CVE-1', 'PkgName': 'openssl', 'Severity': 'CRITICAL', 'FixedVersion': '3.0.9'},
                 {'VulnerabilityID': 'CVE-2', 'PkgName': 'zlib', 'Severity': 'HIGH'}]
        self.worker(api, ToolRunner(vulnerabilities=vulns)).process(self.build(url))
        self.assertEqual((api.final['state'], api.final['failure_stage']), ('failed', 'scanning'))
        self.assertEqual((api.final['scan']['critical'], api.final['scan']['high']), (1, 1))
        self.assertTrue(any('CRITICAL CVE-1 in openssl (fixed in 3.0.9)' in l for l in api.lines))

    def test_scan_policy(self):
        url, _ = self.repo(self.APP)
        required = FakeApi()
        self.worker(required, which=lambda n: None if n == 'trivy' else '/usr/bin/' + n).process(self.build(url))
        self.assertIn('Trivy is not installed', required.final['failure_reason'])
        off = FakeApi()
        self.worker(off, scan='off').process(self.build(url))
        self.assertEqual(off.states, ['building', 'succeeded'])

    def test_port_mismatch_and_missing_expose_are_warned(self):
        url, _ = self.repo({'Dockerfile': 'FROM nginx\nEXPOSE 80\n'})
        api = FakeApi()
        self.worker(api).process(self.build(url, port=3000))
        self.assertTrue(any('exposes 80, but the project is configured for port 3000' in l for l in api.lines))

    def test_cancellation_stops_the_running_step(self):
        url, _ = self.repo(self.APP)
        api = FakeApi(cancel_after=1)
        self.assertEqual(self.worker(api).process(self.build(url)), 'cancelled')
        self.assertEqual(api.states[-1], 'cancelled')

    def test_lost_lease_stops_without_further_reports(self):
        url, _ = self.repo(self.APP)
        self.assertEqual(self.worker(FakeApi(lose_lease=True)).process(self.build(url)), 'lease_lost')

    def test_source_size_limit(self):
        url, _ = self.repo({**self.APP, 'big.bin': 'x' * 2048})
        api = FakeApi()
        worker = self.worker(api); worker.config['max_source_mb'] = 0.001
        worker.process(self.build(url))
        self.assertIn('larger than the limit', api.final['failure_reason'])

    def test_repository_host_must_be_public_https(self):
        def resolver(address):
            return lambda host, port, proto=None: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, port))]
        for address in ('127.0.0.1', '10.0.0.5', '192.168.1.10', '169.254.169.254', '::1'):
            with self.subTest(address=address), self.assertRaises(BuildFailure):
                check_repository_host('https://git.example.com/a/b.git', resolver(address))
        for url in ('http://github.com/a/b', 'https://u:p@github.com/a/b', 'file:///etc'):
            with self.subTest(url=url), self.assertRaises(BuildFailure):
                check_repository_host(url, public_dns)
        self.assertEqual(check_repository_host('https://github.com/a/b.git', public_dns), ['140.82.112.3'])
        def unknown(*_a, **_k): raise socket.gaierror()
        with self.assertRaises(BuildFailure) as missing: check_repository_host('https://nope.invalid/a', unknown)
        self.assertIn('Check the repository URL', missing.exception.reason)
        self.assertIn('lost its network connection', missing.exception.reason)
        def offline(*_a, **_k): raise socket.gaierror(socket.EAI_AGAIN, 'Temporary failure in name resolution')
        with self.assertRaises(BuildFailure) as temporary: check_repository_host('https://github.com/a/b.git', offline)
        self.assertIn('could not reach the network', temporary.exception.reason)
        self.assertNotIn('repository URL', temporary.exception.reason)

    def test_file_urls_are_refused_unless_explicitly_allowed(self):
        url, _ = self.repo(self.APP)
        api = FakeApi()
        BuildWorker({'work_dir': str(self.root)}, client=api, runner=ToolRunner(), resolve=public_dns).process(self.build(url))
        self.assertEqual(api.final['failure_stage'], 'fetching')

    def test_log_lines_are_cleaned(self):
        self.assertEqual(clean('\x1b[32mgreen\x1b[0m\n'), 'green')
        self.assertEqual(clean('10%\r50%\r100%'), '100%')
        self.assertEqual(len(clean('x' * 5000)), 2000)


@unittest.skipUnless(shutil.which('git'), 'git is required')
class RunnerTests(unittest.TestCase):
    def test_timeout_kills_the_process(self):
        import sys
        with self.assertRaises(TimeoutError):
            Runner().run([sys.executable, '-c', 'import time; time.sleep(30)'], on_line=lambda l: None, timeout=1)


if __name__ == '__main__':
    unittest.main()


class WatchTests(unittest.TestCase):
    """The branch poller: reads heads with git ls-remote and reports them; never clones, never leaks the token."""
    setUp, tearDown, repo, worker, APP = WorkerTests.setUp, WorkerTests.tearDown, WorkerTests.repo, WorkerTests.worker, WorkerTests.APP
    class WatchApi(FakeApi):
        def __init__(self, items):
            super().__init__(); self.items, self.reports, self.claims = items, [], 0
        def post(self, path, json=None):
            if path == '/builder/watch/claim':
                self.claims += 1; return FakeResponse(200, self.items)
            if path.startswith('/builder/watch/'):
                self.reports.append((path.rsplit('/', 1)[1], json)); return FakeResponse(200, {'action': 'none'})
            return super().post(path, json)

    def test_reports_the_branch_head_and_errors_and_is_throttled(self):
        url, commit = self.repo(self.APP)
        token = 'ghp_hunter2TestToken0123456789abcdef'
        api = self.WatchApi([{'project': 'shop-api', 'repository_url': url, 'branch': 'main',
                              'repository_credentials': {'username': 'x-access-token', 'token': token}},
                             {'project': 'other', 'repository_url': url, 'branch': 'missing'}])
        runner = ToolRunner()
        worker = self.worker(api, runner)
        clock = iter([100.0, 100.0, 105.0, 200.0, 200.0])
        self.assertEqual(worker.watch(now=lambda: next(clock)), 2)
        self.assertEqual(api.reports[0], ('shop-api', {'commit': commit}))
        self.assertEqual(api.reports[1][0], 'other')
        self.assertIn("Branch 'missing' was not found", api.reports[1][1]['error'])
        self.assertEqual(worker.watch(now=lambda: next(clock)), 0, 'not again within 15 seconds')
        self.assertEqual(api.claims, 1)
        self.assertEqual(worker.watch(now=lambda: next(clock)), 2)
        self.assertFalse(any('clone' in c for c in runner.commands))
        self.assertFalse(any(token in x for c in runner.commands for x in c))
        self.assertEqual(list(self.root.glob('release-watch-*')), [], 'temporary folders are removed')

    def test_polling_can_be_turned_off(self):
        api = self.WatchApi([])
        worker = BuildWorker({'work_dir': str(self.root), 'scan': 'required', 'watch_seconds': 0}, client=api, runner=ToolRunner(),
                             resolve=public_dns, allow_file_urls=True, which=lambda n: '/usr/bin/' + n)
        self.assertEqual(worker.watch(), 0)
        self.assertEqual(api.claims, 0)
