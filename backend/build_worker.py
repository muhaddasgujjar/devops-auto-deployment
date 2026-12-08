"""Build worker: fetch a project's Git source safely, build a container image, scan it, report progress.

Repositories without a Dockerfile are built with a generated one (see backend.buildpacks).
Runs as the least-privilege `builder` API role. It executes untrusted Dockerfiles through the
container runtime, so production deployments must run it on a dedicated, isolated build host.
"""
import base64
import ipaddress
import json
import os
import queue
import re
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from backend import buildpacks

DEFAULTS = {'work_dir': None, 'registry': None, 'push': False, 'scan': 'required', 'docker': 'docker', 'trivy': 'trivy',
            'ls_remote_timeout': 30, 'clone_timeout': 180, 'build_timeout': 900, 'scan_timeout': 600,
            'max_source_mb': 200, 'max_source_files': 20000, 'idle_seconds': 3,
            'watch_seconds': 60}   # how often each auto-deploy project's branch is read; 0 turns polling off
ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
GIT_OPTIONS = ['-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always', '-c', 'credential.helper=',
               '-c', 'core.symlinks=false', '-c', 'init.templateDir=', '-c', 'submodule.recurse=false',
               '-c', 'core.fsmonitor=false', '-c', 'http.followRedirects=initial']


# Output that means the build host could not reach the network (DNS, connect, TLS, reset) or a
# registry refused it for rate limiting. Such failures are not the project's fault: the reason says
# to try again rather than pointing at the Dockerfile or the repository.
NETWORK_ERRORS = re.compile(
    r'no such host|temporary failure in name resolution|could not resolve host|name or service not known'
    r'|failed to connect to|network is unreachable|i/o timeout|tls handshake timeout|connection reset by peer'
    r'|connection timed out|getaddrinfo enotfound|eai_again|dns lookup error', re.IGNORECASE)
TEMPORARY_LOOKUP_ERRORS = {socket.EAI_AGAIN, 11002}   # 11002 = WSATRY_AGAIN on Windows
RATE_LIMITED = re.compile(r'toomanyrequests|you have reached your (?:unauthenticated )?pull rate limit', re.IGNORECASE)


def network_reason(lines, action):
    """A try-again reason when the output shows a network or rate-limit failure, else None."""
    if any(RATE_LIMITED.search(line) for line in lines):
        return (f'{action} failed because a container registry is rate limiting the build host. This is not a problem '
                'with your project; start the build again later.')
    if any(NETWORK_ERRORS.search(line) for line in lines):
        return (f'{action} failed because the build host could not reach the network (see the log for the host it could '
                'not reach). This is not a problem with your project; start the build again.')
    return None


class BuildFailure(Exception):
    """A user-facing failure: stage plus a reason the project owner can act on."""
    def __init__(self, stage, reason, **extra):
        super().__init__(reason)
        self.stage, self.reason, self.extra = stage, reason, extra


class Cancelled(Exception):
    pass


class LeaseLost(Exception):
    pass


def clean(line):
    line = ANSI.sub('', line.rstrip('\n')).split('\r')[-1]
    return ''.join(c for c in line if c == '\t' or ord(c) >= 32)[:2000]


def git_env(home):
    """Isolated Git environment: no user/system config, no credential helpers, never prompt."""
    keep = {k: v for k, v in os.environ.items() if k.upper() in ('PATH', 'SYSTEMROOT', 'TEMP', 'TMP', 'COMSPEC', 'PATHEXT')}
    return {**keep, 'HOME': str(home), 'USERPROFILE': str(home), 'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_CONFIG_GLOBAL': os.devnull, 'GCM_INTERACTIVE': 'never', 'GIT_ASKPASS': '', 'SSH_ASKPASS': '', 'GIT_LFS_SKIP_SMUDGE': '1'}


