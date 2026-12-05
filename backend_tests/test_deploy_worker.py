"""Manifest rendering, rollout diagnosis and the deploy worker against a scripted kubectl."""
import base64
import json
import unittest
from pathlib import Path

from backend.deploy_manifests import diagnose, evaluate, manifest, namespace_for, render
from backend.deploy_worker import DeployWorker
from test_build_worker import FakeApi

IMAGE = 'localhost:5001/shop-api@sha256:' + '1' * 64
OLD_IMAGE = 'localhost:5001/shop-api@sha256:' + '0' * 64
SETTINGS = {'port': 3000, 'health_path': '/healthz', 'readiness_path': '/ready', 'replicas': 2,
            'cpu_millicores': 500, 'memory_mib': 256, 'env': {'LOG_LEVEL': 'info'}}


def deployment(previous=False, **settings):
    item = {'id': 'dep-1', 'lease_id': 'l' * 36, 'project': 'shop-api', 'number': 4, 'build_number': 9, 'image': IMAGE,
            'settings': {**SETTINGS, **settings}, 'previous': None}
    if previous:
        item['previous'] = {'number': 3, 'build_number': 8, 'image': OLD_IMAGE, 'settings': {**SETTINGS, 'replicas': 1}}
    return item


def pod(name, ready=True, restarts=0, waiting=None, terminated=None, started=True, scheduled=True, message=''):
    status = {'name': 'app', 'ready': ready, 'started': started, 'restartCount': restarts,
              'state': {'waiting': {'reason': waiting, 'message': message}} if waiting else {'running': {}},
              'lastState': {'terminated': terminated} if terminated else {}}
    conditions = [] if scheduled else [{'type': 'PodScheduled', 'status': 'False', 'message': '0/1 nodes are available: Insufficient memory.'}]
    return {'metadata': {'name': name}, 'status': {'containerStatuses': [] if not scheduled else [status], 'conditions': conditions}}


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.items = {x['kind']: x for x in render(deployment())}
        self.container = self.items['Deployment']['spec']['template']['spec']['containers'][0]

    def test_project_gets_its_own_isolated_namespace(self):
        self.assertEqual(namespace_for('shop-api'), 'rl-shop-api')
        self.assertEqual({x['metadata'].get('namespace', x['metadata']['name']) for x in self.items.values()}, {'rl-shop-api'})
        self.assertEqual(self.items['Namespace']['metadata']['labels']['pod-security.kubernetes.io/enforce'], 'baseline')
        self.assertIn('NetworkPolicy', self.items)
        self.assertEqual(self.items['ResourceQuota']['spec']['hard'], {'pods': '7', 'limits.cpu': '1700m', 'limits.memory': '896Mi'})
        self.assertEqual(self.items['LimitRange']['spec']['limits'][0]['default'], {'cpu': '100m', 'memory': '64Mi'})

    def test_image_is_pinned_and_settings_are_applied(self):
        spec = self.items['Deployment']['spec']
        self.assertEqual((self.container['image'], spec['replicas']), (IMAGE, 2))
        self.assertEqual(self.container['ports'], [{'name': 'http', 'containerPort': 3000}])
        self.assertEqual(self.container['readinessProbe']['httpGet']['path'], '/ready')
        self.assertEqual(self.container['livenessProbe']['httpGet']['path'], '/healthz')
        for name in ('startupProbe', 'readinessProbe', 'livenessProbe'):
            self.assertEqual(self.container[name]['httpGet']['httpHeaders'], [{'name': 'Host', 'value': 'localhost'}],
                             'health checks must not depend on the pod IP, which host-checking frameworks reject')
        self.assertEqual(self.container['resources']['limits'], {'cpu': '500m', 'memory': '256Mi'})
        self.assertEqual(spec['strategy']['rollingUpdate'], {'maxUnavailable': 0, 'maxSurge': 1})
        self.assertEqual({e['name']: e['value'] for e in self.container['env']}, {'LOG_LEVEL': 'info', 'PORT': '3000'})

    def test_explicit_port_variable_wins(self):
        container = {x['kind']: x for x in render(deployment(env={'PORT': '9000'}))}['Deployment']['spec']['template']['spec']['containers'][0]
        self.assertEqual({e['name']: e['value'] for e in container['env']}['PORT'], '9000')

    def test_hardening(self):
        pod_spec = self.items['Deployment']['spec']['template']['spec']
        self.assertFalse(pod_spec['automountServiceAccountToken'])
        self.assertEqual(pod_spec['securityContext']['seccompProfile'], {'type': 'RuntimeDefault'})
        self.assertEqual(self.container['securityContext'], {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}})

    def test_rendering_is_deterministic_and_tracks_changes(self):
        self.assertEqual(manifest(deployment())[1], manifest(deployment())[1])
        self.assertNotEqual(manifest(deployment())[1], manifest(deployment(replicas=3))[1])
        self.assertEqual(json.loads(manifest(deployment())[0])['kind'], 'List')


