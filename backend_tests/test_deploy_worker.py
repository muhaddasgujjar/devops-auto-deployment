"""Manifest rendering, rollout diagnosis and the deploy worker against a scripted kubectl."""
import json
import unittest
from pathlib import Path

from backend.deploy_manifests import diagnose, manifest, namespace_for, render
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


class DiagnoseTests(unittest.TestCase):
    def cause(self, *pods):
        return diagnose({'items': list(pods)}, SETTINGS, IMAGE)

    def test_common_failures_get_specific_advice(self):
        self.assertIn('could not download', self.cause(pod('a', ready=False, started=False, waiting='ImagePullBackOff'))['summary'])
        crash = self.cause(pod('a', ready=False, waiting='CrashLoopBackOff', restarts=4, terminated={'exitCode': 1, 'reason': 'Error'}))
        self.assertEqual(crash['cause'], 'crashing')
        self.assertIn('code 1', crash['problems'][0]['message'])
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


if __name__ == '__main__':
    unittest.main()