def with_repository_token(env, options, url, credentials, report):
    """Let git authenticate to the repository host without the token touching argv, the URL, .git/config or the log.

    The header goes through GIT_CONFIG_* environment variables, scoped to the repository's own origin, and redirects
    are refused so it cannot follow a redirect to another host.
    """
    parts = urlsplit(url)
    origin = f'{parts.scheme}://{parts.netloc}/'
    pair = base64.b64encode(f"{credentials['username']}:{credentials['token']}".encode()).decode()
    report.secrets.extend(sorted({credentials['token'], pair}, key=len, reverse=True))
    env = {**env, 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': f'http.{origin}.extraHeader',
           'GIT_CONFIG_VALUE_0': f'Authorization: Basic {pair}'}
    return env, [*options, '-c', 'http.followRedirects=false']   # the last -c for a key wins


def check_repository_host(url, resolve=socket.getaddrinfo):
    """Refuse repositories that resolve to loopback, private, link-local or otherwise non-public addresses."""
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password:
        raise BuildFailure('fetching', 'Only plain https:// repository URLs without credentials can be built.')
    try:
        addresses = {info[4][0] for info in resolve(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)}
    except socket.gaierror as error:
        if error.errno in TEMPORARY_LOOKUP_ERRORS:
            raise BuildFailure('fetching', f'The build host could not look up {parts.hostname} because it could not reach the network. '
                                           'This is not a problem with your project; start the build again.')
        # A host that does not exist and a build host that lost its network look the same here (on Windows both
        # are usually WSAHOST_NOT_FOUND), so name both causes rather than blaming the URL alone.
        raise BuildFailure('fetching', f'The repository host {parts.hostname} could not be found. Check the repository URL; '
                                       'if it is correct, the build host may have lost its network connection, so start the build again.')
    except UnicodeError:
        raise BuildFailure('fetching', f'The repository host {parts.hostname} could not be found. Check the repository URL.')
    for address in addresses:
        if not ipaddress.ip_address(address.split('%')[0]).is_global:
            raise BuildFailure('fetching', f'The repository host {parts.hostname} resolves to a private or reserved network address, which is not allowed.')
    return sorted(addresses)


def remove_tree(path):
    def writable(function, target, _):
        os.chmod(target, stat.S_IWRITE)
        function(target)
    if Path(path).exists():
        shutil.rmtree(path, onerror=writable)


