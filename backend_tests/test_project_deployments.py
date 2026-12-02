"""Deployment requests, deployer leases, one-live-version rule and rollback bookkeeping on PostgreSQL."""
import hashlib
import unittest
from dataclasses import replace

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import test_state

SHA = 'a' * 40
MANIFEST = 'd' * 64


def image(n):
    return f'localhost:5001/shop-api@sha256:{str(n) * 64}'[:len('localhost:5001/shop-api@sha256:') + 64]


class ProjectDeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_state.PostgreSQLStateTests.setUpClass.__func__(cls)
        extra = {'builder': 'test-builder-key-01234567890123456789', 'deployer': 'test-deployer-key-0123456789012345678'}
        cls.tokens.update(extra)
        cls.settings = replace(cls.settings, api_keys={**cls.settings.api_keys,
                               **{hashlib.sha256(v.encode()).hexdigest(): k for k, v in extra.items()}})

    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)
    setUp = test_state.PostgreSQLStateTests.setUp
    tearDown = test_state.PostgreSQLStateTests.tearDown

    def role(self, name):
        return {'X-API-Key': self.tokens[name]}

    def project(self):
        self.assertEqual(self.client.post('/projects', json={'slug': 'shop-api', 'display_name': 'Shop', 'port': 3000,
            'repository_url': 'https://github.com/acme/shop.git', 'branch': 'main'}).status_code, 201)

    def build(self, n, pushed=True, succeed=True):
        """Drive one build through the builder API so deployments start from a real build record."""
        self.assertEqual(self.client.post('/projects/shop-api/builds').status_code, 201)
        job = self.client.post('/builder/claim', headers=self.role('builder')).json()
        post = lambda **b: self.client.post(f"/builder/builds/{job['id']}/events", json={'lease_id': job['lease_id'], **b}, headers=self.role('builder'))
        post(state='building', source_commit=SHA)
        if not succeed:
            post(state='failed', failure_stage='building', failure_reason='broken'); return
        ref = image(n) if pushed else f'release-lab/shop-api:aaaa-b{n}'
        self.assertEqual(post(state='succeeded', image=ref, image_digest='sha256:' + str(n) * 64).status_code, 200)

    def deploy(self, build, role='developer'):
        return self.client.post('/projects/shop-api/deployments', json={'build': build}, headers=self.role(role))

    def claim(self):
        response = self.client.post('/deployer/claim', headers=self.role('deployer'))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def event(self, job, **body):
        return self.client.post(f"/deployer/deployments/{job['id']}/events", json={'lease_id': job['lease_id'], **body}, headers=self.role('deployer'))

    def go_live(self, build):
        self.assertEqual(self.deploy(build).status_code, 201)
        job = self.claim()
        self.assertEqual(self.event(job, state='verifying', manifest_sha256=MANIFEST).status_code, 200)
        self.assertEqual(self.event(job, state='live').json()['state'], 'live')
        return job

    def states(self):
        return {d['number']: d['state'] for d in self.client.get('/projects/shop-api/deployments').json()}

    def test_request_rules(self):
        self.project()
        self.build(1)
        self.build(2, succeed=False)
        self.build(3, pushed=False)
        self.assertEqual(self.deploy(1, role='read').status_code, 403)
        self.assertEqual(self.deploy(99).status_code, 404)
        self.assertIn('did not succeed', self.deploy(2).json()['detail'])
        self.assertIn('not pushed to a registry', self.deploy(3).json()['detail'])
        first = self.deploy(1)
        self.assertEqual((first.status_code, first.json()['state'], first.json()['settings']['port']), (201, 'queued', 3000))
        self.assertNotIn('lease_id', first.json())
        self.assertIn('still in progress', self.deploy(1).json()['detail'])
        self.assertIn('deploy_requested', [a['action'] for a in self.client.get('/projects/shop-api/audit').json()])

    def test_deploy_flow_and_single_live_version(self):
        self.project(); self.build(1); self.build(2)
        self.assertEqual(self.client.post('/deployer/claim', headers=self.role('builder')).status_code, 403)
        self.deploy(1)
        job = self.claim()
        self.assertEqual((job['state'], job['previous'], job['settings']['replicas']), ('applying', None, 2))
        self.assertEqual(self.event(job, state='verifying').status_code, 409, 'manifest must be recorded first')
        self.assertEqual(self.event(job, state='live').status_code, 409, 'cannot skip verification')
        self.event(job, state='verifying', manifest_sha256=MANIFEST)
        self.event(job, state='live', logs=[{'stage': 'finished', 'stream': 'system', 'line': 'live'}])
        detail = self.client.get('/projects/shop-api/deployments/1').json()
        self.assertEqual((detail['state'], detail['manifest_sha256'], detail['build_number']), ('live', MANIFEST, 1))
        self.assertIsNotNone(detail['live_at'])
        self.assertIn('already live', self.deploy(1).json()['detail'])
        self.deploy(2)
        second = self.claim()
        self.assertEqual((second['previous']['number'], second['previous']['image']), (1, image(1)))
        self.assertEqual(second['previous']['settings']['port'], 3000, 'rollback can re-render the previous version exactly')
        self.event(second, state='verifying', manifest_sha256=MANIFEST); self.event(second, state='live')
        self.assertEqual(self.states(), {1: 'superseded', 2: 'live'})
        self.assertEqual(self.event(second, logs=[]).status_code, 409, 'finished deployments reject reports')

    def test_public_address_and_check_results_are_recorded(self):
        self.project(); self.build(1); self.deploy(1)
        job = self.claim()
        self.assertEqual((job['settings']['check_path'], job['settings']['max_error_percent']), ('/', 5), 'limits are frozen with the settings')
        self.event(job, state='verifying', manifest_sha256=MANIFEST)
        checks = {'requests': 40, 'error_percent': 0.0, 'p95_ms': 42, 'passed': True}
        self.assertEqual(self.event(job, state='live', url='http://evil.example.com/path').status_code, 422, 'URL must be a bare origin')
        self.assertEqual(self.event(job, state='live', url='http://shop-api.apps.localtest.me:8081', checks=checks).status_code, 200)
        detail = self.client.get('/projects/shop-api/deployments/1').json()
        self.assertEqual((detail['url'], detail['checks']['p95_ms']), ('http://shop-api.apps.localtest.me:8081', 42))

    def test_settings_change_allows_redeploying_the_same_build(self):
        self.project(); self.build(1); self.go_live(1)
        self.client.patch('/projects/shop-api', json={'expected_version': 1, 'replicas': 3})
        redeploy = self.deploy(1)
        self.assertEqual(redeploy.status_code, 201, redeploy.text)
        self.assertEqual(redeploy.json()['settings']['replicas'], 3)

    def test_failure_and_rollback_bookkeeping(self):
        self.project(); self.build(1); self.build(2)
        self.deploy(1)
        first = self.claim()
        self.event(first, state='verifying', manifest_sha256=MANIFEST)
        self.assertEqual(self.event(first, state='rolled_back', failure_stage='verifying', failure_reason='x').status_code, 409,
                         'nothing to roll back to on a first deployment')
        self.assertEqual(self.event(first, state='failed').status_code, 422)
        failed = self.event(first, state='failed', failure_stage='verifying', failure_reason='crashing',
                            diagnosis={'cause': 'crashing', 'summary': 'The app keeps exiting.', 'problems': []})
        self.assertEqual(failed.json()['state'], 'failed')
        self.go_live(1)
        self.deploy(2)
        second = self.claim()
        self.event(second, state='verifying', manifest_sha256=MANIFEST)
        self.event(second, state='rolled_back', failure_stage='verifying', failure_reason='not ready; previous restored',
                   diagnosis={'cause': 'not_ready', 'summary': 'GET /readyz failing', 'problems': []})
        self.assertEqual(self.states(), {1: 'failed', 2: 'live', 3: 'rolled_back'})
        detail = self.client.get('/projects/shop-api/deployments/3').json()
        self.assertEqual((detail['diagnosis']['cause'], detail['failure_stage']), ('not_ready', 'verifying'))

    def test_abandoned_deployment_fails(self):
        self.project(); self.build(1); self.deploy(1)
        job = self.claim()
        with self.clean_engine.begin() as conn:
            conn.execute(text("UPDATE project_deployments SET lease_until = now() - interval '1 second' WHERE id = :id"), {'id': job['id']})
        self.assertIsNone(self.client.post('/deployer/claim', headers=self.role('deployer')).json())
        detail = self.client.get('/projects/shop-api/deployments/1').json()
        self.assertEqual(detail['state'], 'failed')
        self.assertIn('stopped responding', detail['failure_reason'])

    def test_logs_are_incremental(self):
        self.project(); self.build(1); self.deploy(1)
        job = self.claim()
        self.event(job, logs=[{'stage': 'applying', 'stream': 'output', 'line': f'l{i}'} for i in range(3)])
        logs = self.client.get('/projects/shop-api/deployments/1/logs', params={'after': 2}).json()
        self.assertEqual([x['line'] for x in logs['lines']], ['l0', 'l1', 'l2'])
        self.assertEqual(logs['total'], 5)

    def test_runtime_role_cannot_rewrite_history(self):
        self.project(); self.build(1); self.deploy(1)
        with self.service.db.engine.connect() as conn:
            for statement in ('DELETE FROM project_deployments', 'DELETE FROM project_deployment_logs',
                              "UPDATE project_deployments SET image='evil@sha256:" + 'e' * 64 + "'"):
                with self.subTest(statement=statement), self.assertRaises(DBAPIError):
                    conn.execute(text(statement))
                conn.rollback()


if __name__ == '__main__':
    unittest.main()