SECRETS = {'DATABASE_URL': 'postgres://shop:hunter2-very-secret@db/shop', 'STRIPE_KEY': 'sk_live_0123456789'}


def with_secrets(item, values=SECRETS, ids=None, **settings):
    ids = ids or {name: f'id-{name.lower()}' for name in values}
    return {**item, 'settings': {**item['settings'], 'secrets': ids, **settings}, 'secret_values': dict(values)}


class SecretRenderTests(unittest.TestCase):
    def test_secrets_reach_the_app_through_a_secret_object_not_the_pod_spec(self):
        items = render(with_secrets(deployment()))
        secret = next(x for x in items if x['kind'] == 'Secret')
        self.assertTrue(secret['immutable'])
        self.assertEqual(secret['metadata']['namespace'], 'rl-shop-api')
        self.assertEqual({k: base64.b64decode(v).decode() for k, v in secret['data'].items()}, SECRETS)
        container = next(x for x in items if x['kind'] == 'Deployment')['spec']['template']['spec']['containers'][0]
        refs = {e['name']: e['valueFrom']['secretKeyRef'] for e in container['env'] if 'valueFrom' in e}
        self.assertEqual(refs['DATABASE_URL'], {'name': secret['metadata']['name'], 'key': 'DATABASE_URL'})
        self.assertNotIn('hunter2', json.dumps(next(x for x in items if x['kind'] == 'Deployment')))
        self.assertEqual([e['name'] for e in container['env']], sorted(e['name'] for e in container['env']))

    def test_digest_tracks_secret_versions_but_never_values(self):
        base = manifest(with_secrets(deployment()))
        self.assertIn(base64.b64encode(SECRETS['DATABASE_URL'].encode()).decode(), base[0], 'the applied text carries the value')
        other_value = manifest(with_secrets(deployment(), {**SECRETS, 'DATABASE_URL': 'something else'}))
        self.assertEqual(base[1], other_value[1], 'the recorded digest must not depend on a value')
        new_version = manifest(with_secrets(deployment(), ids={'DATABASE_URL': 'id-2', 'STRIPE_KEY': 'id-stripe_key'}))
        self.assertNotEqual(base[1], new_version[1])
        self.assertNotEqual(render(with_secrets(deployment()))[3]['metadata']['name'],
                            render(with_secrets(deployment(), ids={'DATABASE_URL': 'id-2', 'STRIPE_KEY': 'x'}))[3]['metadata']['name'],
                            'a new value set gets a new Secret object, so pods of the old version keep their values')

    def test_missing_values_are_refused(self):
        item = with_secrets(deployment())
        item['secret_values'] = {'DATABASE_URL': 'x'}
        with self.assertRaises(ValueError):
            render(item)

    def test_no_secret_object_without_secrets(self):
        self.assertNotIn('Secret', {x['kind'] for x in render(deployment())})


