"""GitHub sign-in (against a stand-in GitHub that enforces PKCE) and per-project roles, on PostgreSQL."""
import base64
import hashlib
import unittest
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

import test_state
from backend.api import create_app

GITHUB = {'client_id': 'Iv1.testclient01', 'client_secret': 's' * 40, 'redirect_uri': 'http://127.0.0.1/auth/github/callback',
          'allowed_logins': ['alice', 'Bob', 'carol', 'dave'], 'admins': ['dave']}
PEOPLE = {'alice': 101, 'bob': 102, 'carol': 103, 'dave': 104, 'mallory': 666}
ORIGIN = {'Origin': 'http://127.0.0.1'}


class FakeGitHub:
    """Issues a code per login, checks client secret and PKCE on exchange, and serves /user for the token."""
    def __init__(self):
        self.codes, self.tokens, self.exchanges = {}, {}, 0

    def authorize(self, location, login):
        query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        code = f'code-{login}-{len(self.codes)}'
        self.codes[code] = (login, query['code_challenge'])
        return query, code

    def handler(self, request):
        if request.url.path == '/login/oauth/access_token':
            self.exchanges += 1
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            login, challenge = self.codes.pop(form.get('code'), (None, None))
            verified = challenge == base64.urlsafe_b64encode(hashlib.sha256(form.get('code_verifier', '').encode()).digest()).rstrip(b'=').decode()
            if not login or form.get('client_secret') != GITHUB['client_secret'] or not verified:
                return httpx.Response(200, json={'error': 'bad_verification_code'})
            token = 'gho_' + login
            self.tokens[token] = login
            return httpx.Response(200, json={'access_token': token, 'token_type': 'bearer'})
        if request.url.path == '/user':
            login = self.tokens.get(request.headers.get('authorization', '').removeprefix('Bearer '))
            if not login:
                return httpx.Response(401, json={'message': 'Bad credentials'})
            return httpx.Response(200, json={'id': PEOPLE[login], 'login': login.capitalize() if login == 'bob' else login,
                                             'name': login.title(), 'avatar_url': f'https://avatars.githubusercontent.com/u/{PEOPLE[login]}'})
        return httpx.Response(404)


class AccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_state.PostgreSQLStateTests.setUpClass.__func__(cls)
        cls.settings = replace(cls.settings, github=GITHUB)

    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)

    def setUp(self):
        test_state.PostgreSQLStateTests.setUp(self)   # truncates and opens the key-authenticated client
        self.context.__exit__(None, None, None)
        from sqlalchemy import text
        with self.clean_engine.begin() as conn:
            conn.execute(text('TRUNCATE users CASCADE'))
        self.github = FakeGitHub()
        self.app = create_app(self.settings, github_transport=httpx.MockTransport(self.github.handler))
        self.context = TestClient(self.app, base_url='http://127.0.0.1')
        self.client = self.context.__enter__()
        self.client.headers['X-API-Key'] = self.tokens['admin']
        self.people = {}

    def tearDown(self):
        self.context.__exit__(None, None, None)

    def sign_in(self, login, follow=True):
        browser = TestClient(self.app, base_url='http://127.0.0.1')
        start = browser.get('/auth/github/start', follow_redirects=False)
        self.assertEqual(start.status_code, 302)
        query, code = self.github.authorize(start.headers['location'], login)
        callback = browser.get('/auth/github/callback', params={'code': code, 'state': query['state']})
        if follow:
            self.assertEqual(callback.status_code, 200, callback.text)
            session = browser.get('/auth/session').json()
            browser.headers.update({**ORIGIN, 'X-CSRF-Token': session['csrf_token']})
            self.people[login] = browser
        return browser, callback, query

    # ------------------------------------------------------------------ sign-in
    def test_sign_in_flow_uses_state_and_pkce_and_creates_the_person(self):
        browser, callback, query = self.sign_in('alice')
        self.assertTrue(self.client.get('/auth/providers').json()['github'])
        self.assertEqual((query['client_id'], query['scope'], query['code_challenge_method']), ('Iv1.testclient01', 'read:user', 'S256'))
        self.assertIn('url=/', callback.text, 'continues with a same-origin navigation so the Strict cookie is sent')
        session = browser.get('/auth/session').json()
        self.assertEqual((session['role'], session['user']['login'], session['user']['admin']), ('member', 'alice', False))
        self.assertEqual(self.client.get('/users').json()[0]['login'], 'alice')
        self.assertNotIn('gho_', str(self.client.get('/users').json()), 'GitHub tokens are never stored')
        self.assertEqual(browser.get('/environment').status_code, 200, 'members can read the shared pages')
        self.assertEqual(browser.get('/audit').status_code, 403, 'but not the admin audit trail')

    def test_sign_in_is_refused_when_state_or_code_is_wrong(self):
        browser = TestClient(self.app, base_url='http://127.0.0.1')
        self.assertEqual(browser.get('/auth/github/callback', params={'code': 'x', 'state': 'y'}).status_code, 400, 'no state cookie')
        start = browser.get('/auth/github/start', follow_redirects=False)
        query, code = self.github.authorize(start.headers['location'], 'alice')
        self.assertIn('expired', browser.get('/auth/github/callback', params={'code': code, 'state': 'forged'}).text)
        self.assertIn('cancelled', browser.get('/auth/github/callback', params={'error': 'access_denied'}).text)
        start = browser.get('/auth/github/start', follow_redirects=False)
        query, _ = self.github.authorize(start.headers['location'], 'alice')
        refused = browser.get('/auth/github/callback', params={'code': 'code-unknown', 'state': query['state']})
        self.assertIn('did not confirm', refused.text)
        self.assertEqual(browser.get('/auth/session').status_code, 401)

    def test_only_allowlisted_logins_get_in(self):
        browser, callback, _ = self.sign_in('mallory', follow=False)
        self.assertEqual(callback.status_code, 403)
        self.assertIn('not allowed', callback.text)
        self.assertEqual(browser.get('/auth/session').status_code, 401)
        self.assertEqual(self.client.get('/users').json(), [], 'refused people are not stored')

    def test_logins_are_case_insensitive_and_admins_come_from_config(self):
        bob, _, _ = self.sign_in('bob')
        self.assertEqual(bob.get('/auth/session').json()['user']['login'], 'Bob')
        dave, _, _ = self.sign_in('dave')
        self.assertEqual(dave.get('/auth/session').json()['role'], 'admin')
        self.assertEqual(dave.get('/audit').status_code, 200)

    def test_a_reused_login_does_not_lock_out_its_new_owner(self):
        self.sign_in('alice')
        PEOPLE['alice'] = 201      # the old alice renamed; a different GitHub account now owns the login
        try:
            browser, callback, _ = self.sign_in('alice')
        finally:
            PEOPLE['alice'] = 101
        # Usernames belong to the platform now: the new GitHub owner of the login gets a free variant.
        self.assertEqual(browser.get('/auth/session').json()['user']['login'], 'alice-2')
        self.assertEqual(sorted(u['login'] for u in self.client.get('/users').json()), ['alice', 'alice-2'])

    # ------------------------------------------------------------------ project roles
    def create(self, browser, slug='shop-api'):
        response = browser.post('/projects', json={'slug': slug, 'display_name': 'Shop', 'repository_url': 'https://github.com/acme/shop.git', 'branch': 'main'})
        self.assertEqual(response.status_code, 201, response.text)

    def test_creator_owns_the_project_and_others_cannot_see_it(self):
        alice, _, _ = self.sign_in('alice'); bob, _, _ = self.sign_in('bob')
        self.create(alice)
        self.assertEqual(alice.get('/projects/shop-api').json()['access'], {'role': 'owner', 'can_develop': True, 'can_own': True})
        self.assertEqual(self.client.get('/projects/shop-api/members').json()[0]['login'], 'alice')
        self.assertEqual(bob.get('/projects').json(), [])
        for path in ('/projects/shop-api', '/projects/shop-api/builds', '/projects/shop-api/members'):
            self.assertEqual(bob.get(path).status_code, 404, f'{path} must not reveal the project')
        self.assertEqual(bob.post('/projects/shop-api/builds').status_code, 404)

    def test_roles_decide_what_members_can_do(self):
        alice, _, _ = self.sign_in('alice'); bob, _, _ = self.sign_in('bob')
        self.create(alice)
        self.assertEqual(alice.post('/projects/shop-api/members', json={'login': 'BOB', 'role': 'viewer'}).status_code, 201)
        self.assertEqual(bob.get('/projects/shop-api').json()['access']['role'], 'viewer')
        self.assertEqual(bob.post('/projects/shop-api/builds').status_code, 403)
        self.assertEqual(bob.patch('/projects/shop-api', json={'expected_version': 1, 'replicas': 3}).status_code, 403)
        self.assertEqual(alice.patch('/projects/shop-api/members/bob', json={'role': 'developer'}).status_code, 200)
        self.assertEqual(bob.patch('/projects/shop-api', json={'expected_version': 1, 'replicas': 3}).status_code, 200)
        self.assertEqual(bob.post('/projects/shop-api/builds').status_code, 201)
        self.assertEqual(bob.post('/projects/shop-api/members', json={'login': 'carol', 'role': 'viewer'}).status_code, 403)
        self.assertEqual(bob.post('/projects/shop-api/archive', json={'expected_version': 2}).status_code, 403)
        self.assertEqual(bob.get('/projects/shop-api/audit').status_code, 403)
        history = alice.get('/projects/shop-api/audit').json()
        self.assertTrue({'member_added', 'member_role_changed', 'build_requested'} <= {h['action'] for h in history})
        self.assertTrue(any(h['actor'] == 'user:Bob' for h in history), 'actions are attributed to the person')

    def test_membership_rules(self):
        alice, _, _ = self.sign_in('alice'); bob, _, _ = self.sign_in('bob')
        self.create(alice)
        self.assertIn('No account named', alice.post('/projects/shop-api/members', json={'login': 'carol', 'role': 'viewer'}).json()['detail'])
        self.assertEqual(alice.post('/projects/shop-api/members', json={'login': 'bad login!', 'role': 'viewer'}).status_code, 422)
        self.assertIn('at least one owner', alice.post('/projects/shop-api/members/alice/remove').json()['detail'])
        self.assertIn('at least one owner', alice.patch('/projects/shop-api/members/alice', json={'role': 'viewer'}).json()['detail'])
        alice.post('/projects/shop-api/members', json={'login': 'bob', 'role': 'owner'})
        self.assertIn('already', alice.post('/projects/shop-api/members', json={'login': 'bob', 'role': 'viewer'}).json()['detail'])
        self.assertEqual(bob.post('/projects/shop-api/members/alice/remove').status_code, 200, 'another owner may remove alice')
        self.assertEqual(alice.get('/projects/shop-api').status_code, 404, 'removed members lose access at once')
        self.assertEqual([m['login'] for m in bob.get('/projects/shop-api/members').json()], ['Bob'])
        self.assertEqual(bob.post('/projects/shop-api/members', json={'login': 'alice', 'role': 'viewer'}).status_code, 201, 're-adding works')

    def test_writes_from_a_person_need_the_csrf_token(self):
        alice, _, _ = self.sign_in('alice')
        del alice.headers['X-CSRF-Token']
        self.assertEqual(alice.post('/projects', json={'slug': 'shop-api', 'display_name': 'Shop'}).status_code, 403)

    def test_platform_admin_and_access_keys_see_every_project(self):
        alice, _, _ = self.sign_in('alice'); dave, _, _ = self.sign_in('dave')
        self.create(alice)
        self.assertEqual(dave.get('/projects/shop-api').json()['access']['role'], 'owner')
        self.assertEqual([p['slug'] for p in self.client.get('/projects', headers={'X-API-Key': self.tokens['read']}).json()], ['shop-api'])
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers={'X-API-Key': self.tokens['read']}).status_code, 403)
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers={'X-API-Key': self.tokens['developer']}).status_code, 201)


class GitHubConfigTests(unittest.TestCase):
    def test_configuration_is_validated(self):
        from backend.config import check_github
        check_github(GITHUB)
        for bad in ({**GITHUB, 'allowed_logins': []}, {**GITHUB, 'admins': ['zed']}, {**GITHUB, 'client_secret': 'short'},
                    {**GITHUB, 'redirect_uri': 'http://evil.example/auth/github/callback'}, {**GITHUB, 'token_url': 'http://evil.example/token'},
                    {**GITHUB, 'unknown': 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_github(bad)


if __name__ == '__main__':
    unittest.main()
