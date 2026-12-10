"""Sign in with GitHub or Google: OAuth 2.0 authorization-code flow with a one-time state and PKCE (S256).

The provider's access token is used once, to read the profile, and is never stored. A provider account is
identified by the provider's stable id (GitHub's numeric id, Google's `sub`), never by email, so an existing
account is not taken over through a matching address. The same flow, started from the Account page while signed
in, connects the provider to that account instead ("link" mode).
"""
import base64
import hashlib
import hmac
import html
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from backend.accounts import AccountService
from backend.browser import COOKIE, browser_identity
from backend.config import GITHUB_DEFAULTS, GOOGLE_DEFAULTS, LOGIN

STATE_SECONDS = 600
CODE = re.compile(r'^[A-Za-z0-9._~/+-]{1,1000}$')
GOOGLE_AVATAR = re.compile(r'^https://lh[0-9]\.googleusercontent\.com/[A-Za-z0-9._~/=+-]{1,400}$')
NAMES = {'github': 'GitHub', 'google': 'Google'}


def page(title, message, status=200, redirect=None):
    """A minimal same-origin page. A redirect from here is a same-site navigation, so the Strict session cookie is sent."""
    refresh = f'<meta http-equiv="refresh" content="0;url={html.escape(redirect)}">' if redirect else ''
    link = '' if redirect else '<p><a href="/">Back to sign-in</a></p>'
    body = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'{refresh}<title>{html.escape(title)}</title></head><body style="font-family:system-ui,sans-serif;max-width:560px;margin:80px auto;padding:0 20px;color:#263731">'
            f'<h1 style="font-size:20px">{html.escape(title)}</h1><p>{html.escape(message)}</p>{link}</body></html>')
    return HTMLResponse(body, status_code=status)


def github_profile(data, config):
    """(profile, None) or (None, message) from GitHub's /user response."""
    login = data.get('login')
    if not isinstance(data.get('id'), int) or data['id'] <= 0 or not isinstance(login, str) or not LOGIN.match(login):
        return None, 'GitHub returned an unexpected profile. Try again.'
    allowed = config.get('allowed_logins')
    if allowed is not None and login.lower() not in {x.lower() for x in allowed}:
        return None, f'The GitHub account {login} is not allowed to use this Release Lab. Ask an administrator to add it.'
    avatar = data.get('avatar_url')
    return {'provider': 'github', 'id': data['id'], 'login_hint': login, 'display': login,
            'name': str(data['name'])[:200] if data.get('name') else None, 'email': None,
            'avatar_url': avatar if isinstance(avatar, str) and avatar.startswith('https://avatars.githubusercontent.com/') and len(avatar) < 500 else None}, None


def google_profile(data, config):
    """(profile, None) or (None, message) from Google's OpenID Connect userinfo response."""
    sub, email = data.get('sub'), data.get('email')
    if not isinstance(sub, str) or not re.fullmatch(r'[0-9]{1,64}', sub) or not isinstance(email, str) or '@' not in email or len(email) > 254:
        return None, 'Google returned an unexpected profile. Try again.'
    if data.get('email_verified') is not True:
        return None, 'This Google account has no verified email address, so it cannot be used to sign in.'
    domain = email.rsplit('@', 1)[1].lower()
    allowed = config.get('allowed_domains')
    if allowed is not None and domain not in allowed:
        return None, f'Google accounts from {domain} are not allowed to use this Release Lab.'
    picture = data.get('picture')
    return {'provider': 'google', 'id': sub, 'login_hint': email.split('@')[0], 'display': email, 'email': email,
            'name': str(data['name'])[:200] if data.get('name') else None,
            'avatar_url': picture if isinstance(picture, str) and GOOGLE_AVATAR.match(picture) else None}, None