class DiagnoseTests(unittest.TestCase):
    def cause(self, *pods):
        return diagnose({'items': list(pods)}, SETTINGS, IMAGE)

    def test_common_failures_get_specific_advice(self):
        self.assertIn('could not download', self.cause(pod('a', ready=False, started=False, waiting='ImagePullBackOff'))['summary'])
        crash = self.cause(pod('a', ready=False, waiting='CrashLoopBackOff', restarts=4, terminated={'exitCode': 1, 'reason': 'Error'}))
        self.assertEqual(crash['cause'], 'crashing')
        self.assertIn('code 1', crash['problems'][0]['message'])
        finished = self.cause(pod('a', ready=False, waiting='CrashLoopBackOff', restarts=4, terminated={'exitCode': 0, 'reason': 'Completed'}))
        self.assertEqual(finished['cause'], 'crashing')
        self.assertIn('finishes instead of keeping a web server running', finished['summary'])
        self.assertIn('port 3000', finished['summary'])
        self.assertIn('256 MiB', self.cause(pod('a', ready=False, terminated={'reason': 'OOMKilled', 'exitCode': 137}))['summary'])
        self.assertIn('no room', self.cause(pod('a', scheduled=False))['summary'])
        not_ready = self.cause(pod('a', ready=False))
        self.assertEqual(not_ready['cause'], 'not_ready')
        self.assertIn('GET /ready on port 3000', not_ready['summary'])
        self.assertEqual(self.cause()['cause'], 'timeout')

    def test_most_fundamental_cause_is_reported_first(self):
        result = self.cause(pod('a', ready=False), pod('b', ready=False, started=False, waiting='ErrImagePull'))
        self.assertEqual(result['cause'], 'image_pull')


def kind(document, name):
    return next(x for x in document['items'] if x['kind'] == name)


class Kubectl:
    """Scripted kubectl: records applied manifests and answers rollout/pod queries in sequence."""
    def __init__(self, apply_ok=True, rollouts=(True,), pods=None, logs=()):
        self.apply_ok, self.rollouts, self.logs = apply_ok, list(rollouts), list(logs)
        self.pods = list(pods or [[pod('app-1'), pod('app-2')]] * 3)
        self.applied, self.commands = [], []

    def run(self, args, *, on_line, timeout, cwd=None, env=None, should_stop=lambda: False, tick=lambda: None):
        self.commands.append(' '.join(args))
        if 'apply' in args:
            self.applied.append(json.loads(Path(args[args.index('-f') + 1]).read_text()))
            on_line('deployment.apps/app serverside-applied' if self.apply_ok else 'Error from server (Forbidden): quota exceeded')
            return 0 if self.apply_ok else 1
        if 'rollout' in args:
            ok = self.rollouts.pop(0) if self.rollouts else True
            on_line('deployment "app" successfully rolled out' if ok else 'error: timed out waiting for the condition')
            return 0 if ok else 1
        if 'get' in args and 'pods' in args:
            on_line(json.dumps({'items': self.pods.pop(0) if self.pods else []})); return 0
        if 'logs' in args:
            for line in self.logs: on_line(line)
            return 0
        if 'scale' in args:
            on_line('deployment.apps/app scaled'); return 0
        if 'delete' in args and 'secret' in args:
            on_line('secret "app-secrets-old" deleted'); return 0
        raise AssertionError(f'unexpected kubectl {args}')


