import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_keys: dict[str, str]
    callback_secret: str
    project: str = 'release-demo'
    environment: str = 'dev'
    job: str = 'release-merged'
    stale_seconds: int = 300
    max_body_bytes: int = 1_048_576
    # Optional GitHub sign-in: see check_github() for the accepted keys.
    github: dict | None = None
    # Optional project secrets encryption keys: see backend.secrets_store.check_config().
    secrets: dict | None = None
    # Optional Google sign-in: see check_google().
    google: dict | None = None
    # Accounts: {"signup": true|false, "admins": [usernames]}. See check_accounts().
    accounts: dict | None = None

    def __post_init__(self):
        if not self.database_url.startswith('postgresql+psycopg://'):
            raise ValueError('A PostgreSQL psycopg URL is required')
        if not self.api_keys or any(not re.fullmatch(r'[a-f0-9]{64}', key) or
                                    role not in {'read', 'developer', 'admin', 'recovery', 'notifier', 'builder', 'deployer'} for key, role in self.api_keys.items()):
            raise ValueError('Configure hashed API keys and read/developer/admin roles')
        if len(self.callback_secret) < 32:
            raise ValueError('A separate callback secret of at least 32 characters is required')
        if self.github is not None:
            check_github(self.github)
        if self.secrets is not None:
            from backend.secrets_store import check_config
            check_config(self.secrets)
        if self.google is not None:
            check_google(self.google)
        if self.accounts is not None:
            check_accounts(self.accounts)

    @property
    def signup_open(self):
        return bool((self.accounts or {}).get('signup', True))

    @property
    def admin_logins(self):
        """Usernames with platform admin rights: accounts.admins plus the older github.admins."""
        return {x.lower() for x in (self.accounts or {}).get('admins', []) + (self.github or {}).get('admins', [])}


LOGIN = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$')
GITHUB_DEFAULTS = {'authorize_url': 'https://github.com/login/oauth/authorize',
                   'token_url': 'https://github.com/login/oauth/access_token', 'api_url': 'https://api.github.com'}
GOOGLE_DEFAULTS = {'authorize_url': 'https://accounts.google.com/o/oauth2/v2/auth',
                   'token_url': 'https://oauth2.googleapis.com/token', 'api_url': 'https://openidconnect.googleapis.com/v1/userinfo'}
DOMAIN = re.compile(r'^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


def _safe_endpoint(url):
    """GitHub endpoints must be https, except a loopback stand-in used for tests."""
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    local = parts.scheme == 'http' and parts.hostname in ('127.0.0.1', 'localhost')
    return (parts.scheme == 'https' or local) and parts.hostname and not parts.username and not parts.query and not parts.fragment


def _check_client(name, block, defaults, extra):
    allowed = {'client_id', 'client_secret', 'redirect_uri', *extra, *defaults}
    if not isinstance(block, dict) or set(block) - allowed or not {'client_id', 'client_secret', 'redirect_uri'} <= set(block):
        raise ValueError(f'{name} needs client_id, client_secret and redirect_uri (optional: {", ".join(sorted(extra))})')
    if not isinstance(block['client_id'], str) or not re.fullmatch(r'[A-Za-z0-9._-]{8,200}', block['client_id']) \
            or not isinstance(block['client_secret'], str) or len(block['client_secret']) < 20:
        raise ValueError(f'{name} client_id or client_secret is not valid')
    if not _safe_endpoint(block['redirect_uri']) or not block['redirect_uri'].endswith(f'/auth/{name}/callback'):
        raise ValueError(f'{name} redirect_uri must be https (or a loopback http origin) ending in /auth/{name}/callback')
    for key in defaults:
        if key in block and not _safe_endpoint(block[key]):
            raise ValueError(f'{name} {key} must be https')


def check_github(github):
    """client_id, client_secret, redirect_uri; optional allowed_logins (non-empty: only these GitHub logins may use GitHub
    sign-in), admins (platform admin usernames; a subset of allowed_logins when that is set) and endpoint overrides."""
    _check_client('github', github, GITHUB_DEFAULTS, {'allowed_logins', 'admins'})
    logins, admins = github.get('allowed_logins'), github.get('admins', [])
    if logins is not None and (not isinstance(logins, list) or not logins):
        raise ValueError('github allowed_logins must list GitHub logins')
    if not isinstance(admins, list) or not all(isinstance(x, str) and LOGIN.match(x) for x in (logins or []) + admins):
        raise ValueError('github allowed_logins must list GitHub logins')
    if logins is not None and not {a.lower() for a in admins} <= {x.lower() for x in logins}:
        raise ValueError('github admins must also be in allowed_logins')


def check_google(google):
    """client_id, client_secret, redirect_uri; optional allowed_domains (only Google accounts with these email domains)."""
    _check_client('google', google, GOOGLE_DEFAULTS, {'allowed_domains'})
    domains = google.get('allowed_domains')
    if domains is not None and (not isinstance(domains, list) or not domains or
                                not all(isinstance(d, str) and DOMAIN.match(d) for d in domains)):
        raise ValueError('google allowed_domains must list lower-case email domains such as example.com')


def check_accounts(accounts):
    """signup (bool, default true): anyone may create an account. admins: usernames with platform admin rights."""
    if not isinstance(accounts, dict) or set(accounts) - {'signup', 'admins'}:
        raise ValueError('accounts accepts only signup and admins')
    if not isinstance(accounts.get('signup', True), bool):
        raise ValueError('accounts signup must be true or false')
    admins = accounts.get('admins', [])
    if not isinstance(admins, list) or not all(isinstance(x, str) and LOGIN.match(x) for x in admins):
        raise ValueError('accounts admins must list usernames')


def load_settings():
    path = os.environ.get('RELEASE_CONFIG_FILE')
    if not path:
        raise RuntimeError('Set RELEASE_CONFIG_FILE to a protected configuration file')
    return Settings(**json.loads(Path(path).read_text()))
