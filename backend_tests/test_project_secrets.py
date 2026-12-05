"""Project secrets on PostgreSQL: write-only API, encryption at rest, pinned versions per deployment, roles and grants."""
import hashlib
import json
import unittest
from dataclasses import replace

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import test_state
from backend.api import create_app
from backend.secrets_store import new_key
from test_project_deployments import MANIFEST, ProjectDeploymentTests

VALUE = 'postgres://shop:hunter2-very-secret@db.internal/shop'
KEY = new_key()


class ProjectSecretTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ProjectDeploymentTests.setUpClass.__func__(cls)
        cls.settings = replace(cls.settings, secrets={'active': 'k1', 'keys': {'k1': KEY}})

    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)
    setUp = test_state.PostgreSQLStateTests.setUp
    tearDown = test_state.PostgreSQLStateTests.tearDown
    role, project, build, deploy, claim, event, go_live, states = (
        ProjectDeploymentTests.role, ProjectDeploymentTests.project, ProjectDeploymentTests.build, ProjectDeploymentTests.deploy,
        ProjectDeploymentTests.claim, ProjectDeploymentTests.event, ProjectDeploymentTests.go_live, ProjectDeploymentTests.states)

    def put(self, name, value=VALUE, role='developer'):
        return self.client.put(f'/projects/shop-api/secrets/{name}', json={'value': value}, headers=self.role(role))

    def test_values_are_write_only_and_encrypted_at_rest(self):
        self.project()
        created = self.put('DATABASE_URL')
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual((created.json()['name'], created.json()['replaced']), ('DATABASE_URL', False))
        self.assertTrue(self.put('DATABASE_URL', VALUE + '-2').json()['replaced'])
        listed = self.client.get('/projects/shop-api/secrets', headers=self.role('read'))
        self.assertEqual([x['name'] for x in listed.json()], ['DATABASE_URL'])
        audit = self.client.get('/projects/shop-api/audit').json()
        self.assertEqual([a['action'] for a in audit][:2], ['secret_changed', 'secret_added'])
        everything = listed.text + json.dumps(audit) + self.client.get('/projects/shop-api').text
        self.assertNotIn('hunter2', everything)
        with self.clean_engine.connect() as conn:
            stored = conn.execute(text('SELECT ciphertext, key_id FROM project_secrets')).all()
        self.assertEqual(len(stored), 2, 'a change adds a row; the old one stays for deployments that use it')
        self.assertTrue(all(b'hunter2' not in bytes(c) and k == 'k1' for c, k in stored))

    def test_validation_never_echoes_the_value(self):
        self.project()
        too_long = self.put('API_TOKEN', 'x' * 16385)
        self.assertEqual(too_long.status_code, 422)
        self.assertNotIn('xxxx', too_long.text)
        self.assertEqual(self.put('lower').status_code, 422)
        self.assertEqual(self.put('PORT').status_code, 422)
        self.assertEqual(self.put('KUBERNETES_HOST').status_code, 422)
        self.assertEqual(self.put('EMPTY', '').status_code, 422)

    def test_roles(self):
        self.project()
        self.assertEqual(self.put('DATABASE_URL', role='read').status_code, 403)
        self.put('DATABASE_URL')
        self.assertEqual(self.client.post('/projects/shop-api/secrets/DATABASE_URL/remove', headers=self.role('read')).status_code, 403)
        self.assertEqual(self.client.post('/projects/shop-api/secrets/MISSING/remove').status_code, 404)
        self.assertEqual(self.client.post('/projects/shop-api/secrets/DATABASE_URL/remove').json(), {'name': 'DATABASE_URL', 'removed': True})
        self.assertEqual(self.client.get('/projects/shop-api/secrets').json(), [])
        self.assertEqual(self.client.get('/projects/nope/secrets').status_code, 404)

    def test_secret_and_plain_variable_names_cannot_clash(self):
        self.project()
        self.client.patch('/projects/shop-api', json={'expected_version': 1, 'env': {'LOG_LEVEL': 'info'}})
        self.assertIn('plain environment variable', self.put('LOG_LEVEL').json()['detail'])
        self.put('DATABASE_URL')
        clash = self.client.patch('/projects/shop-api', json={'expected_version': 2, 'env': {'DATABASE_URL': 'x'}})
        self.assertEqual(clash.status_code, 409)
        self.assertIn('project secret', clash.json()['detail'])
        hint = self.client.patch('/projects/shop-api', json={'expected_version': 2, 'env': {'API_TOKEN': 'x'}})
        self.assertIn('store it as a project secret', hint.text)

    def test_archived_project_secrets_cannot_change(self):
        self.project()
        self.client.post('/projects/shop-api/archive', json={'expected_version': 1})
        self.assertEqual(self.put('DATABASE_URL').status_code, 409)

    def test_deployment_pins_versions_and_only_the_deployer_sees_values(self):
        self.project(); self.build(1)
        self.put('DATABASE_URL', 'first-value')
        queued = self.deploy(1).json()
        self.assertEqual(list(queued['settings']['secrets']), ['DATABASE_URL'])
        self.assertNotIn('first-value', json.dumps(queued))
        job = self.claim()
        self.assertEqual(job['secret_values'], {'DATABASE_URL': 'first-value'})
        self.event(job, state='verifying', manifest_sha256=MANIFEST); self.event(job, state='live')
        self.assertNotIn('first-value', self.client.get('/projects/shop-api/deployments/1').text)
        self.assertIn('already live', self.deploy(1).json()['detail'])
        self.put('DATABASE_URL', 'second-value')
        self.assertEqual(self.deploy(1).status_code, 201, 'a changed secret allows redeploying the same build')
        second = self.claim()
        self.assertEqual(second['secret_values'], {'DATABASE_URL': 'second-value'})
        self.assertEqual(second['previous']['secret_values'], {'DATABASE_URL': 'first-value'},
                         'rollback restores the values the previous version ran with')

    def test_unreadable_secret_fails_the_deployment_before_anything_is_applied(self):
        self.project(); self.build(1)
        self.put('DATABASE_URL')
        self.deploy(1)
        rotated = replace(self.settings, secrets={'active': 'k2', 'keys': {'k2': new_key()}})   # k1 was dropped
        with TestClient(create_app(rotated), base_url='http://127.0.0.1') as other:
            self.assertIsNone(other.post('/deployer/claim', headers=self.role('deployer')).json())
        detail = self.client.get('/projects/shop-api/deployments/1').json()
        self.assertEqual((detail['state'], detail['failure_stage']), ('failed', 'applying'))
        self.assertIn("key 'k1', which is no longer configured", detail['failure_reason'])

    def test_platform_without_a_key_explains_itself(self):
        self.project()
        with TestClient(create_app(replace(self.settings, secrets=None)), base_url='http://127.0.0.1') as other:
            other.headers['X-API-Key'] = self.tokens['admin']
            response = other.put('/projects/shop-api/secrets/DATABASE_URL', json={'value': 'x'})
            self.assertEqual(response.status_code, 503)
            self.assertIn('not enabled', response.json()['detail'])
            self.assertEqual(other.get('/projects/shop-api/secrets').json(), [])

    def test_runtime_role_cannot_rewrite_or_delete_values(self):
        self.project(); self.put('DATABASE_URL')
        with self.service.db.engine.connect() as conn:
            for statement in ('DELETE FROM project_secrets', "UPDATE project_secrets SET ciphertext = '\\x00'",
                              "UPDATE project_secrets SET name = 'OTHER'"):
                with self.subTest(statement=statement), self.assertRaises(DBAPIError):
                    conn.execute(text(statement))
                conn.rollback()


if __name__ == '__main__':
    unittest.main()