def mount_oauth(app, settings, sessions, user_lookup, transports=None):
    transports = transports or {}
    configs = {}
    if settings.github:
        configs['github'] = {**GITHUB_DEFAULTS, **settings.github}
    if settings.google:
        configs['google'] = {**GOOGLE_DEFAULTS, **settings.google}
    signer = secrets.token_bytes(32)   # per process: a restart simply invalidates sign-ins in progress

    def sign(value):
        return hmac.new(signer, value.encode(), hashlib.sha256).hexdigest()

    def address(request):
        return request.client.host if request.client else 'local'

    @app.get('/auth/providers', include_in_schema=False)
    def providers():
        return {'password': True, 'signup': settings.signup_open, 'github': 'github' in configs, 'google': 'google' in configs}

    def start(provider, request, link):
        config = configs.get(provider)
        if config is None:
            raise HTTPException(404, f'{NAMES[provider]} sign-in is not configured')
        sessions.throttle(address(request))
        linking = ''
        if link:
            # Clicking "Connect" in the portal is a same-site navigation, so the Strict session cookie is present here.
            session, _ = browser_identity(request, sessions, settings, user_lookup=user_lookup)
            if not session.user_id:
                raise HTTPException(403, 'Sign in with a personal account to connect another sign-in method')
            linking = session.user_id
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        value = f'{state}.{verifier}.{int(time.time())}.{linking or "-"}'
        query = {'client_id': config['client_id'], 'redirect_uri': config['redirect_uri'], 'state': state,
                 'code_challenge': challenge, 'code_challenge_method': 'S256'}
        if provider == 'github':
            query.update(scope='read:user', allow_signup='true')
        else:
            query.update(scope='openid email profile', response_type='code', prompt='select_account')
        response = RedirectResponse(config['authorize_url'] + '?' + urlencode(query), status_code=302)
        # Lax: the cookie must come back on the provider's top-level redirect to the callback.
        response.set_cookie(f'release_lab_{provider}_state', value + '.' + sign(value), max_age=STATE_SECONDS, httponly=True,
                            samesite='lax', secure=urlsplit(config['redirect_uri']).scheme == 'https', path=f'/auth/{provider}')
        return response

    async def callback(provider, request, code, state, error):
        config = configs.get(provider)
        if config is None:
            raise HTTPException(404, f'{NAMES[provider]} sign-in is not configured')
        name, cookie = NAMES[provider], f'release_lab_{provider}_state'
        secure = urlsplit(config['redirect_uri']).scheme == 'https'

        def fail(message, status=400):
            response = page('Sign-in did not complete', message, status)
            response.delete_cookie(cookie, path=f'/auth/{provider}')
            return response

        if error:
            return fail(f'{name} sign-in was cancelled or refused. You can try again.')
        parts = (request.cookies.get(cookie) or '').split('.')
        if len(parts) != 5 or not hmac.compare_digest(sign('.'.join(parts[:4])), parts[4]) or not state \
                or not hmac.compare_digest(parts[0], state) or not parts[2].isdigit() or time.time() - int(parts[2]) > STATE_SECONDS:
            return fail('This sign-in link has expired or was not started from this portal. Start again from the sign-in page.')
        if not code or not CODE.match(code):
            return fail(f'{name} did not return a valid sign-in code. Try again.')
        link_user = None if parts[3] == '-' else parts[3]
        form = {'client_id': config['client_id'], 'client_secret': config['client_secret'], 'code': code,
                'redirect_uri': config['redirect_uri'], 'code_verifier': parts[1]}
        if provider == 'google':
            form['grant_type'] = 'authorization_code'
        try:
            async with httpx.AsyncClient(transport=transports.get(provider), timeout=10, trust_env=False, follow_redirects=False) as client:
                exchanged = await client.post(config['token_url'], headers={'Accept': 'application/json'}, data=form)
                token = exchanged.json().get('access_token') if exchanged.status_code == 200 else None
                if not token or not isinstance(token, str):
                    return fail(f'{name} did not confirm this sign-in. Start again from the sign-in page.')
                if provider == 'github':
                    answer = await client.get(config['api_url'].rstrip('/') + '/user', headers={
                        'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
                else:
                    answer = await client.get(config['api_url'], headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
                data = answer.json() if answer.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return fail(f'{name} could not be reached. Try again in a moment.', 502)
        profile, problem = (github_profile if provider == 'github' else google_profile)(data if isinstance(data, dict) else {}, config)
        if problem:
            return fail(problem, 403 if 'not allowed' in problem else 502)
        admins = settings.admin_logins
        # A GitHub login listed under github.admins may claim that username: GitHub vouches for it.
        keep = profile['login_hint'] if provider == 'github' and profile['login_hint'].lower() in \
            {x.lower() for x in (settings.github or {}).get('admins', [])} else None
        may_create = settings.signup_open or (provider == 'github' and config.get('allowed_logins') is not None)
        user, problem = await run_in_threadpool(AccountService(request.app.state.service).sso_sign_in, profile,
                                                link_user_id=link_user, may_create=may_create, reserved=admins, keep=keep,
                                                address=address(request))
        if problem:
            return fail(problem, 409 if link_user else 403)
        if link_user:
            response = page(f'{name} connected', f'{name} is now connected to {user["login"]}. Returning to your account ...',
                            redirect='/#/account')
            response.delete_cookie(cookie, path=f'/auth/{provider}')
            return response
        session_token, _ = sessions.issue('', request.cookies.get(COOKIE), user_id=user['id'])
        response = page('Signed in', f"Signed in as {user['login']}. Opening the portal ...", redirect='/')
        response.set_cookie(COOKIE, session_token, max_age=3600, httponly=True, samesite='strict', secure=secure, path='/')
        response.delete_cookie(cookie, path=f'/auth/{provider}')
        return response

    @app.get('/auth/github/start', include_in_schema=False)
    def github_start(request: Request, link: bool = False):
        return start('github', request, link)

    @app.get('/auth/github/callback', include_in_schema=False)
    async def github_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        return await callback('github', request, code, state, error)

    @app.get('/auth/google/start', include_in_schema=False)
    def google_start(request: Request, link: bool = False):
        return start('google', request, link)

    @app.get('/auth/google/callback', include_in_schema=False)
    async def google_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        return await callback('google', request, code, state, error)