class DeployWorkerTests(unittest.TestCase):
    def run_deploy(self, kubectl, item):
        api = FakeApi()
        outcome = DeployWorker({'stability_seconds': 0}, client=api, runner=kubectl, sleep=lambda s: None).process(item)
        return outcome, api

    def test_successful_deploy_goes_live(self):
        kubectl = Kubectl()
        outcome, api = self.run_deploy(kubectl, deployment())
        self.assertEqual((outcome, api.states), ('live', ['verifying', 'live']))
        self.assertEqual(api.events[[e.get('state') for e in api.events].index('verifying')]['manifest_sha256'], manifest(deployment())[1])
        self.assertEqual(kind(kubectl.applied[0], 'Deployment')['spec']['template']['spec']['containers'][0]['image'], IMAGE)
        self.assertTrue(any('--server-side' in c and '--field-manager=release-lab' in c for c in kubectl.commands))

    def test_rejected_apply_fails_with_kubernetes_message(self):
        outcome, api = self.run_deploy(Kubectl(apply_ok=False), deployment())
        self.assertEqual((outcome, api.final['failure_stage']), ('failed', 'applying'))
        self.assertIn('quota exceeded', ' '.join(api.lines))

    def test_missing_kubectl_and_unreachable_cluster_are_named(self):
        class Missing(Kubectl):
            def run(inner, args, **kw):
                return 127 if 'apply' in args else super().run(args, **kw)
        class Offline(Kubectl):
            def run(inner, args, *, on_line, **kw):
                if 'apply' in args:
                    on_line('error: Unable to connect to the server: dial tcp 127.0.0.1:6443: connectex: refused'); return 1
                return super().run(args, on_line=on_line, **kw)
        self.assertIn('kubectl is not installed', self.run_deploy(Missing(), deployment())[1].final['failure_reason'])
        self.assertIn('cannot reach the Kubernetes cluster', self.run_deploy(Offline(), deployment())[1].final['failure_reason'])

    def test_first_deploy_that_crashes_is_diagnosed_and_stopped(self):
        crashing = [pod('app-1', ready=False, waiting='CrashLoopBackOff', restarts=3, terminated={'exitCode': 1, 'reason': 'Error'})]
        kubectl = Kubectl(rollouts=[False], pods=[crashing], logs=['Traceback (most recent call last):', 'KeyError: DATABASE_URL'])
        outcome, api = self.run_deploy(kubectl, deployment())
        self.assertEqual(outcome, 'failed')
        self.assertEqual(api.final['diagnosis']['cause'], 'crashing')
        self.assertEqual(api.final['diagnosis']['logs'][-1], 'KeyError: DATABASE_URL')
        self.assertIn('scaled to zero', api.final['failure_reason'])
        self.assertIn('app> KeyError: DATABASE_URL', api.lines)
        self.assertTrue(any('--previous' in c for c in kubectl.commands))

    def test_running_app_that_fails_its_checks_shows_its_current_logs(self):
        stuck = [pod('app-1', ready=False, started=False)]
        stuck[0]['status']['containerStatuses'][0]['state'] = {'running': {'startedAt': '2026-12-05T00:00:00Z'}}
        kubectl = Kubectl(rollouts=[False], pods=[stuck], logs=['ValueError: Missing staticfiles manifest entry', 'GET / 500'])
        outcome, api = self.run_deploy(kubectl, deployment())
        self.assertEqual((outcome, api.final['diagnosis']['cause']), ('failed', 'starting'))
        self.assertEqual(api.final['diagnosis']['logs'][-1], 'GET / 500')
        self.assertIn('app> ValueError: Missing staticfiles manifest entry', api.lines)
        logs = next(c for c in kubectl.commands if ' logs ' in c)
        self.assertNotIn('--previous', logs, 'a running container is read as it is now')

    def test_failed_update_restores_the_previous_version(self):
        kubectl = Kubectl(rollouts=[False, True], pods=[[pod('app-1', ready=False)]])
        outcome, api = self.run_deploy(kubectl, deployment(previous=True))
        self.assertEqual((outcome, api.final['state']), ('rolled_back', 'rolled_back'))
        restored = kind(kubectl.applied[1], 'Deployment')
        self.assertEqual(restored['spec']['template']['spec']['containers'][0]['image'], OLD_IMAGE)
        self.assertEqual((restored['spec']['replicas'], restored['spec']['template']['metadata']['labels']['release-lab/deployment']), (1, '3'),
                         'the previous version is re-rendered exactly, including its own settings')
        self.assertIn('previous version (deployment #3) was restored', api.final['failure_reason'])
        self.assertEqual(api.final['diagnosis']['cause'], 'not_ready')

    def test_secret_values_never_leave_the_worker_in_logs_or_diagnosis(self):
        crashing = [pod('app-1', ready=False, waiting='CrashLoopBackOff', restarts=3, terminated={'exitCode': 1, 'reason': 'Error'})]
        kubectl = Kubectl(rollouts=[False], pods=[crashing],
                          logs=['connecting to postgres://shop:hunter2-very-secret@db/shop', 'bad key sk_live_0123456789'])
        outcome, api = self.run_deploy(kubectl, with_secrets(deployment()))
        self.assertEqual(outcome, 'failed')
        sent = json.dumps(api.events)
        for value in SECRETS.values():
            self.assertNotIn(value, sent)
        self.assertIn('app> connecting to [secret]', api.lines)
        self.assertEqual(api.final['diagnosis']['logs'][-1], 'bad key [secret]')
        self.assertIn('secrets DATABASE_URL, STRIPE_KEY', ' '.join(api.lines))

    def test_live_version_removes_secret_objects_of_older_versions(self):
        kubectl = Kubectl()
        outcome, _ = self.run_deploy(kubectl, with_secrets(deployment()))
        self.assertEqual(outcome, 'live')
        delete = next(c for c in kubectl.commands if ' delete secret ' in c)
        tag = kind(kubectl.applied[0], 'Secret')['metadata']['labels']['release-lab/secrets']
        self.assertIn(f'release-lab/secrets,release-lab/secrets notin ({tag})', delete)
        plain = Kubectl()
        self.run_deploy(plain, deployment())
        self.assertFalse(any(' delete ' in c for c in plain.commands), 'nothing to prune when no version used secrets')

    def test_rollback_restores_the_previous_secret_values(self):
        item = with_secrets(deployment(previous=True), {'DATABASE_URL': 'new-database-url'})
        item['previous'] = {**item['previous'], 'settings': {**item['previous']['settings'], 'secrets': {'DATABASE_URL': 'id-old'}},
                            'secret_values': {'DATABASE_URL': 'old-database-url'}}
        kubectl = Kubectl(rollouts=[False, True], pods=[[pod('app-1', ready=False)]])
        outcome, api = self.run_deploy(kubectl, item)
        self.assertEqual(outcome, 'rolled_back')
        restored = kind(kubectl.applied[1], 'Secret')
        self.assertEqual(base64.b64decode(restored['data']['DATABASE_URL']).decode(), 'old-database-url')
        delete = next(c for c in kubectl.commands if ' delete secret ' in c)
        self.assertIn(restored['metadata']['labels']['release-lab/secrets'], delete, 'the restored version keeps its secrets')

    def test_stale_progress_deadline_from_a_failed_rollout_does_not_fail_the_restore(self):
        class Stale(Kubectl):
            """After a failed rollout, the restore's first status check still reports the old deadline condition."""
            stale = 1
            def run(inner, args, *, on_line, **kw):
                if 'rollout' in args and len(inner.applied) == 2 and inner.stale:
                    inner.stale -= 1
                    on_line('error: deployment "app" exceeded its progress deadline'); return 1
                return super().run(args, on_line=on_line, **kw)
        kubectl = Stale(rollouts=[False, True], pods=[[pod('app-1', ready=False)]])
        outcome, api = self.run_deploy(kubectl, deployment(previous=True))
        self.assertEqual((outcome, kubectl.stale), ('rolled_back', 0), 'the stale answer was seen, then waited out')
        self.assertIn('waiting for it to pick up this one', ' '.join(api.lines))
        self.assertIn('was restored and is serving', api.final['failure_reason'])

    def test_unrestorable_previous_version_is_left_running(self):
        item = deployment()
        item['previous_id'] = 'dep-0'   # a live version exists, but the API could not hand over its secrets
        kubectl = Kubectl(rollouts=[False], pods=[[pod('app-1', ready=False)]])
        outcome, api = self.run_deploy(kubectl, item)
        self.assertEqual(outcome, 'failed')
        self.assertFalse(any(' scale ' in c for c in kubectl.commands), 'old pods still serving must not be scaled away')
        self.assertIn('could not be restored automatically', api.final['failure_reason'])

    def test_failed_restore_is_reported_as_needing_attention(self):
        outcome, api = self.run_deploy(Kubectl(rollouts=[False, False], pods=[[pod('app-1', ready=False)]]), deployment(previous=True))
        self.assertEqual(outcome, 'failed')
        self.assertIn('also failed', api.final['failure_reason'])

    def test_restarting_after_rollout_is_not_accepted(self):
        before, after = [pod('app-1', restarts=0)], [pod('app-1', restarts=1)]
        kubectl = Kubectl(rollouts=[True, True], pods=[before, after, after])
        outcome, api = self.run_deploy(kubectl, deployment(previous=True))
        self.assertEqual(outcome, 'rolled_back')
        self.assertIn('did not stay healthy', api.final['failure_reason'])

    def test_lost_lease_stops_quietly(self):
        api = FakeApi(lose_lease=True)
        self.assertEqual(DeployWorker({}, client=api, runner=Kubectl(), sleep=lambda s: None).process(deployment()), 'lease_lost')


