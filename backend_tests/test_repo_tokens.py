"""Repository tokens on PostgreSQL: write-only, encrypted, pinned per build, handed only to the builder."""
import json
import unittest

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import test_state
import test_project_secrets

TOKEN = 'ghp_hunter2TestToken0123456789abcdefABCD'


class RepoTokenTests(unittest.TestCase):
    setUpClass = classmethod(test_project_secrets.ProjectSecretTests.setUpClass.__func__)
    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)
    setUp = test_state.PostgreSQLStateTests.setUp
    tearDown = test_state.PostgreSQLStateTests.tearDown
    role, project = test_project_secrets.ProjectSecretTests.role, test_project_secrets.ProjectSecretTests.project

    def put(self, token=TOKEN, role='developer', **extra):
        return self.client.put('/projects/shop-api/repository-token', json={'token': token, **extra}, headers=self.role(role))

    def claim(self):
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers=self.role('developer')).status_code, 201)
        return self.client.post('/builder/claim', headers=self.role('builder')).json()

    def test_token_is_write_only_encrypted_and_audited(self):
        self.project()
        self.assertEqual(self.client.get('/projects/shop-api/repository-token', headers=self.role('read')).json(), {'configured': False})
        saved = self.put()
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual((saved.json()['configured'], saved.json()['username'], saved.json()['replaced']), (True, 'x-access-token', False))
        self.assertTrue(self.put(TOKEN + 'X', username='deploy-bot').json()['replaced'])
        shown = self.client.get('/projects/shop-api/repository-token', headers=self.role('read')).json()
        self.assertEqual(shown['username'], 'deploy-bot')
        audit = self.client.get('/projects/shop-api/audit').json()
        self.assertEqual([a['action'] for a in audit][:2], ['repo_token_set', 'repo_token_set'])
        everything = json.dumps(shown) + json.dumps(audit) + self.client.get('/projects/shop-api').text \
            + self.client.get('/projects/shop-api/secrets').text
        self.assertNotIn('hunter2', everything)
        with self.clean_engine.connect() as conn:
            stored = conn.execute(text('SELECT ciphertext FROM project_repo_tokens')).all()
        self.assertEqual(len(stored), 2)
        self.assertTrue(all(b'hunter2' not in bytes(c) for (c,) in stored))

    def test_only_developers_change_it_and_validation_never_echoes_it(self):
        self.project()
        self.assertEqual(self.put(role='read').status_code, 403)
        for bad in ('short', 'has space ' + TOKEN, TOKEN + '\n', 'x' * 1001):
            with self.subTest(bad=bad[:12]):
                response = self.put(bad)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(bad[:20], response.text)
        self.assertEqual(self.put(username='bad user').status_code, 422)
        self.assertEqual(self.client.post('/projects/shop-api/repository-token/remove', headers=self.role('developer')).status_code, 404)

    def test_builder_gets_the_pinned_token_and_people_never_do(self):
        self.project(); self.put()
        job = self.claim()
        self.assertEqual(job['repository_credentials'], {'username': 'x-access-token', 'token': TOKEN})
        self.assertNotIn('repo_token_id', job)
        # Replacing or removing the token after the build was requested does not change what that build uses...
        builds = self.client.get('/projects/shop-api/builds', headers=self.role('read'))
        self.assertTrue(builds.json()[0]['uses_repository_token'])
        self.assertNotIn('hunter2', builds.text)
        self.assertNotIn('repo_token_id', builds.text)
        # ...and a build requested after removal clones without one.
        self.assertEqual(self.client.post('/projects/shop-api/repository-token/remove', headers=self.role('developer')).status_code, 200)
        self.client.post(f"/builder/builds/{job['id']}/events", json={'lease_id': job['lease_id'], 'state': 'failed',
                         'failure_stage': 'fetching', 'failure_reason': 'test'}, headers=self.role('builder'))
        later = self.claim()
        self.assertNotIn('repository_credentials', later)
        self.assertEqual(self.client.get('/projects/shop-api/audit').json()[1]['action'], 'repo_token_removed')

    def test_token_pinned_when_requested_not_when_claimed(self):
        self.project(); self.put()
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers=self.role('developer')).status_code, 201)
        self.put(TOKEN + 'NEW')
        job = self.client.post('/builder/claim', headers=self.role('builder')).json()
        self.assertEqual(job['repository_credentials']['token'], TOKEN)

    def test_unreadable_token_fails_the_build_with_a_plain_reason(self):
        self.project(); self.put()
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers=self.role('developer')).status_code, 201)
        with self.clean_engine.begin() as conn:
            conn.execute(text("UPDATE project_repo_tokens SET ciphertext = decode(repeat('00', 40), 'hex')"))
        self.assertIsNone(self.client.post('/builder/claim', headers=self.role('builder')).json())
        build = self.client.get('/projects/shop-api/builds/1', headers=self.role('read')).json()
        self.assertEqual((build['state'], build['failure_stage']), ('failed', 'fetching'))
        self.assertIn('Save the token again', build['failure_reason'])

    def test_runtime_role_cannot_rewrite_or_delete_tokens(self):
        self.project(); self.put()
        with self.service.db.engine.connect() as conn:
            for statement in ('DELETE FROM project_repo_tokens', "UPDATE project_repo_tokens SET ciphertext = '\\x00'",
                              "UPDATE project_repo_tokens SET project = 'other'"):
                with self.subTest(statement=statement), self.assertRaises(DBAPIError):
                    conn.execute(text(statement))
                conn.rollback()

    def test_an_app_secret_ciphertext_cannot_be_replayed_as_a_token(self):
        self.project()
        self.client.put('/projects/shop-api/secrets/API_TOKEN', json={'value': TOKEN}, headers=self.role('developer'))
        self.put('placeholder-token')
        with self.clean_engine.begin() as conn:
            row = conn.execute(text('SELECT id, nonce, ciphertext FROM project_secrets')).mappings().one()
            conn.execute(text('UPDATE project_repo_tokens SET id = :id, nonce = :n, ciphertext = :c'),
                         {'id': row['id'], 'n': row['nonce'], 'c': row['ciphertext']})
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers=self.role('developer')).status_code, 201)
        self.assertIsNone(self.client.post('/builder/claim', headers=self.role('builder')).json())
        self.assertEqual(self.client.get('/projects/shop-api/builds/1', headers=self.role('read')).json()['state'], 'failed')


if __name__ == '__main__':
    unittest.main()
