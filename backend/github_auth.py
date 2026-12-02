"""Sign in with GitHub (OAuth web flow with state and PKCE). Only allowlisted logins get a session.

GitHub's access token is used once to read the public profile and is never stored.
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
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from backend.accounts import AccountService
from backend.browser import COOKIE
from backend.config import GITHUB_DEFAULTS, LOGIN

STATE_COOKIE = 'release_lab_github_state'
STATE_SECONDS = 600


def page(title, message, status=200, redirect=None):
    """A minimal same-origin page. A redirect from here is a same-site navigation, so the Strict session cookie is sent."""
    refresh = f'<meta http-equiv="refresh" content="0;url={html.escape(redirect)}">' if redirect else ''
    link = '' if redirect else '<p><a href="/">Back to sign-in</a></p>'
    body = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'{refresh}<title>{html.escape(title)}</title></head><body style="font-family:system-ui,sans-serif;max-width:560px;margin:80px auto;padding:0 20px;color:#263731">'
            f'<h1 style="font-size:20px">{html.escape(title)}</h1><p>{html.escape(message)}</p>{link}</body></html>')
    return HTMLResponse(body, status_code=status)


def mount_github(app, settings, sessions, transport=None):
    github = {**GITHUB_DEFAULTS, **settings.github} if settings.github else None
    allowed = {x.lower() for x in github['allowed_logins']} if github else set()
    secure = bool(github) and urlsplit(github['redirect_uri']).scheme == 'https'
    signer = secrets.token_bytes(32)   # per process: a restart simply invalidates sign-ins in progress

    def sign(value):
        return hmac.new(signer, value.encode(), hashlib.sha256).hexdigest()

    @app.get('/auth/providers', include_in_schema=False)
    def providers():
        return {'github': bool(github)}

    if not github:
        return

    @app.get('/auth/github/start', include_in_schema=False)
    def start(request: Request):
        sessions.throttle(request.client.host if request.client else 'local')
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        value = f'{state}.{verifier}.{int(time.time())}'
        query = urlencode({'client_id': github['client_id'], 'redirect_uri': github['redirect_uri'], 'scope': 'read:user',
                           'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256', 'allow_signup': 'false'})
        response = RedirectResponse(github['authorize_url'] + '?' + query, status_code=302)
        # Lax: the cookie must come back on GitHub's top-level redirect to the callback.
        response.set_cookie(STATE_COOKIE, value + '.' + sign(value), max_age=STATE_SECONDS, httponly=True,
                            samesite='lax', secure=secure, path='/auth/github')
        return response

    @app.get('/auth/github/callback', include_in_schema=False)
    async def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        def fail(message, status=400):
            response = page('Sign-in did not complete', message, status)
            response.delete_cookie(STATE_COOKIE, path='/auth/github')
            return response

        if error:
            return fail('GitHub sign-in was cancelled or refused. You can try again.')
        parts = (request.cookies.get(STATE_COOKIE) or '').split('.')
        if len(parts) != 4 or not hmac.compare_digest(sign('.'.join(parts[:3])), parts[3]) or not state \
                or not hmac.compare_digest(parts[0], state) or not parts[2].isdigit() or time.time() - int(parts[2]) > STATE_SECONDS:
            return fail('This sign-in link has expired or was not started from this portal. Start again from the sign-in page.')
        if not code or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', code):
            return fail('GitHub did not return a valid sign-in code. Try again.')
        try:
            async with httpx.AsyncClient(transport=transport, timeout=10, trust_env=False, follow_redirects=False) as client:
                exchanged = await client.post(github['token_url'], headers={'Accept': 'application/json'}, data={
                    'client_id': github['client_id'], 'client_secret': github['client_secret'], 'code': code,
                    'redirect_uri': github['redirect_uri'], 'code_verifier': parts[1]})
                token = exchanged.json().get('access_token') if exchanged.status_code == 200 else None
                if not token:
                    return fail('GitHub did not confirm this sign-in. Start again from the sign-in page.')
                response = await client.get(github['api_url'].rstrip('/') + '/user', headers={
                    'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
                profile = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return fail('GitHub could not be reached. Try again in a moment.', 502)
        login = profile.get('login')
        if not isinstance(profile.get('id'), int) or not isinstance(login, str) or not LOGIN.match(login):
            return fail('GitHub returned an unexpected profile. Try again.', 502)
        if login.lower() not in allowed:
            return fail(f'The GitHub account {login} is not allowed to use this Release Lab. Ask an administrator to add it.', 403)
        user = await run_in_threadpool(AccountService(request.app.state.service).upsert_github, profile)
        session_token, _ = sessions.issue('', request.cookies.get(COOKIE), user_id=user['id'])
        response = page('Signed in', f"Signed in as {user['login']}. Opening the portal ...", redirect='/')
        response.set_cookie(COOKIE, session_token, max_age=3600, httponly=True, samesite='strict', secure=secure, path='/')
        response.delete_cookie(STATE_COOKIE, path='/auth/github')
        return response