INGRESS = {'class_name': 'traefik', 'base_domain': 'apps.localtest.me', 'controller_namespace': 'kube-system',
           'controller_labels': {'app.kubernetes.io/name': 'traefik'}, 'public_port': 8081, 'probe_origin': 'http://127.0.0.1:8081'}
CHECKED = {**SETTINGS, 'check_path': '/', 'max_error_percent': 5, 'max_p95_ms': 1000}


class IngressAndCheckTests(unittest.TestCase):
    def test_ingress_routes_the_public_host_and_only_the_controller_may_connect(self):
        items = {x['kind']: x for x in render(deployment(), INGRESS)}
        rule = items['Ingress']['spec']['rules'][0]
        self.assertEqual((items['Ingress']['spec']['ingressClassName'], rule['host']), ('traefik', 'shop-api.apps.localtest.me'))
        self.assertEqual(rule['http']['paths'][0]['backend']['service'], {'name': 'app', 'port': {'name': 'http'}})
        controller = items['NetworkPolicy']['spec']['ingress'][0]['from'][-1]
        self.assertEqual(controller, {'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'kube-system'}},
                                      'podSelector': {'matchLabels': {'app.kubernetes.io/name': 'traefik'}}})
        self.assertNotIn('Ingress', {x['kind'] for x in render(deployment())}, 'no public address without ingress settings')

    def test_evaluation_counts_server_errors_and_latency(self):
        ok = evaluate([(200, 0.05)] * 39 + [(404, 0.01)], CHECKED)
        self.assertTrue(ok['passed'], ok['summary'])
        self.assertEqual((ok['errors'], ok['statuses']), (0, {'200': 39, '404': 1}), '4xx is the app answering, not an error')
        errors = evaluate([(200, 0.05)] * 36 + [(500, 0.05)] * 3 + [(None, 5.0)], CHECKED)
        self.assertFalse(errors['passed'])
        self.assertEqual(errors['error_percent'], 10.0)
        self.assertIn('10.0% of 40 requests to / failed (limit 5%)', errors['summary'])
        slow = evaluate([(200, 0.1)] * 30 + [(200, 1.8)] * 10, CHECKED)
        self.assertFalse(slow['passed'])
        self.assertEqual(slow['p95_ms'], 1800)
        self.assertIn('limit 1000 ms', slow['summary'])
        self.assertFalse(evaluate([(None, 5.0)] * 5, CHECKED)['passed'], 'no responses at all must fail')

    def test_version_that_refuses_nearly_every_request_fails(self):
        refused = evaluate([(400, 0.01)] * 38 + [(200, 0.01)] * 2, CHECKED)
        self.assertFalse(refused['passed'])
        self.assertEqual((refused['errors'], refused['client_errors']), (0, 38))
        self.assertIn('were refused (mostly HTTP 400)', refused['summary'])
        mixed = evaluate([(404, 0.01)] * 20 + [(200, 0.01)] * 20, CHECKED)
        self.assertTrue(mixed['passed'], 'many 4xx answers alongside successes are still the app answering')


