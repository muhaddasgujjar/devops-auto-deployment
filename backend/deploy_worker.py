"""Deploy worker: roll a built image out to a project's namespace, verify it, and restore the previous version on failure.

Runs as the least-privilege `deployer` API role and needs a kubeconfig that may only manage `rl-*` namespaces.
"""
import json
import os
import signal
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from backend.build_worker import LeaseLost, Reporter, Runner, remove_tree
from backend.deploy_manifests import diagnose, evaluate, manifest, namespace_for, public_host, secret_tag


def masks(*value_maps):
    """Strings to hide from logs: each secret value, and each longer line of a multi-line value (keys, certificates).
    Very short values are skipped: hiding every "1" or "on" would make logs unreadable and protects nothing."""
    found = set()
    for values in value_maps:
        for value in (values or {}).values():
            found.update(x for x in [value, *value.splitlines()] if len(x.strip()) >= 4)
    return sorted(found, key=len, reverse=True)

DEFAULTS = {'kubectl': 'kubectl', 'kubeconfig': None, 'context': None, 'progress_seconds': 180,
            'stability_seconds': 15, 'command_timeout': 60, 'idle_seconds': 3,
            # Optional public address: {'class_name', 'base_domain', 'controller_namespace', 'controller_labels',
            #   'public_scheme', 'public_port', 'probe_origin'}. Without it apps stay cluster-internal and checks are skipped.
            'ingress': None, 'check_requests': 40, 'check_interval': 0.25, 'check_timeout': 5, 'route_wait_seconds': 90}


class DeployFailure(Exception):
    def __init__(self, stage, reason, diagnosis=None, checks=None):
        super().__init__(reason)
        self.stage, self.reason, self.diagnosis, self.checks = stage, reason, diagnosis, checks


