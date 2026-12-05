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


LOGIN = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$')
GITHUB_DEFAULTS = {'authorize_url': 'https://github.com/login/oauth/authorize',
                   'token_url': 'https://github.com/login/oauth/access_token', 'api_url': 'https://api.github.com'}


def _safe_endpoint(url):
    """GitHub endpoints must be https, except a loopback stand-in used for tests."""
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    local = parts.scheme == 'http' and parts.hostname in ('127.0.0.1', 'localhost')
    return (parts.scheme == 'https' or local) and parts.hostname and not parts.username and not parts.query and not parts.fragment


def check_github(github):
    """client_id, client_secret, redirect_uri, allowed_logins (non-empty), admins (subset); optional endpoint overrides."""
    allowed = {'client_id', 'client_secret', 'redirect_uri', 'allowed_logins', 'admins', *GITHUB_DEFAULTS}
    if set(github) - allowed or not {'client_id', 'client_secret', 'redirect_uri', 'allowed_logins'} <= set(github):
        raise ValueError('github needs client_id, client_secret, redirect_uri and allowed_logins (optional: admins)')
    if not re.fullmatch(r'[A-Za-z0-9._-]{8,100}', github['client_id']) or len(github['client_secret']) < 20:
        raise ValueError('github client_id or client_secret is not valid')
    if not _safe_endpoint(github['redirect_uri']) or not github['redirect_uri'].endswith('/auth/github/callback'):
        raise ValueError('github redirect_uri must be https (or a loopback http origin) ending in /auth/github/callback')
    logins, admins = github['allowed_logins'], github.get('admins', [])
    if not isinstance(logins, list) or not logins or not all(isinstance(x, str) and LOGIN.match(x) for x in logins + list(admins)):
        raise ValueError('github allowed_logins must list GitHub logins')
    if not {a.lower() for a in admins} <= {x.lower() for x in logins}:
        raise ValueError('github admins must also be in allowed_logins')
    for key in GITHUB_DEFAULTS:
        if key in github and not _safe_endpoint(github[key]):
            raise ValueError(f'github {key} must be https')


def load_settings():
    path = os.environ.get('RELEASE_CONFIG_FILE')
    if not path:
        raise RuntimeError('Set RELEASE_CONFIG_FILE to a protected configuration file')
    return Settings(**json.loads(Path(path).read_text()))
