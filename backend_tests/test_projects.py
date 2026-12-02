"""Project onboarding API against a fresh PostgreSQL database with the restricted runtime role."""
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.api import create_app
import test_state


def payload(slug='shop-api', **extra):
    return {'slug': slug, 'display_name': 'Shop API', **extra}


class ProjectTests(unittest.TestCase):
    # Reuse the isolated database lifecycle without re-running the state tests themselves.
    setUpClass = classmethod(test_state.PostgreSQLStateTests.setUpClass.__func__)
    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)
    setUp = test_state.PostgreSQLStateTests.setUp
    tearDown = test_state.PostgreSQLStateTests.tearDown

    def as_role(self, role):
        return {'X-API-Key': self.tokens[role]}

    def create(self, slug='shop-api', **extra):
        response = self.client.post('/projects', json=payload(slug, **extra))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_create_applies_safe_defaults_and_is_listed(self):
        project = self.create(repository_url='https://github.com/acme/shop-api.git', branch='main')
        self.assertEqual((project['version'], project['state'], project['port'], project['health_path'],
                          project['readiness_path'], project['replicas'], project['cpu_millicores'], project['memory_mib']),
                         (1, 'active', 8080, '/healthz', '/readyz', 2, 250, 256))
        self.assertTrue(project['created_by'].startswith('api:admin:'))
        self.assertEqual([p['slug'] for p in self.client.get('/projects', headers=self.as_role('read')).json()], ['shop-api'])
        self.assertEqual(self.client.get('/projects/shop-api').json()['repository_url'], 'https://github.com/acme/shop-api.git')

    def test_release_check_limits_have_defaults_and_can_change(self):
        project = self.create()
        self.assertEqual((project['check_path'], project['max_error_percent'], project['max_p95_ms']), ('/', 5, 1000))
        changed = self.client.patch('/projects/shop-api', json={'expected_version': 1, 'check_path': '/api/status', 'max_p95_ms': 400})
        self.assertEqual((changed.json()['check_path'], changed.json()['max_p95_ms'], changed.json()['version']), ('/api/status', 400, 2))
        self.assertEqual(self.client.patch('/projects/shop-api', json={'expected_version': 2, 'max_error_percent': None}).status_code, 422)

    def test_roles(self):
        self.assertEqual(self.client.post('/projects', json=payload(), headers=self.as_role('read')).status_code, 403)
        self.assertEqual(self.client.post('/projects', json=payload(), headers=self.as_role('developer')).status_code, 201)
        update = {'expected_version': 1, 'replicas': 3}
        self.assertEqual(self.client.patch('/projects/shop-api', json=update, headers=self.as_role('read')).status_code, 403)
        self.assertEqual(self.client.patch('/projects/shop-api', json=update, headers=self.as_role('developer')).status_code, 200)
        archive = {'expected_version': 2}
        self.assertEqual(self.client.post('/projects/shop-api/archive', json=archive, headers=self.as_role('developer')).status_code, 403)
        self.assertEqual(self.client.get('/projects/shop-api/audit', headers=self.as_role('developer')).status_code, 403)
        self.assertEqual(self.client.post('/projects/shop-api/archive', json=archive).status_code, 200)
        anonymous = self.client.get('/projects', headers={'X-API-Key': ''})
        self.assertEqual(anonymous.status_code, 401)

    def test_invalid_input_is_rejected_before_storage(self):
        cases = [
            payload('Shop'), payload('a'), payload('-shop'), payload('shop-'), payload('x' * 41), payload('a--b'),
            payload('release-demo'), payload('argocd'), payload('kube-system'),
            payload(port=80), payload(port=70000), payload(replicas=0), payload(replicas=6),
            payload(cpu_millicores=10), payload(memory_mib=9999), payload(health_path='healthz'),
            payload(health_path='/a?b'), payload(readiness_path='/../x y'),
            payload(env={'lower': 'x'}), payload(env={'DB_PASSWORD': 'x'}), payload(env={'GITHUB_TOKEN': 'x'}),
            payload(env={'APP_REVISION': 'x'}), payload(env={'KUBERNETES_SERVICE_HOST': 'x'}),
            payload(env={f'V{i}': 'x' for i in range(51)}), payload(env={'BIG': 'x' * 5000}),
            payload(repository_url='http://github.com/a/b', branch='main'),
            payload(repository_url='https://user:pat@github.com/a/b', branch='main'),
            payload(repository_url='https://github.com/a/b?x=1', branch='main'),
            payload(repository_url='https://github.com', branch='main'),
            payload(repository_url='https://github.com/a/b'),
            payload(repository_url='https://github.com/a/b', branch='../main'),
            payload(repository_url='https://github.com/a/b', branch='main.lock'),
            payload(display_name=' padded '), payload(display_name=''), payload(unknown_field=1),
            payload(check_path='no-slash'), payload(max_error_percent=51), payload(max_error_percent=-1),
            payload(max_p95_ms=10), payload(max_p95_ms=20000),
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.client.post('/projects', json=case).status_code, 422)
        self.assertEqual(self.client.get('/projects', params={'include_archived': True}).json(), [])
        with self.clean_engine.connect() as conn:
            self.assertEqual(conn.scalar(text('SELECT count(*) FROM project_audit')), 0)

    def test_validation_errors_name_the_field_without_echoing_values(self):
        response = self.client.post('/projects', json=payload(port=80, env={'DB_PASSWORD': 'hunter2-secret'}))
        self.assertEqual(response.status_code, 422)
        detail = response.json()['detail']
        self.assertIn('port', [item['field'] for item in detail])
        self.assertTrue(any('looks like a secret' in item['message'] for item in detail))
        self.assertNotIn('hunter2-secret', response.text)

    def test_duplicate_name_conflicts(self):
        self.create()
        response = self.client.post('/projects', json=payload(display_name='Other'))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.get('/projects/shop-api').json()['display_name'], 'Shop API')

    def test_update_is_versioned_and_audited(self):
        self.create(env={'LOG_LEVEL': 'info'})
        response = self.client.patch('/projects/shop-api', json={'expected_version': 1, 'port': 3000, 'env': {'LOG_LEVEL': 'debug'}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['version'], response.json()['port'], response.json()['env']), (2, 3000, {'LOG_LEVEL': 'debug'}))
        stale = self.client.patch('/projects/shop-api', json={'expected_version': 1, 'port': 4000})
        self.assertEqual(stale.status_code, 409)
        unchanged = self.client.patch('/projects/shop-api', json={'expected_version': 2, 'port': 3000})
        self.assertEqual(unchanged.json()['version'], 2)
        audit = self.client.get('/projects/shop-api/audit').json()
        self.assertEqual([a['action'] for a in audit], ['project_updated', 'project_created'])
        self.assertEqual(audit[0]['data']['changes']['port'], {'from': 8080, 'to': 3000})

    def test_update_rules(self):
        self.create(repository_url='https://github.com/acme/shop.git', branch='main')
        for body in ({'expected_version': 1}, {'expected_version': 1, 'port': None},
                     {'expected_version': 1, 'branch': 'dev'}, {'expected_version': 1, 'repository_url': None, 'branch': 'x'},
                     {'expected_version': 1, 'slug': 'renamed'}, {'expected_version': 0, 'port': 3000}):
            with self.subTest(body=body):
                self.assertEqual(self.client.patch('/projects/shop-api', json=body).status_code, 422)
        cleared = self.client.patch('/projects/shop-api', json={'expected_version': 1, 'repository_url': None, 'branch': None})
        self.assertEqual((cleared.json()['repository_url'], cleared.json()['branch']), (None, None))
        self.assertEqual(self.client.patch('/projects/missing', json={'expected_version': 1, 'port': 3000}).status_code, 404)
        self.assertEqual(self.client.get('/projects/NOT_VALID').status_code, 422)

    def test_archive_hides_and_freezes(self):
        self.create()
        self.assertEqual(self.client.post('/projects/shop-api/archive', json={'expected_version': 9}).status_code, 409)
        archived = self.client.post('/projects/shop-api/archive', json={'expected_version': 1}).json()
        self.assertEqual((archived['state'], archived['version']), ('archived', 2))
        self.assertEqual(self.client.get('/projects').json(), [])
        self.assertEqual(len(self.client.get('/projects', params={'include_archived': True}).json()), 1)
        self.assertEqual(self.client.patch('/projects/shop-api', json={'expected_version': 2, 'port': 3000}).status_code, 409)
        self.assertEqual(self.client.post('/projects/shop-api/archive', json={'expected_version': 2}).status_code, 409)
        self.assertEqual(self.client.post('/projects', json=payload()).status_code, 409)

    def test_concurrent_updates_apply_exactly_once(self):
        self.create()
        def attempt(port):
            return self.client.patch('/projects/shop-api', json={'expected_version': 1, 'port': port}).status_code
        with ThreadPoolExecutor(6) as pool:
            codes = sorted(pool.map(attempt, range(3001, 3007)))
        self.assertEqual(codes.count(200), 1)
        self.assertEqual(codes.count(409), 5)
        self.assertEqual(self.client.get('/projects/shop-api').json()['version'], 2)

    def test_legacy_lab_project_is_untouched(self):
        # The state service seeds the legacy project; it must not appear as a managed project.
        self.assertEqual(self.client.get('/projects', params={'include_archived': True}).json(), [])
        self.assertEqual(self.client.get('/projects/release-demo').status_code, 404)
        self.assertEqual(self.client.get('/environment').status_code, 200)

    def test_runtime_role_cannot_delete_or_bypass_constraints(self):
        self.create()
        with self.service.db.engine.connect() as conn:
            with self.assertRaises(DBAPIError):
                conn.execute(text("DELETE FROM project_settings WHERE slug='shop-api'"))
            conn.rollback()
            with self.assertRaises(DBAPIError):
                conn.execute(text("UPDATE project_settings SET port=80 WHERE slug='shop-api'"))
            conn.rollback()
            with self.assertRaises(DBAPIError):
                conn.execute(text("UPDATE project_settings SET created_by='x' WHERE slug='shop-api'"))
            conn.rollback()
            with self.assertRaises(DBAPIError):
                conn.execute(text('DELETE FROM project_audit'))

    def test_browser_session_write_requires_csrf(self):
        self.create()
        with TestClient(create_app(self.settings), base_url='http://127.0.0.1') as browser:
            session = browser.post('/auth/session', json={'key': self.tokens['admin']},
                                   headers={'Origin': 'http://127.0.0.1'})
            self.assertEqual(session.status_code, 200, session.text)
            self.assertEqual(browser.get('/projects').status_code, 200)
            denied = browser.patch('/projects/shop-api', json={'expected_version': 1, 'port': 3000},
                                   headers={'Origin': 'http://127.0.0.1'})
            self.assertEqual(denied.status_code, 403)
            allowed = browser.patch('/projects/shop-api', json={'expected_version': 1, 'port': 3000},
                                    headers={'Origin': 'http://127.0.0.1', 'X-CSRF-Token': session.json()['csrf_token']})
            self.assertEqual(allowed.status_code, 200, allowed.text)


if __name__ == '__main__':
    unittest.main()