class DeployWorker:
    def __init__(self, config, *, client=None, runner=None, sleep=time.sleep, http=None):
        self.config = {**DEFAULTS, **{k: v for k, v in config.items() if k not in ('api_url', 'api_key')}}
        if client is None:
            parsed = urlsplit(config['api_url'])
            if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost') or parsed.path not in ('', '/'):
                raise ValueError('The deployer only sends its key to a local API origin such as http://127.0.0.1:8090')
            client = httpx.Client(base_url=config['api_url'].rstrip('/'), headers={'X-API-Key': config['api_key']}, timeout=15,
                                  trust_env=False, follow_redirects=False)
        self.client, self.runner, self.sleep = client, runner or Runner(), sleep
        ingress = self.config['ingress']
        if ingress and urlsplit(ingress['probe_origin']).hostname not in ('127.0.0.1', 'localhost'):
            raise ValueError('ingress.probe_origin must be a local origin that reaches the ingress controller')
        self.http = http or httpx.Client(timeout=self.config['check_timeout'], trust_env=False, follow_redirects=False)

    def public_url(self, slug):
        ingress = self.config['ingress']
        if not ingress:
            return None
        port = ingress.get('public_port')
        return f"{ingress.get('public_scheme', 'http')}://{public_host(slug, ingress)}" + (f':{port}' if port else '')

    def get(self, host, path):
        """One request through the ingress controller, addressed to the project's public host name."""
        started = time.monotonic()
        try:
            response = self.http.get(self.config['ingress']['probe_origin'].rstrip('/') + path, headers={'Host': host})
            return response.status_code, time.monotonic() - started
        except httpx.HTTPError:
            return None, time.monotonic() - started

    def release_check(self, report, deployment):
        """Wait for the public route, then measure error rate and latency against the project's limits."""
        settings, host = deployment['settings'], public_host(deployment['project'], self.config['ingress'])
        report.log('system', f"Waiting for the public route {host} to reach the new version ...")
        attempts = max(1, self.config['route_wait_seconds'] // 2)   # one attempt every 2 s
        for attempt in range(attempts + 1):
            status, _ = self.get(host, settings['readiness_path'])
            if status is not None and 200 <= status < 300:
                break
            if attempt == attempts:
                # The pods already passed their health checks (sent as Host: localhost), so a 400 here is almost
                # always the app refusing the public host name.
                summary = (f'The app answers its health checks but rejects requests for {host} with HTTP 400. Frameworks that '
                           f'check the Host header need {host} allowed, for example Django ALLOWED_HOSTS or Rails config.hosts.'
                           if status == 400 else 'The ingress route never returned a healthy response.')
                raise DeployFailure('verifying', f"The public address did not start answering {settings['readiness_path']} within "
                                                 f"{self.config['route_wait_seconds']}s (last status: {status or 'no response'}).",
                                    {'cause': 'route', 'summary': summary, 'problems': []})
            self.sleep(2)
            report.tick()
        count = self.config['check_requests']
        report.log('system', f"Release check: {count} requests to {settings['check_path']}; limits {settings['max_error_percent']}% errors, "
                             f"p95 {settings['max_p95_ms']} ms.")
        samples = []
        for _ in range(count):
            samples.append(self.get(host, settings['check_path']))
            self.sleep(self.config['check_interval'])
            report.tick()
        result = evaluate(samples, settings)
        report.log('system' if result['passed'] else 'error',
                   f"{result['summary']} (p50 {result['p50_ms']} ms, statuses {result['statuses']})")
        if not result['passed']:
            raise DeployFailure('verifying', 'The new version failed its release check.',
                                {'cause': 'release_check', 'summary': result['summary'], 'problems': []}, checks=result)
        return result

    def kubectl(self, *args):
        base = [self.config['kubectl'], '--request-timeout=20s']
        if self.config['kubeconfig']:
            base += ['--kubeconfig', self.config['kubeconfig']]
        if self.config['context']:
            base += ['--context', self.config['context']]
        return base + list(args)

    def run(self, report, args, *, timeout=None, capture=None, quiet=False):
        def on_line(line):
            if capture is not None:
                capture.append(line)
            if not quiet:
                report.log('output', line)
        return self.runner.run(args, on_line=on_line, timeout=timeout or self.config['command_timeout'], tick=report.tick)

    def pods(self, report, namespace, number):
        output = []
        code = self.run(report, self.kubectl('-n', namespace, 'get', 'pods', '-l', f'release-lab/deployment={number}', '-o', 'json'),
                        capture=output, quiet=True)
        try:
            return json.loads('\n'.join(output)) if code == 0 else {'items': []}
        except ValueError:
            return {'items': []}

    def explain(self, report, deployment, namespace):
        """Collect pod status and the failing container's last log lines into a diagnosis.

        A crashed container's logs come from its previous run; a running one that fails its checks
        (often answering with an error) shows the reason in its current logs."""
        settings = deployment['settings']
        found = diagnose(self.pods(report, namespace, deployment['number']), settings, deployment['image'])
        failing = next((p for p in found['problems'] if p['kind'] in ('crashing', 'out_of_memory', 'not_ready', 'starting')), None)
        if failing:
            lines = []
            previous = ['--previous'] if failing['kind'] in ('crashing', 'out_of_memory') else []
            self.run(report, self.kubectl('-n', namespace, 'logs', failing['pod'], '-c', 'app', *previous, '--tail=30'), capture=lines, quiet=True)
            found['logs'] = [report.mask(line) for line in lines[-30:]]
        for problem in found['problems'][:5]:
            report.log('error', f"{problem['pod']}: {problem['kind'].replace('_', ' ')} — {problem['message']}")
        for line in found.get('logs', []):
            report.log('output', 'app> ' + line)
        report.log('error', found['summary'])
        return found

    def rollout(self, report, namespace):
        """Wait up to progress_seconds for the rollout. A Deployment whose previous rollout failed keeps its
        'exceeded its progress deadline' condition until the controller sees progress again, so right after a new
        apply (or a restore) kubectl can report that stale condition at once: keep waiting within our own budget."""
        budget = self.config['progress_seconds']
        deadline, attempt = time.monotonic() + budget, 0
        while True:
            remaining = max(1, round(deadline - time.monotonic()))
            output = []
            try:
                code = self.run(report, self.kubectl('-n', namespace, 'rollout', 'status', 'deployment/app', f'--timeout={remaining}s'),
                                timeout=remaining + 30, capture=output, quiet=attempt > 0)
            except TimeoutError:
                return False
            if code == 0:
                return True
            if 'exceeded its progress deadline' not in ' '.join(output) or deadline - time.monotonic() < 5:
                return False
            if attempt == 0:
                report.log('system', 'Kubernetes still shows the earlier rollout as stuck; waiting for it to pick up this one ...')
            attempt += 1
            self.sleep(3)
            report.tick()

    def stable(self, report, namespace, number):
        """After the rollout completes, pods must stay ready without restarting for a short window."""
        before = self.pods(report, namespace, number)
        restarts = {p['metadata']['name']: sum(c.get('restartCount', 0) for c in p.get('status', {}).get('containerStatuses', []))
                    for p in before.get('items', [])}
        self.sleep(self.config['stability_seconds'])
        report.tick()
        after = self.pods(report, namespace, number).get('items', [])
        if not after:
            return False
        for pod in after:
            statuses = pod.get('status', {}).get('containerStatuses', [])
            if not statuses or not all(c.get('ready') for c in statuses):
                return False
            if sum(c.get('restartCount', 0) for c in statuses) != restarts.get(pod['metadata']['name'], 0):
                return False
        return True

    def apply(self, report, deployment, workdir, name):
        text, digest = manifest(deployment, self.config['ingress'])
        path = workdir / f'{name}.json'
        path.write_text(text, encoding='utf-8')
        output = []
        code = self.run(report, self.kubectl('apply', '--server-side', '--force-conflicts', '--field-manager=release-lab', '-f', str(path)), capture=output)
        self.last_apply = (code, ' '.join(output).lower())
        return code == 0, digest

    def restore(self, report, deployment, namespace, workdir):
        """Re-apply the previous live version exactly as it was rendered, then wait for it."""
        previous = deployment['previous']
        report.log('system', f"Restoring the previous live version: deployment #{previous['number']} (build #{previous['build_number']}).", stage='rollback')
        ok, _ = self.apply(report, {**deployment, **previous, 'project': deployment['project']}, workdir, 'previous')
        if not (ok and self.rollout(report, namespace)):
            return False
        return self.settled(report, deployment['project'], previous['settings']) if self.config['ingress'] else True

    def prune_secrets(self, report, namespace, settings, other, stage):
        """Delete Secret objects of versions that no longer serve, keeping those of `settings`. Each earlier version was
        pruned when it went live, so only the other version involved here (`other`) can have left one behind.
        A failure leaves an unused object, never a broken app."""
        if not settings.get('secrets') and not (other or {}).get('secrets'):
            return
        tag = secret_tag(settings.get('secrets'))
        selector = 'release-lab/secrets' + (f',release-lab/secrets notin ({tag})' if tag else '')
        try:
            code = self.run(report, self.kubectl('-n', namespace, 'delete', 'secret', '-l', selector, '--ignore-not-found'), quiet=True)
        except TimeoutError:
            code = None
        if code != 0:
            report.log('warning', 'Old secret objects could not be removed from the namespace; they are unused and can be deleted later.',
                       stage=stage)

    def settled(self, report, slug, settings, needed=10):
        """After a restore, terminating pods of the failed version can still receive traffic for a few seconds.
        Only report the previous version as serving once the public address answers cleanly several times in a row."""
        host, streak = public_host(slug, self.config['ingress']), 0
        report.log('system', f"Confirming the public address serves the restored version ({needed} clean responses in a row) ...", stage='rollback')
        for _ in range(max(needed, self.config['route_wait_seconds'] * 2)):
            status, _ = self.get(host, settings.get('check_path', '/'))
            streak = streak + 1 if status is not None and status < 500 else 0
            if streak >= needed:
                report.log('system', 'The restored version is answering on the public address.', stage='rollback')
                return True
            self.sleep(0.5)
            report.tick()
        report.log('error', 'The public address kept returning errors after the restore.', stage='rollback')
        return False

    def process(self, deployment):
        report = Reporter(self.client, deployment, path=f"/deployer/deployments/{deployment['id']}/events",
                          stage='applying', stages=('verifying',))
        workdir = Path(tempfile.mkdtemp(prefix='release-deploy-'))
        report.hidden = [str(workdir)]
        report.secrets = masks(deployment.get('secret_values'), (deployment.get('previous') or {}).get('secret_values'))
        namespace = namespace_for(deployment['project'])
        try:
            try:
                settings = deployment['settings']
                report.log('system', f"Deploying {deployment['image']} to namespace {namespace}: {settings['replicas']} replica(s), "
                                     f"port {settings['port']}, {settings['cpu_millicores']}m CPU, {settings['memory_mib']} MiB"
                                     + (f", secrets {', '.join(sorted(settings['secrets']))}." if settings.get('secrets') else '.'))
                ok, digest = self.apply(report, deployment, workdir, 'desired')
                if not ok:
                    code, output = self.last_apply
                    if code == 127:
                        raise DeployFailure('applying', 'kubectl is not installed on the deploy host, so nothing was deployed.')
                    if any(x in output for x in ('unable to connect', 'connection refused', 'no configuration has been provided',
                                                 'dial tcp', 'i/o timeout', 'no such host', 'context was not found')):
                        raise DeployFailure('applying', 'The deploy worker cannot reach the Kubernetes cluster, so nothing was deployed. '
                                                        'Check that the cluster is running and the deployer kubeconfig is correct.')
                    raise DeployFailure('applying', 'Kubernetes rejected the deployment. See the log for the exact message.')
                report.log('system', f'Applied manifest sha256:{digest[:16]}. Waiting for the new version to become ready ...')
                report.state('verifying', manifest_sha256=digest)
                if not self.rollout(report, namespace):
                    raise DeployFailure('verifying', 'The new version did not become ready.', self.explain(report, deployment, namespace))
                report.log('system', f"All replicas ready. Watching for {self.config['stability_seconds']}s to confirm they stay healthy ...")
                if not self.stable(report, namespace, deployment['number']):
                    raise DeployFailure('verifying', 'The new version became ready but did not stay healthy.', self.explain(report, deployment, namespace))
                url, checks = self.public_url(deployment['project']), None
                if self.config['ingress']:
                    checks = self.release_check(report, deployment)
                else:
                    report.log('warning', 'No ingress is configured for this deployer: the app is reachable only inside the cluster '
                                          'and the release check was skipped.')
                self.prune_secrets(report, namespace, settings, (deployment.get('previous') or {}).get('settings'), 'verifying')
                report.log('system', f"Deployment #{deployment['number']} is live: build #{deployment['build_number']} serving in {namespace}"
                                     + (f' at {url}.' if url else '.'), stage='finished')
                report.state('live', url=url, checks=checks)
                return 'live'
            except DeployFailure as failure:
                reason = failure.reason + (' ' + failure.diagnosis['summary'] if failure.diagnosis else '')
                if failure.stage == 'verifying' and deployment.get('previous'):
                    if self.restore(report, deployment, namespace, workdir):
                        reason += f" The previous version (deployment #{deployment['previous']['number']}) was restored and is serving."
                        self.prune_secrets(report, namespace, deployment['previous']['settings'], settings, 'rollback')
                        report.log('warning', reason, stage='finished')
                        report.state('rolled_back', failure_stage=failure.stage, failure_reason=reason[:800], diagnosis=failure.diagnosis,
                                     checks=failure.checks)
                        return 'rolled_back'
                    reason += ' Restoring the previous version also failed; the project needs attention.'
                elif failure.stage == 'verifying' and deployment.get('previous_id'):
                    # The previous version exists but could not be handed over (its secrets are unreadable). Old pods that
                    # are still serving keep serving: a stuck rolling update never removes them, so do not scale anything.
                    reason += ' The previous version could not be restored automatically; the project needs attention.'
                elif failure.stage == 'verifying':
                    self.run(report, self.kubectl('-n', namespace, 'scale', 'deployment/app', '--replicas=0'))
                    reason += ' This was the first deployment, so it was scaled to zero to stop it restarting.'
                report.log('error', reason, stage='finished')
                report.state('failed', failure_stage=failure.stage, failure_reason=reason[:800], diagnosis=failure.diagnosis, checks=failure.checks)
                return 'failed'
            except (LeaseLost, httpx.HTTPError):
                raise
            except Exception as error:
                reason = f'Unexpected deploy worker error ({type(error).__name__}). The platform operator should check the deployer log.'
                report.log('error', reason, stage='finished')
                report.state('failed', failure_stage=report.stage if report.stage in ('applying', 'verifying') else 'applying', failure_reason=reason)
                return 'failed'
        except LeaseLost:
            return 'lease_lost'
        finally:
            remove_tree(workdir)

    def cycle(self):
        response = self.client.post('/deployer/claim')
        response.raise_for_status()
        deployment = response.json()
        return self.process(deployment) if deployment else 'idle'


def main():
    config = json.loads(Path(os.environ['RELEASE_DEPLOYER_CONFIG_FILE']).read_text())
    worker, stop = DeployWorker(config), threading.Event()
    for kind in (signal.SIGTERM, signal.SIGINT):
        signal.signal(kind, lambda *_: stop.set())
    while not stop.is_set():
        try:
            outcome = worker.cycle()
        except httpx.HTTPStatusError as error:
            if error.response.status_code in (401, 403):
                raise RuntimeError('Deployer key rejected; check the deployer role configuration') from None
            outcome = 'api_error'
        except httpx.HTTPError:
            outcome = 'api_unavailable'
        print(json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'outcome': outcome}), flush=True)
        if outcome in ('idle', 'api_error', 'api_unavailable'):
            stop.wait(DEFAULTS['idle_seconds'])


if __name__ == '__main__':
    main()