class FakeHttp:
    """Answers through the 'ingress': first `warmup` calls return 404 (route not ready), then status_for(path)."""
    def __init__(self, status_for=lambda path: 200, warmup=0):
        self.status_for, self.warmup, self.calls = status_for, warmup, []
    def get(self, url, headers):
        self.calls.append((url, headers['Host']))
        if self.warmup:
            self.warmup -= 1
            return type('R', (), {'status_code': 404})()
        return type('R', (), {'status_code': self.status_for(url.split('8081', 1)[1])})()


class ReleaseCheckWorkerTests(unittest.TestCase):
    def run_deploy(self, http, kubectl=None, previous=False):
        api = FakeApi()
        worker = DeployWorker({'stability_seconds': 0, 'ingress': INGRESS, 'check_requests': 20, 'route_wait_seconds': 30},
                              client=api, runner=kubectl or Kubectl(), sleep=lambda s: None, http=http)
        item = deployment(previous=previous, **{k: CHECKED[k] for k in ('check_path', 'max_error_percent', 'max_p95_ms')})
        if previous:
            item['previous']['settings'].update(check_path='/', max_error_percent=5, max_p95_ms=1000)
        return worker.process(item), api

    def test_passing_check_goes_live_with_public_url(self):
        http = FakeHttp(warmup=2)
        outcome, api = self.run_deploy(http)
        self.assertEqual(outcome, 'live')
        self.assertEqual(api.final['url'], 'http://shop-api.apps.localtest.me:8081')
        self.assertEqual((api.final['checks']['requests'], api.final['checks']['passed']), (20, True))
        self.assertTrue(all(host == 'shop-api.apps.localtest.me' and url.startswith('http://127.0.0.1:8081') for url, host in http.calls))
        self.assertEqual(http.calls[2][0], 'http://127.0.0.1:8081/ready', 'waits on the readiness path before measuring')

    def test_error_responses_roll_back_to_the_previous_version(self):
        kubectl = Kubectl(rollouts=[True, True])
        # The new version answers 500; once the previous version is re-applied the address is healthy again.
        outcome, api = self.run_deploy(FakeHttp(lambda path: 200 if path == '/ready' or len(kubectl.applied) > 1 else 500), kubectl, previous=True)
        self.assertEqual(outcome, 'rolled_back')
        self.assertEqual((api.final['diagnosis']['cause'], api.final['checks']['error_percent']), ('release_check', 100.0))
        self.assertIn('failed its release check', api.final['failure_reason'])
        restored = kind(kubectl.applied[1], 'Ingress')
        self.assertEqual(restored['spec']['rules'][0]['host'], 'shop-api.apps.localtest.me', 'restore keeps the public address')

    def test_rollback_is_only_reported_once_the_public_address_is_clean(self):
        class Draining(FakeHttp):
            """The bad version keeps answering 500 until a few requests after the restore, like terminating pods."""
            def __init__(inner):
                super().__init__(); inner.after_restore = None
            def get(inner, url, headers):
                path = url.split('8081', 1)[1]
                if path == '/ready':
                    return type('R', (), {'status_code': 200})()
                inner.calls.append((url, headers['Host']))
                if inner.after_restore is not None:
                    inner.after_restore += 1
                    return type('R', (), {'status_code': 500 if inner.after_restore <= 4 else 200})()
                return type('R', (), {'status_code': 500})()
        http = Draining()
        class Kube(Kubectl):
            def run(inner, args, **kw):
                if 'apply' in args and len(inner.applied) == 1:
                    http.after_restore = 0
                return super().run(args, **kw)
        outcome, api = self.run_deploy(http, Kube(rollouts=[True, True]), previous=True)
        self.assertEqual(outcome, 'rolled_back')
        self.assertEqual(http.after_restore, 14, 'waited through 4 errors, then 10 clean responses')
        self.assertIn('The restored version is answering on the public address.', api.lines)

    def test_restore_that_keeps_failing_is_not_reported_as_serving(self):
        outcome, api = self.run_deploy(FakeHttp(lambda path: 200 if path == '/ready' else 500), Kubectl(rollouts=[True, True]), previous=True)
        self.assertEqual(outcome, 'failed')
        self.assertIn('also failed', api.final['failure_reason'])

    def test_route_that_never_answers_fails_clearly(self):
        outcome, api = self.run_deploy(FakeHttp(lambda path: 503))
        self.assertEqual((outcome, api.final['diagnosis']['cause']), ('failed', 'route'))
        self.assertIn('did not start answering /ready', api.final['failure_reason'])
        self.assertEqual(api.final['diagnosis']['summary'], 'The ingress route never returned a healthy response.')

    def test_app_rejecting_the_public_host_name_is_explained(self):
        outcome, api = self.run_deploy(FakeHttp(lambda path: 400))
        self.assertEqual((outcome, api.final['diagnosis']['cause']), ('failed', 'route'))
        self.assertIn('rejects requests for', api.final['diagnosis']['summary'])
        self.assertIn('ALLOWED_HOSTS', api.final['diagnosis']['summary'])

    def test_probe_origin_must_be_local(self):
        with self.assertRaises(ValueError):
            DeployWorker({'ingress': {**INGRESS, 'probe_origin': 'http://203.0.113.5'}}, client=FakeApi(), runner=Kubectl())


if __name__ == '__main__':
    unittest.main()
