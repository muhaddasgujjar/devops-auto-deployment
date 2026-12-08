"""Build queue, builder leases, stage ordering and logs against PostgreSQL with the restricted runtime role."""
import hashlib
import unittest
from dataclasses import replace
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import text

import test_state
from backend import builds
from backend.api import create_app

SHA = 'a' * 40
DIGEST = 'sha256:' + 'b' * 64


class ProjectBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_state.PostgreSQLStateTests.setUpClass.__func__(cls)
        cls.tokens['builder'] = 'test-builder-key-01234567890123456789'
        cls.settings = replace(cls.settings, api_keys={**cls.settings.api_keys,
                               hashlib.sha256(cls.tokens['builder'].encode()).hexdigest(): 'builder'})

    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)
    setUp = test_state.PostgreSQLStateTests.setUp
    tearDown = test_state.PostgreSQLStateTests.tearDown

    def role(self, name):
        return {'X-API-Key': self.tokens[name]}

    def project(self, slug='shop-api', source=True):
        body = {'slug': slug, 'display_name': 'Shop', 'port': 3000}
        if source:
            body.update(repository_url='https://github.com/acme/shop.git', branch='main')
        self.assertEqual(self.client.post('/projects', json=body).status_code, 201)

    def request(self, slug='shop-api', role='developer'):
        return self.client.post(f'/projects/{slug}/builds', headers=self.role(role))

    def claim(self):
        response = self.client.post('/builder/claim', headers=self.role('builder'))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def event(self, build, **body):
        body.setdefault('lease_id', build['lease_id'])
        return self.client.post(f"/builder/builds/{build['id']}/events", json=body, headers=self.role('builder'))

    def logs(self, number=1, after=0, slug='shop-api'):
        return self.client.get(f'/projects/{slug}/builds/{number}/logs', params={'after': after}).json()

    # ------------------------------------------------------------------ requesting
    def test_request_rules_and_roles(self):
        self.project(); self.project('no-source', source=False)
        self.assertEqual(self.request(role='read').status_code, 403)
        self.assertEqual(self.request('no-source').status_code, 409)
        self.assertEqual(self.request('missing').status_code, 404)
        first = self.request()
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual((first.json()['number'], first.json()['state'], first.json()['branch']), (1, 'queued', 'main'))
        self.assertNotIn('lease_id', first.json())
        self.assertEqual(self.request().status_code, 409, 'only one active build per project')
        self.assertEqual(self.client.post('/projects/shop-api/archive', json={'expected_version': 1}).status_code, 200)
        self.client.post('/projects/shop-api/builds/1/cancel')
        self.assertEqual(self.request().status_code, 409, 'archived projects cannot be built')
        audit = self.client.get('/projects/shop-api/audit').json()
        self.assertIn('build_requested', [a['action'] for a in audit])

    def test_build_uses_settings_at_request_time(self):
        self.project(); self.request()
        self.client.patch('/projects/shop-api', json={'expected_version': 1, 'repository_url': 'https://github.com/acme/other.git', 'branch': 'dev'})
        build = self.claim()
        self.assertEqual((build['repository_url'], build['branch'], build['settings_version']), ('https://github.com/acme/shop.git', 'main', 1))
        self.assertEqual(build['runtime'], {'port': 3000, 'health_path': '/healthz'})

    def test_app_folder_and_start_command_are_recorded_per_build(self):
        self.project()
        changed = self.client.patch('/projects/shop-api', json={'expected_version': 1, 'root_directory': './apps/web/',
                                                                 'start_command': 'node dist/server.js'})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()['root_directory'], changed.json()['start_command']), ('apps/web', 'node dist/server.js'))
        self.request()
        self.client.patch('/projects/shop-api', json={'expected_version': 2, 'root_directory': None, 'start_command': ''})
        current = self.client.get('/projects/shop-api').json()
        self.assertEqual((current['root_directory'], current['start_command']), (None, None))
        build = self.claim()
        self.assertEqual((build['root_directory'], build['start_command']), ('apps/web', 'node dist/server.js'))
        # Paths are always inside the repository: a leading slash means the repository root, not the host.
        self.assertEqual(self.client.patch('/projects/shop-api', json={'expected_version': 3, 'root_directory': '/etc'}).json()['root_directory'], 'etc')
        for bad in ({'root_directory': '../secrets'}, {'root_directory': 'a/../b'}, {'root_directory': '~/x'},
                    {'root_directory': '.git'}, {'start_command': 'node a.js\nrm -rf /'}, {'start_command': 'x' * 1001}):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.patch('/projects/shop-api', json={'expected_version': 4, **bad}).status_code, 422)

    # ------------------------------------------------------------------ builder
    def test_successful_build_flow(self):
        self.project(); self.request()
        self.assertEqual(self.client.post('/builder/claim', headers=self.role('developer')).status_code, 403)
        build = self.claim()
        self.assertEqual(build['state'], 'fetching')
        self.assertIsNone(self.client.post('/builder/claim', headers=self.role('builder')).json(), 'nothing else queued')
        logs = [{'stage': 'fetching', 'stream': 'output', 'line': f'line {i}'} for i in range(3)]
        self.assertEqual(self.event(build, logs=logs).json(), {'state': 'fetching', 'cancel_requested': False})
        self.assertEqual(self.event(build, state='building', source_commit=SHA).json()['state'], 'building')
        self.assertEqual(self.event(build, state='scanning', image='release-lab/shop-api:aaaa-b1', image_digest=DIGEST).status_code, 200)
        done = self.event(build, state='succeeded', scan={'tool': 'trivy', 'high': 0, 'critical': 0},
                          logs=[{'stage': 'finished', 'stream': 'system', 'line': 'ok'}])
        self.assertEqual(done.json()['state'], 'succeeded', done.text)
        detail = self.client.get('/projects/shop-api/builds/1', headers=self.role('read')).json()
        self.assertEqual((detail['state'], detail['source_commit'], detail['image_digest']), ('succeeded', SHA, DIGEST))
        self.assertNotIn('lease_id', detail)
        self.assertIsNotNone(detail['finished_at'])
        everything = self.logs()
        self.assertEqual(everything['total'], 6)
        self.assertEqual([x['seq'] for x in everything['lines']], [1, 2, 3, 4, 5, 6])
        self.assertEqual([x['line'] for x in self.logs(after=4)['lines']], ['line 2', 'ok'])
        self.assertEqual(self.event(build, logs=[]).status_code, 409, 'finished builds reject further reports')
        self.assertEqual(self.request().json()['number'], 2, 'numbers increase per project')

    def test_out_of_order_and_foreign_reports_are_refused(self):
        self.project(); self.request()
        build = self.claim()
        self.assertEqual(self.event(build, state='building').status_code, 409, 'commit must be recorded first')
        self.assertEqual(self.event(build, state='succeeded').status_code, 409)
        self.assertEqual(self.event(build, state='cancelled').status_code, 409, 'nobody asked to cancel')
        self.assertEqual(self.event(build, lease_id='0' * 36, logs=[]).status_code, 409)
        self.assertEqual(self.event(build, state='failed').status_code, 422, 'failure needs a reason and stage')
        self.assertEqual(self.event(build, logs=[{'stage': 'bogus', 'stream': 'output', 'line': 'x'}]).status_code, 422)
        self.event(build, state='building', source_commit=SHA)
        self.assertEqual(self.event(build, source_commit='c' * 40).status_code, 409, 'commit cannot change')
        self.assertEqual(self.event(build, state='succeeded').status_code, 409, 'needs image and digest')
        failed = self.event(build, state='failed', failure_stage='building', failure_reason='docker build failed')
        self.assertEqual(failed.json()['state'], 'failed')
        detail = self.client.get('/projects/shop-api/builds/1').json()
        self.assertEqual((detail['failure_stage'], detail['failure_reason']), ('building', 'docker build failed'))

    def test_cancel_queued_and_running(self):
        self.project(); self.request()
        queued = self.client.post('/projects/shop-api/builds/1/cancel', headers=self.role('developer'))
        self.assertEqual(queued.json()['state'], 'cancelled')
        self.assertEqual(self.client.post('/projects/shop-api/builds/1/cancel').status_code, 409)
        self.assertIsNone(self.client.post('/builder/claim', headers=self.role('builder')).json())
        self.request()
        build = self.claim()
        self.assertEqual(self.client.post('/projects/shop-api/builds/2/cancel', headers=self.role('read')).status_code, 403)
        self.assertEqual(self.client.post('/projects/shop-api/builds/2/cancel').json()['state'], 'fetching')
        self.assertTrue(self.event(build, logs=[]).json()['cancel_requested'], 'builder learns about the request')
        self.assertEqual(self.event(build, state='cancelled').json()['state'], 'cancelled')

    def test_abandoned_build_fails_when_lease_expires(self):
        self.project(); self.project('other-app')
        self.request(); build = self.claim()
        with self.clean_engine.begin() as conn:
            conn.execute(text("UPDATE project_builds SET lease_until = now() - interval '1 second' WHERE id = :id"), {'id': build['id']})
        self.request('other-app')
        self.assertEqual(self.claim()['project'], 'other-app')
        detail = self.client.get('/projects/shop-api/builds/1').json()
        self.assertEqual((detail['state'], detail['failure_stage']), ('failed', 'fetching'))
        self.assertIn('stopped responding', detail['failure_reason'])
        self.assertEqual(self.event(build, logs=[]).status_code, 409)

    def test_log_volume_is_bounded(self):
        self.project(); self.request(); build = self.claim()
        with mock.patch.object(builds, 'MAX_LOG_LINES', 6):
            self.event(build, logs=[{'stage': 'fetching', 'stream': 'output', 'line': f'n{i}'} for i in range(10)])
            self.event(build, logs=[{'stage': 'fetching', 'stream': 'output', 'line': 'more'}])
        lines = self.logs()['lines']
        self.assertEqual(len(lines), 6)
        self.assertIn('Log limit', lines[-1]['line'])

    def test_builder_key_cannot_open_browser_session(self):
        response = self.client.post('/auth/session', json={'key': self.tokens['builder']}, headers={'Origin': 'http://127.0.0.1', 'X-API-Key': ''})
        self.assertEqual(response.status_code, 403)

    def test_runtime_role_cannot_rewrite_history(self):
        self.project(); self.request()
        from sqlalchemy.exc import DBAPIError
        with self.service.db.engine.connect() as conn:
            for statement in ('DELETE FROM project_build_logs', 'DELETE FROM project_builds',
                              "UPDATE project_builds SET repository_url='https://evil.example/x'"):
                with self.subTest(statement=statement), self.assertRaises(DBAPIError):
                    conn.execute(text(statement))
                conn.rollback()


if __name__ == '__main__':
    unittest.main()