class Runner:
    """Runs a command, streaming merged stdout/stderr lines, with a deadline and a stop check."""
    def run(self, args, *, on_line, timeout, cwd=None, env=None, should_stop=lambda: False, tick=lambda: None):
        try:
            process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', bufsize=1)
        except FileNotFoundError:
            return 127
        lines = queue.Queue()
        reader = threading.Thread(target=lambda: [lines.put(x) for x in process.stdout] and None, daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    on_line(clean(lines.get(timeout=0.5)))
                except queue.Empty:
                    if process.poll() is not None and not reader.is_alive():
                        break
                tick()
                if should_stop():
                    process.kill(); raise Cancelled()
                if time.monotonic() > deadline:
                    process.kill(); raise TimeoutError()
            while not lines.empty():
                on_line(clean(lines.get_nowait()))
            return process.wait()
        finally:
            if process.poll() is None:
                process.kill()
            process.stdout.close()


class QuietReport:
    """Stands in for a Reporter while polling branches: nothing is sent, but secrets are still collected for masking."""
    cancel_requested = False
    def __init__(self):
        self.secrets, self.lines = [], []
    def log(self, stream, line, stage=None):
        self.lines.append(line)
    def tick(self):
        pass


class Reporter:
    """Buffers log lines and reports state to the API. Every report renews the build lease."""
    def __init__(self, client, build, path=None, stage='fetching', stages=('building', 'scanning')):
        self.client, self.id, self.lease = client, build['id'], build['lease_id']
        self.path = path or f"/builder/builds/{build['id']}/events"
        self.buffer, self.last, self.cancel_requested, self.stage, self.stages = [], time.monotonic(), False, stage, stages
        self.hidden = []   # host paths that must never appear in user-visible logs
        self.secrets = []  # secret values an app might print; replaced before anything leaves the worker

    def mask(self, line):
        for value in self.secrets:
            line = line.replace(value, '[secret]')
        return line

    def log(self, stream, line, stage=None):
        line = self.mask(clean(self.mask(line)))   # before and after truncation, so a cut value is not half shown
        for path in self.hidden:
            line = line.replace(path, '<workspace>').replace(path.replace('\\', '/'), '<workspace>')
        self.buffer.append({'stage': stage or self.stage, 'stream': stream, 'line': line or ' '})
        if len(self.buffer) >= 50:
            self.flush()

    def tick(self):
        if self.buffer and time.monotonic() - self.last > 1 or time.monotonic() - self.last > 10:
            self.flush()

    def flush(self, **fields):
        while True:
            batch, self.buffer = self.buffer[:200], self.buffer[200:]
            response = self.client.post(self.path, json={'lease_id': self.lease, 'logs': batch, **fields})
            if response.status_code == 409:
                raise LeaseLost()
            response.raise_for_status()
            self.cancel_requested = response.json().get('cancel_requested', False)
            self.last = time.monotonic()
            fields = {}
            if not self.buffer:
                return

    def state(self, state, **fields):
        self.flush(state=state, **fields)
        if state in self.stages:
            self.stage = state


class BuildWorker:
    def __init__(self, config, *, client=None, runner=None, resolve=socket.getaddrinfo, allow_file_urls=False, which=shutil.which):
        self.config = {**DEFAULTS, **{k: v for k, v in config.items() if k not in ('api_url', 'api_key')}}
        if client is None:
            api_url = config['api_url']
            parsed = urlsplit(api_url)
            if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost') or parsed.path not in ('', '/'):
                raise ValueError('The builder only sends its key to a local API origin such as http://127.0.0.1:8090')
            client = httpx.Client(base_url=api_url.rstrip('/'), headers={'X-API-Key': config['api_key']}, timeout=15,
                                  trust_env=False, follow_redirects=False)
        self.client, self.runner, self.resolve, self.allow_file_urls, self.which = client, runner or Runner(), resolve, allow_file_urls, which

    # ------------------------------------------------------------------ stages
    def run(self, report, args, *, timeout, stage_stream='output', cwd=None, env=None, capture=None):
        def on_line(line):
            if capture is not None:
                capture.append(line)
            report.log(stage_stream, line)
        return self.runner.run(args, on_line=on_line, timeout=timeout, cwd=cwd, env=env,
                               should_stop=lambda: report.cancel_requested, tick=report.tick)

    def branch_head(self, url, branch, env, options, report, credentials=False):
        """The commit the branch points at, read with `git ls-remote` (no clone). Raises BuildFailure with a plain reason."""
        report.log('system', f'Resolving branch {branch} ...')
        output = []
        try:
            code = self.run(report, ['git', *options, 'ls-remote', '--heads', url, 'refs/heads/' + branch],
                            timeout=self.config['ls_remote_timeout'], env=env, capture=output)
        except TimeoutError:
            raise BuildFailure('fetching', 'The repository did not respond in time. Check the URL and try again.')
        if code == 127:
            raise BuildFailure('fetching', 'Git is not installed on the build host.')
        if code != 0:
            raise BuildFailure('fetching', network_reason(output, 'Reading the repository') or (
                'The repository could not be read with the project repository token. Check the URL, and that the token '
                'is still valid and has read access to this repository.' if credentials else
                'The repository could not be read. Check that the URL is correct and the repository is public. '
                'For a private repository, add a repository token in the project settings.'))
        match = next((m for m in (re.fullmatch(r'([0-9a-f]{40})\s+refs/heads/(.+)', x) for x in output) if m and m[2] == branch), None)
        if not match:
            raise BuildFailure('fetching', f"Branch '{branch}' was not found in the repository.")
        return match[1]

    def fetch(self, build, workdir, report):
        url, branch = build['repository_url'], build['branch']
        if not (self.allow_file_urls and url.startswith('file://')):
            addresses = check_repository_host(url, self.resolve)
            report.log('system', f'Repository host {urlsplit(url).hostname} resolves to public address(es) {", ".join(addresses[:3])}.')
        home = workdir / 'home'; home.mkdir()
        env, options = git_env(home), GIT_OPTIONS + (['-c', 'protocol.file.allow=always'] if self.allow_file_urls else [])
        credentials = build.get('repository_credentials')
        if credentials:
            env, options = with_repository_token(env, options, url, credentials, report)
            report.log('system', 'Using the project repository token (read-only access; it is not passed to the build).')
        commit = self.branch_head(url, branch, env, options, report, bool(credentials))
        source = workdir / 'source'
        report.log('system', f'{branch} is at {commit[:12]}. Cloning (shallow, no submodules) ...')
        tail = deque(maxlen=200)
        try:
            code = self.run(report, ['git', *options, 'clone', '--depth', '1', '--branch', branch, '--single-branch', '--no-tags',
                                     '--no-recurse-submodules', url, str(source)], timeout=self.config['clone_timeout'], env=env, capture=tail)
        except TimeoutError:
            raise BuildFailure('fetching', f"Cloning took longer than {self.config['clone_timeout']} seconds; the repository may be too large.")
        if code != 0:
            raise BuildFailure('fetching', network_reason(tail, 'Cloning the repository')
                               or 'Cloning the repository failed. See the log for the Git error.')
        head = []
        self.runner.run(['git', '-C', str(source), 'rev-parse', 'HEAD'], on_line=head.append, timeout=30, env=env)
        if head and re.fullmatch(r'[0-9a-f]{40}', head[0]) and head[0] != commit:
            report.log('warning', f'The branch moved while fetching; building the newer commit {head[0][:12]}.')
            commit = head[0]
        remove_tree(source / '.git')    # never ship repository metadata into the build context
        total, count = 0, 0
        for path in source.rglob('*'):
            if path.is_file():
                count += 1; total += path.stat().st_size
                if count > self.config['max_source_files'] or total > self.config['max_source_mb'] * 1024 * 1024:
                    raise BuildFailure('fetching', f"The source is larger than the limit ({self.config['max_source_mb']} MB or {self.config['max_source_files']} files).")
        report.log('system', f'Fetched {count} files ({total / 1048576:.1f} MB) at commit {commit[:12]}.')
        return source, commit

    def app_folder(self, source, folder, report):
        """The folder to build: the repository root, or the project's app folder inside it (monorepos)."""
        if not folder:
            return source
        path, root = source, source.resolve()
        for part in folder.split('/'):
            path = path / part
            if path.is_symlink() or not path.is_dir():
                raise BuildFailure('building', f'The app folder {folder} was not found in the repository at this commit. '
                                               'Check the App folder setting in the project.')
        if root not in path.resolve().parents:
            raise BuildFailure('building', f'The app folder {folder} is outside the repository.')
        report.log('system', f'Building the app in {folder}/ (App folder setting). Only this folder is sent to the build.')
        return path

    def prepare_dockerfile(self, source, workdir, port, report, start_command=None):
        """The app's Dockerfile, checked; or a generated one for a detected stack. Returns (path or None, kind)."""
        if (source / 'Dockerfile').exists() or (source / 'Dockerfile').is_symlink():
            self.check_dockerfile(source, port, report)
            if start_command:
                report.log('warning', 'The Start command setting is not used, because the app has its own Dockerfile. '
                                      'Set the command with CMD in the Dockerfile instead.')
            return None, 'dockerfile'
        try:
            plan = buildpacks.detect(source, port, start_command)
            ignore = buildpacks.dockerignore(source)
        except buildpacks.Unsupported as reason:
            raise BuildFailure('building', str(reason))
        path = workdir / 'Dockerfile.generated'
        path.write_text(plan.dockerfile, encoding='utf-8', newline='\n')
        # BuildKit reads <dockerfile>.dockerignore next to a Dockerfile in place of the context's own file.
        (workdir / 'Dockerfile.generated.dockerignore').write_text(ignore, encoding='utf-8', newline='\n')
        report.log('system', f'No Dockerfile found. Detected {plan.label}; building with the platform Dockerfile:')
        for line in plan.dockerfile.splitlines():
            report.log('system', '    ' + line)
        for note in plan.notes:
            report.log('warning', note)
        return path, plan.kind

    def check_dockerfile(self, source, port, report):
        dockerfile = source / 'Dockerfile'
        if dockerfile.is_symlink() or not dockerfile.is_file() or dockerfile.stat().st_size > 1024 * 1024:
            raise BuildFailure('building', 'The Dockerfile is not a regular file under 1 MB.')
        exposed = {int(p) for line in re.findall(r'(?im)^\s*EXPOSE\s+(.+)$', dockerfile.read_text(encoding='utf-8', errors='replace'))
                   for p in re.findall(r'\b(\d{2,5})(?:/tcp)?\b', line)}
        if not exposed:
            report.log('warning', f'The Dockerfile has no EXPOSE instruction. Make sure the app listens on port {port}.')
        elif port not in exposed:
            report.log('warning', f'The Dockerfile exposes {", ".join(map(str, sorted(exposed)))}, but the project is configured for port {port}. Deployment will expect port {port}.')
        else:
            report.log('system', f'The Dockerfile exposes the configured port {port}.')

    def build_image(self, build, source, commit, report, dockerfile=None, kind='dockerfile'):
        docker = self.config['docker']
        if not self.which(docker):
            raise BuildFailure('building', 'Docker is not available on the build host, so the image could not be built. Install Docker and start the builder again.')
        repository = f"{self.config['registry'].rstrip('/')}/{build['project']}" if self.config['registry'] else f"release-lab/{build['project']}"
        tag = f"{repository}:{commit[:12]}-b{build['number']}"
        env = {**os.environ, 'DOCKER_BUILDKIT': '1', 'BUILDKIT_PROGRESS': 'plain'}
        report.log('system', f'Building image {tag} ...')
        tail = deque(maxlen=200)
        try:
            code = self.run(report, [docker, 'build', '--pull', '--label', f"release-lab.project={build['project']}",
                                     '--label', f"release-lab.build={build['number']}", '--label', f'org.opencontainers.image.revision={commit}',
                                     '--label', f'release-lab.dockerfile={kind}',
                                     *(['-f', str(dockerfile)] if dockerfile else []), '-t', tag, str(source)], timeout=self.config['build_timeout'], env=env, capture=tail)
        except TimeoutError:
            raise BuildFailure('building', f"The image build took longer than {self.config['build_timeout'] // 60} minutes and was stopped.")
        if code != 0:
            raise BuildFailure('building', network_reason(tail, 'The image build') or 'docker build failed. The log above shows the failing Dockerfile step.' + (
                '' if kind == 'dockerfile' else ' The Dockerfile was generated by the platform; if your project needs '
                'different steps, add your own Dockerfile next to the app (the repository root, or the App folder if set).'))
        identity = []
        self.runner.run([docker, 'image', 'inspect', '--format', '{{.Id}}', tag], on_line=identity.append, timeout=60)
        if not identity or not re.fullmatch(r'sha256:[0-9a-f]{64}', identity[0]):
            raise BuildFailure('building', 'The built image could not be inspected.')
        image, digest = tag, identity[0]
        if self.config['registry'] and self.config['push']:
            report.log('system', f'Pushing {tag} ...')
            pushed = deque(maxlen=200)
            if self.run(report, [docker, 'push', tag], timeout=self.config['build_timeout'], capture=pushed) != 0:
                raise BuildFailure('building', network_reason(pushed, 'Pushing the image')
                                   or 'Pushing the image to the registry failed. See the log.')
            digests = []
            self.runner.run([docker, 'image', 'inspect', '--format', '{{json .RepoDigests}}', tag], on_line=digests.append, timeout=60)
            pinned = next((d for d in json.loads(digests[0] or '[]') if d.startswith(repository + '@sha256:')), None) if digests else None
            if not pinned:
                raise BuildFailure('building', 'The registry did not return an immutable digest for the pushed image.')
            image, digest = pinned, pinned.split('@', 1)[1]
        report.log('system', f'Image ready: {image}')
        return image, digest

    def scan(self, image, workdir, report):
        mode, trivy = self.config['scan'], self.config['trivy']
        if mode == 'off':
            report.log('warning', 'Vulnerability scanning is turned off for this builder.')
            return None
        if not self.which(trivy):
            if mode == 'required':
                raise BuildFailure('scanning', 'Trivy is not installed on the build host, and vulnerability scanning is required.')
            report.log('warning', 'Trivy is not installed; the image was not scanned.')
            return None
        output = workdir / 'scan.json'
        report.log('system', 'Scanning the image for HIGH and CRITICAL vulnerabilities ...')
        tail = deque(maxlen=200)
        try:
            code = self.run(report, [trivy, 'image', '--scanners', 'vuln', '--severity', 'HIGH,CRITICAL', '--format', 'json',
                                     '--output', str(output), '--quiet', image], timeout=self.config['scan_timeout'], capture=tail)
        except TimeoutError:
            raise BuildFailure('scanning', 'The vulnerability scan did not finish in time.')
        if code != 0 or not output.exists():
            raise BuildFailure('scanning', network_reason(tail, 'The vulnerability scan')
                               or 'The vulnerability scan could not complete. See the log.')
        findings = [{'id': v.get('VulnerabilityID'), 'package': v.get('PkgName'), 'severity': v.get('Severity'), 'fixed': v.get('FixedVersion')}
                    for result in (json.loads(output.read_text(encoding='utf-8')).get('Results') or [])
                    for v in (result.get('Vulnerabilities') or [])]
        summary = {'tool': 'trivy', 'critical': sum(f['severity'] == 'CRITICAL' for f in findings),
                   'high': sum(f['severity'] == 'HIGH' for f in findings), 'findings': findings[:20]}
        for item in findings[:20]:
            report.log('warning', f"{item['severity']} {item['id']} in {item['package']}" + (f" (fixed in {item['fixed']})" if item['fixed'] else ' (no fix yet)'))
        if findings:
            raise BuildFailure('scanning', f"{len(findings)} high or critical vulnerabilities found ({summary['critical']} critical, {summary['high']} high). "
                                           'Update the affected packages or base image and build again.', scan=summary)
        report.log('system', 'No HIGH or CRITICAL vulnerabilities found.')
        return summary

    # ------------------------------------------------------------------ job
    def process(self, build):
        report = Reporter(self.client, build)
        workdir = Path(tempfile.mkdtemp(prefix='release-build-', dir=self.config['work_dir']))
        report.hidden = sorted({str(workdir), str(workdir.resolve())}, key=len, reverse=True)
        try:
            try:
                def checkpoint():   # honour a cancellation that arrived between steps
                    if report.cancel_requested:
                        raise Cancelled()
                source, commit = self.fetch(build, workdir, report)
                report.state('building', source_commit=commit); checkpoint()
                app = self.app_folder(source, build.get('root_directory'), report)
                dockerfile, kind = self.prepare_dockerfile(app, workdir, build['runtime']['port'], report, build.get('start_command'))
                image, digest = self.build_image(build, app, commit, report, dockerfile, kind); report.flush(); checkpoint()
                scan = None
                if self.config['scan'] != 'off':
                    report.state('scanning', image=image, image_digest=digest); checkpoint()
                    scan = self.scan(image, workdir, report)
                report.flush(); checkpoint()
                report.log('system', f'Build #{build["number"]} succeeded: {image}', stage='finished')
                report.state('succeeded', image=image, image_digest=digest, scan=scan)
                return 'succeeded'
            except BuildFailure as failure:
                report.log('error', failure.reason, stage='finished')
                report.state('failed', failure_stage=failure.stage, failure_reason=failure.reason, **failure.extra)
                return 'failed'
            except Cancelled:
                report.log('system', 'Build stopped because it was cancelled.', stage='finished')
                report.state('cancelled')
                return 'cancelled'
            except (LeaseLost, httpx.HTTPError):
                raise
            except Exception as error:   # never leave a build hanging without a reason
                reason = f'Unexpected build worker error ({type(error).__name__}). The platform operator should check the builder log.'
                report.log('error', reason, stage='finished')
                report.state('failed', failure_stage=report.stage if report.stage != 'finished' else 'building', failure_reason=reason)
                return 'failed'
        except LeaseLost:
            return 'lease_lost'
        finally:
            remove_tree(workdir)

    def cycle(self):
        response = self.client.post('/builder/claim')
        response.raise_for_status()
        build = response.json()
        if build:
            return self.process(build)
        return 'watched' if self.watch() else 'idle'

    def watch(self, now=time.monotonic):
        """Read the branch head of each auto-deploy project that is due, and report it. Returns how many were read."""
        interval = self.config['watch_seconds']
        if not interval or now() - getattr(self, '_last_watch', -1e9) < min(15, interval):
            return 0
        self._last_watch = now()
        response = self.client.post('/builder/watch/claim', json={'interval_seconds': max(30, interval)})
        response.raise_for_status()
        for item in response.json():
            report = QuietReport()
            body = {}
            workdir = Path(tempfile.mkdtemp(prefix='release-watch-', dir=self.config['work_dir']))
            try:
                url = item['repository_url']
                if not (self.allow_file_urls and url.startswith('file://')):
                    check_repository_host(url, self.resolve)
                home = workdir / 'home'; home.mkdir()
                env, options = git_env(home), GIT_OPTIONS + (['-c', 'protocol.file.allow=always'] if self.allow_file_urls else [])
                credentials = item.get('repository_credentials')
                if credentials:
                    env, options = with_repository_token(env, options, url, credentials, report)
                body = {'commit': self.branch_head(url, item['branch'], env, options, report, bool(credentials))}
            except BuildFailure as failure:
                body = {'error': failure.reason[:500]}
            finally:
                remove_tree(workdir)
            # The reason is the worker's own wording, never git output, so it cannot carry the token.
            self.client.post(f"/builder/watch/{item['project']}", json=body).raise_for_status()
        return len(response.json())


def main():
    config = json.loads(Path(os.environ['RELEASE_BUILDER_CONFIG_FILE']).read_text())
    worker, stop = BuildWorker(config), threading.Event()
    for kind in (signal.SIGTERM, signal.SIGINT):
        signal.signal(kind, lambda *_: stop.set())
    while not stop.is_set():
        try:
            outcome = worker.cycle()
        except httpx.HTTPStatusError as error:
            if error.response.status_code in (401, 403):
                raise RuntimeError('Builder key rejected; check the builder role configuration') from None
            outcome = 'api_error'
        except httpx.HTTPError:
            outcome = 'api_unavailable'
        print(json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'outcome': outcome}), flush=True)
        if outcome in ('idle', 'watched', 'api_error', 'api_unavailable'):
            stop.wait(DEFAULTS['idle_seconds'])


if __name__ == '__main__':
    main()
