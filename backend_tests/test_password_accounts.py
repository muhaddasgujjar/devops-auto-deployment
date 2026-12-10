"""Username + password accounts, Google sign-in and account linking, admin user controls and the platform pages."""
import base64
import hashlib
import unittest
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text

import test_state
from backend.api import create_app
from test_accounts import GITHUB, ORIGIN, FakeGitHub

GOOGLE = {'client_id': '1234-test.apps.googleusercontent.com', 'client_secret': 'g' * 35,
          'redirect_uri': 'http://127.0.0.1/auth/google/callback'}
GOOD = 'correct horse battery'


class FakeGoogle:
    """Issues codes for a profile, checks secret, grant type and PKCE, and serves userinfo."""
    def __init__(self):
        self.codes, self.tokens = {}, {}

    def authorize(self, location, profile):
        query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        code = f'4/code-{len(self.codes)}'
        self.codes[code] = (profile, query['code_challenge'])
        return query, code

    def handler(self, request):
        if request.url.path == '/token':
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            profile, challenge = self.codes.pop(form.get('code'), (None, None))
            verified = challenge == base64.urlsafe_b64encode(hashlib.sha256(form.get('code_verifier', '').encode()).digest()).rstrip(b'=').decode()
            if not profile or form.get('client_secret') != GOOGLE['client_secret'] or form.get('grant_type') != 'authorization_code' or not verified:
                return httpx.Response(400, json={'error': 'invalid_grant'})
            token = f'ya29.{len(self.tokens)}'
            self.tokens[token] = profile
            return httpx.Response(200, json={'access_token': token, 'token_type': 'Bearer'})
        if request.url.path == '/userinfo':
            profile = self.tokens.get(request.headers.get('authorization', '').removeprefix('Bearer '))
            return httpx.Response(200, json=profile) if profile else httpx.Response(401)
        return httpx.Response(404)


def person(sub, email, verified=True):
    return {'sub': sub, 'email': email, 'email_verified': verified, 'name': email.split('@')[0].title(),
            'picture': f'https://lh3.googleusercontent.com/a/{sub}'}


class PasswordAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_state.PostgreSQLStateTests.setUpClass.__func__(cls)
        open_github = {k: v for k, v in GITHUB.items() if k not in ('allowed_logins', 'admins')}
        cls.base_settings = replace(cls.settings, github=open_github,
                                    google={**GOOGLE, 'token_url': 'http://127.0.0.1/token', 'api_url': 'http://127.0.0.1/userinfo'},
                                    accounts={'signup': True, 'admins': ['root']})

    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)

    def setUp(self):
        test_state.PostgreSQLStateTests.setUp(self)
        self.context.__exit__(None, None, None)
        with self.clean_engine.begin() as conn:
            conn.execute(text('TRUNCATE users, account_events CASCADE'))
        self.open(self.base_settings)

    def open(self, settings):
        if getattr(self, 'context', None):
            self.context.__exit__(None, None, None)
        self.github, self.google = FakeGitHub(), FakeGoogle()
        self.app = create_app(settings, github_transport=httpx.MockTransport(self.github.handler),
                              google_transport=httpx.MockTransport(self.google.handler))
        self.context = TestClient(self.app, base_url='http://127.0.0.1')
        self.client = self.context.__enter__()
        self.client.headers['X-API-Key'] = self.tokens['admin']

    def tearDown(self):
        self.context.__exit__(None, None, None)

    def browser(self):
        return TestClient(self.app, base_url='http://127.0.0.1', headers=ORIGIN)

    def signed_in(self, browser, response):
        self.assertEqual(response.status_code, 200, response.text)
        browser.headers['X-CSRF-Token'] = response.json()['csrf_token']
        return browser

    def sign_up(self, username='erin', email='erin@example.com', password=GOOD):
        browser = self.browser()
        return self.signed_in(browser, browser.post('/auth/signup', json={'username': username, 'email': email, 'password': password}))

    def google_sign_in(self, profile, browser=None, link=False):
        browser = browser or self.browser()
        start = browser.get('/auth/google/start' + ('?link=true' if link else ''), follow_redirects=False)
        self.assertEqual(start.status_code, 302, start.text)
        query, code = self.google.authorize(start.headers['location'], profile)
        return browser, browser.get('/auth/google/callback', params={'code': code, 'state': query['state']}), query

    # ------------------------------------------------------------------ passwords
    def test_sign_up_then_sign_in_with_username_or_email(self):
        self.assertEqual(self.client.get('/auth/providers').json(), {'password': True, 'signup': True, 'github': True, 'google': True})
        erin = self.sign_up()
        self.assertEqual(erin.get('/auth/session').json()['user']['login'], 'erin')
        self.assertEqual(erin.post('/projects', json={'slug': 'erin-app', 'display_name': 'Erin'}).status_code, 201)
        for login in ('erin', 'ERIN@example.com'):
            other = self.browser()
            self.signed_in(other, other.post('/auth/login', json={'login': login, 'password': GOOD}))
            self.assertEqual(other.get('/projects/erin-app').json()['access']['role'], 'owner')
        stored = str(self.client.get('/users').json())
        self.assertNotIn(GOOD, stored)
        self.assertNotIn('scrypt', stored, 'password hashes are never returned')

    def test_wrong_passwords_and_unknown_users_get_the_same_answer(self):
        self.sign_up()
        browser = self.browser()
        wrong = browser.post('/auth/login', json={'login': 'erin', 'password': 'not the password'})
        unknown = browser.post('/auth/login', json={'login': 'nobody', 'password': 'not the password'})
        self.assertEqual((wrong.status_code, unknown.status_code), (401, 401))
        self.assertEqual(wrong.json(), unknown.json())
        self.assertEqual(browser.get('/auth/session').status_code, 401)
        self.assertEqual(self.browser().post('/auth/login', json={'login': 'erin', 'password': GOOD},
                                             headers={'Origin': 'http://evil.example'}).status_code, 403, 'same-origin only')

    def test_sign_up_rules(self):
        browser = self.browser()
        weak = browser.post('/auth/signup', json={'username': 'erin', 'email': 'erin@example.com', 'password': 'short'})
        self.assertEqual(weak.status_code, 422)
        self.assertEqual(weak.json()['detail'][0]['field'], 'password')
        self.assertIn('username', browser.post('/auth/signup', json={'username': 'erin', 'email': 'e@example.com', 'password': 'erin-is-the-best'}).text)
        self.assertEqual(browser.post('/auth/signup', json={'username': 'a!', 'email': 'e@example.com', 'password': GOOD}).status_code, 422)
        self.sign_up()
        self.assertIn('taken', self.browser().post('/auth/signup', json={'username': 'Erin', 'email': 'x@example.com', 'password': GOOD}).json()['detail'])
        self.assertIn('already exists', self.browser().post('/auth/signup', json={'username': 'erin2', 'email': 'ERIN@example.com', 'password': GOOD}).json()['detail'])
        self.assertIn('taken', self.browser().post('/auth/signup', json={'username': 'root', 'email': 'r@example.com', 'password': GOOD}).json()['detail'],
                      'configured admin usernames cannot be claimed by sign-up')

    def test_closed_sign_up(self):
        self.open(replace(self.base_settings, accounts={'signup': False, 'admins': ['root']}))
        self.assertFalse(self.client.get('/auth/providers').json()['signup'])
        self.assertEqual(self.browser().post('/auth/signup', json={'username': 'erin', 'email': 'e@example.com', 'password': GOOD}).status_code, 403)
        _, callback, _ = self.google_sign_in(person('11', 'new@example.com'))
        self.assertEqual(callback.status_code, 403)
        self.assertIn('cannot be created', callback.text)

    def test_operator_created_admin(self):
        from backend.accounts import AccountService
        AccountService(self.app.state.service).create_password_user('root', 'root@example.com', GOOD, actor='operator:create_user')
        root = self.browser()
        self.signed_in(root, root.post('/auth/login', json={'login': 'root', 'password': GOOD}))
        self.assertEqual(root.get('/auth/session').json()['role'], 'admin')
        self.assertEqual(root.get('/users').status_code, 200)

    def test_change_password(self):
        erin = self.sign_up()
        bad = erin.post('/account/password', json={'current_password': 'wrong one!', 'new_password': 'another fine phrase'})
        self.assertEqual(bad.json()['detail'][0]['field'], 'current_password')
        self.assertEqual(erin.post('/account/password', json={'current_password': GOOD, 'new_password': 'another fine phrase'}).status_code, 200)
        self.assertEqual(self.browser().post('/auth/login', json={'login': 'erin', 'password': GOOD}).status_code, 401)
        self.assertEqual(self.browser().post('/auth/login', json={'login': 'erin', 'password': 'another fine phrase'}).status_code, 200)

    def test_disabled_accounts_lose_access_at_once(self):
        from backend.accounts import AccountService
        AccountService(self.app.state.service).create_password_user('root', 'root@example.com', GOOD)
        root = self.browser(); self.signed_in(root, root.post('/auth/login', json={'login': 'root', 'password': GOOD}))
        erin = self.sign_up()
        self.assertEqual(root.post('/users/erin/disable').status_code, 200)
        self.assertEqual(erin.get('/projects').status_code, 401)
        self.assertEqual(self.browser().post('/auth/login', json={'login': 'erin', 'password': GOOD}).status_code, 401)
        self.assertIn('own account', root.post('/users/root/disable').json()['detail'])
        self.assertEqual(erin.post('/users/root/disable').status_code, 401)
        root.post('/users/erin/enable')
        self.assertEqual(self.browser().post('/auth/login', json={'login': 'erin', 'password': GOOD}).status_code, 200)
        actions = [e['action'] for e in root.get('/platform/audit').json()['accounts']]
        self.assertTrue({'signed_up', 'signed_in', 'sign_in_failed', 'account_disabled', 'account_enabled'} <= set(actions))

    # ------------------------------------------------------------------ Google
    def test_google_sign_in_creates_an_account_from_the_verified_email(self):
        browser, callback, query = self.google_sign_in(person('1001', 'frank.smith@example.com'))
        self.assertEqual(callback.status_code, 200, callback.text)
        self.assertEqual((query['scope'], query['code_challenge_method'], query['response_type']), ('openid email profile', 'S256', 'code'))
        session = browser.get('/auth/session').json()
        self.assertEqual(session['user']['login'], 'frank-smith')
        browser.headers['X-CSRF-Token'] = session['csrf_token']
        account = browser.get('/account').json()
        self.assertEqual(account['methods'], {'password': False, 'github': None, 'google': 'frank.smith@example.com'})
        self.assertIn('only way to sign in', browser.post('/account/google/unlink').json()['detail'])
        self.assertEqual(browser.post('/account/password', json={'new_password': 'my own new phrase'}).status_code, 200,
                         'an account without a password can set one without a current password')
        self.assertEqual(browser.post('/account/google/unlink').status_code, 200)
        _, again, _ = self.google_sign_in(person('1001', 'frank.smith@example.com'))
        self.assertEqual(self.browser().post('/auth/login', json={'login': 'frank-smith', 'password': 'my own new phrase'}).status_code, 200)
        self.assertIn('already exists', again.text, 'after unlinking, the same email cannot silently create or take an account')

    def test_google_never_takes_over_an_account_by_email(self):
        self.sign_up()
        _, callback, _ = self.google_sign_in(person('2002', 'erin@example.com'))
        self.assertEqual(callback.status_code, 403)
        self.assertIn('Sign in to it with its password', callback.text)
        _, unverified, _ = self.google_sign_in(person('2003', 'x@example.com', verified=False))
        self.assertIn('no verified email', unverified.text)

    def test_linking_google_and_github_to_a_password_account(self):
        erin = self.sign_up()
        _, linked, _ = self.google_sign_in(person('3003', 'erin.work@example.com'), browser=erin, link=True)
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertIn('/#/account', linked.text)
        start = erin.get('/auth/github/start?link=true', follow_redirects=False)
        query, code = self.github.authorize(start.headers['location'], 'alice')
        self.assertEqual(erin.get('/auth/github/callback', params={'code': code, 'state': query['state']}).status_code, 200)
        self.assertEqual(erin.get('/account').json()['methods'], {'password': True, 'github': 'alice', 'google': 'erin.work@example.com'})
        # Each provider account now signs in to erin, and cannot be connected to anyone else.
        google, again, _ = self.google_sign_in(person('3003', 'erin.work@example.com'))
        self.assertEqual(google.get('/auth/session').json()['user']['login'], 'erin')
        other = self.sign_up('gina', 'gina@example.com')
        _, stolen, _ = self.google_sign_in(person('3003', 'erin.work@example.com'), browser=other, link=True)
        self.assertEqual(stolen.status_code, 409)
        self.assertIn('already connected to another', stolen.text)
        self.assertEqual(self.browser().get('/auth/google/start?link=true', follow_redirects=False).status_code, 401, 'linking needs a session')

    # ------------------------------------------------------------------ platform pages
    def test_platform_pages_show_only_your_projects(self):
        erin, gina = self.sign_up(), self.sign_up('gina', 'gina@example.com')
        erin.post('/projects', json={'slug': 'erin-app', 'display_name': 'Erin app', 'repository_url': 'https://github.com/acme/a.git', 'branch': 'main'})
        gina.post('/projects', json={'slug': 'gina-app', 'display_name': 'Gina app', 'repository_url': 'https://github.com/acme/b.git', 'branch': 'main'})
        self.assertEqual(erin.post('/projects/erin-app/builds').status_code, 201)
        overview = erin.get('/platform/overview').json()
        self.assertEqual([p['slug'] for p in overview['projects']], ['erin-app'])
        self.assertEqual((overview['projects'][0]['status'], overview['week']['builds']), ('building', 1))
        self.assertEqual([b['project'] for b in erin.get('/platform/builds').json()], ['erin-app'])
        self.assertEqual(gina.get('/platform/builds').json(), [])
        for path in ('/platform/deployments', '/platform/recoveries'):
            self.assertEqual(gina.get(path).json(), [])
        self.assertEqual(erin.get('/platform/health').json()['apps'], [])
        audit = erin.get('/platform/audit').json()
        self.assertEqual({a['project'] for a in audit['projects']}, {'erin-app'})
        self.assertEqual(audit['accounts'], [], 'account events are for platform admins')
        everything = self.client.get('/platform/overview').json()
        self.assertEqual(everything['counts']['projects'], 2, 'the admin key sees every project')
        self.assertEqual(self.client.get('/platform/audit', headers={'X-API-Key': self.tokens['read']}).status_code, 403)


class AccountConfigTests(unittest.TestCase):
    def test_google_and_accounts_configuration_is_validated(self):
        from backend.config import check_accounts, check_google
        check_google(GOOGLE)
        check_google({**GOOGLE, 'allowed_domains': ['example.com']})
        check_accounts({'signup': False, 'admins': ['root']})
        for bad in ({**GOOGLE, 'redirect_uri': 'http://127.0.0.1/auth/github/callback'}, {**GOOGLE, 'client_secret': 'x'},
                    {**GOOGLE, 'allowed_domains': ['Not A Domain']}, {**GOOGLE, 'token_url': 'http://evil.example/token'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_google(bad)
        for bad in ({'signup': 'yes'}, {'admins': ['bad name!']}, {'other': 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_accounts(bad)


if __name__ == '__main__':
    unittest.main()
