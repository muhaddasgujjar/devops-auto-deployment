"""Project secrets: AES-256-GCM encrypted at rest, write-only through the API, decrypted only for the deployer.

Every value is a new, immutable row. Setting a secret again or removing it only marks the old row as replaced, so a
deployment can record exactly which secret versions it used and a rollback can restore them.
"""
import base64
import os
import re
import uuid
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select

from backend.projects import ProjectNotFound
from backend.service import Conflict

KEY_ID = re.compile(r'^[a-z0-9-]{1,32}$')
MAX_SECRETS = 50


class SecretsUnavailable(RuntimeError):
    """The platform has no encryption key configured, so secrets cannot be stored or read."""


class SecretNotFound(LookupError):
    pass


class SecretUnreadable(ValueError):
    """A stored secret cannot be decrypted with the configured keys (the key was removed or the row was altered)."""


def check_config(config):
    """{'active': '<key id>', 'keys': {'<key id>': '<base64 of 32 random bytes>'}}. Old keys stay listed to read old values."""
    if not isinstance(config, dict) or set(config) != {'active', 'keys'} or not isinstance(config['keys'], dict) or not config['keys']:
        raise ValueError("secrets needs 'active' and a non-empty 'keys' map")
    for key_id, encoded in config['keys'].items():
        if not KEY_ID.match(key_id):
            raise ValueError('secrets key ids use a-z, 0-9 and - (at most 32 characters)')
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise ValueError(f'secrets key {key_id!r} is not base64') from None
        if len(raw) != 32:
            raise ValueError(f'secrets key {key_id!r} must be 32 random bytes (base64)')
    if config['active'] not in config['keys']:
        raise ValueError('secrets active key must be one of the listed keys')


def new_key():
    return base64.b64encode(os.urandom(32)).decode()


class SecretBox:
    def __init__(self, config):
        check_config(config)
        self.active = config['active']
        self.keys = {key_id: AESGCM(base64.b64decode(encoded)) for key_id, encoded in config['keys'].items()}

    @staticmethod
    def _aad(row_id, project, name, purpose='secret'):
        # Binds each ciphertext to its purpose, row, project and name: a value copied into another row, project or table
        # (an app secret into the repository-token table, or back) will not decrypt.
        return f'release-lab/{purpose}/v1\0{row_id}\0{project}\0{name}'.encode()

    def seal(self, row_id, project, name, value, purpose='secret'):
        nonce = os.urandom(12)
        return self.active, nonce, self.keys[self.active].encrypt(nonce, value.encode(), self._aad(row_id, project, name, purpose))

    def open(self, row, purpose='secret'):
        key = self.keys.get(row['key_id'])
        if key is None:
            raise SecretUnreadable(f"Secret {row['name']} was encrypted with key {row['key_id']!r}, which is no longer configured")
        try:
            return key.decrypt(bytes(row['nonce']), bytes(row['ciphertext']), self._aad(row['id'], row['project'], row['name'], purpose)).decode()
        except InvalidTag:
            raise SecretUnreadable(f"Secret {row['name']} could not be decrypted; it was altered or the key is wrong") from None


def public(row):
    return {'name': row['name'], 'updated_by': row['created_by'], 'updated_at': row['created_at']}


class SecretService:
    def __init__(self, service):
        self.db, self.t = service.db, service.t
        config = getattr(service.settings, 'secrets', None)
        self.box = SecretBox(config) if config else None

    def _require_box(self):
        if self.box is None:
            raise SecretsUnavailable('Secrets are not enabled on this platform: the operator has not configured an encryption key')
        return self.box

    def _project(self, conn, slug, lock=False):
        table = self.t('project_settings')
        query = select(table).where(table.c.slug == slug)
        row = conn.execute(query.with_for_update() if lock else query).mappings().first()
        if row is None:
            raise ProjectNotFound(slug)
        return row

    def _current(self, conn, slug, name=None):
        table = self.t('project_secrets')
        query = select(table).where(table.c.project == slug, table.c.replaced_at.is_(None)).order_by(table.c.name)
        if name is not None:
            query = query.where(table.c.name == name)
        return [dict(x) for x in conn.execute(query).mappings()]

    def current_ids(self, conn, slug):
        """{name: secret version id} for the values a new deployment will use."""
        return {row['name']: row['id'] for row in self._current(conn, slug)}

    def names(self, conn, slug):
        return set(self.current_ids(conn, slug))

    def _audit(self, conn, slug, action, version, actor, name):
        conn.execute(self.t('project_audit').insert().values(project=slug, action=action, version=version, actor=actor,
                                                             data={'name': name}))

    # ------------------------------------------------------------------ people
    def list(self, slug):
        with self.db.engine.connect() as conn:
            self._project(conn, slug)
            return [public(x) for x in self._current(conn, slug)]

    def put(self, slug, name, value, actor):
        box = self._require_box()
        table = self.t('project_secrets')
        with self.db.engine.begin() as conn:
            # Locking the project serialises secret changes with settings changes, which check names against each other.
            project = self._project(conn, slug, lock=True)
            if project['state'] != 'active':
                raise Conflict('Archived projects cannot be changed')
            if name in (project['env'] or {}):
                raise Conflict(f'{name} is already a plain environment variable of this project; remove it there first')
            existing = self._current(conn, slug, name)
            if not existing and len(self.names(conn, slug)) >= MAX_SECRETS:
                raise Conflict(f'A project can have at most {MAX_SECRETS} secrets')
            now, row_id = datetime.now(timezone.utc), str(uuid.uuid4())
            if existing:
                conn.execute(table.update().where(table.c.id == existing[0]['id']).values(replaced_at=now, replaced_by=actor))
            key_id, nonce, ciphertext = box.seal(row_id, slug, name, value)
            conn.execute(table.insert().values(id=row_id, project=slug, name=name, key_id=key_id, nonce=nonce, ciphertext=ciphertext,
                                               created_by=actor, created_at=now))
            self._audit(conn, slug, 'secret_changed' if existing else 'secret_added', project['version'], actor, name)
            return {**public(self._current(conn, slug, name)[0]), 'replaced': bool(existing)}

    def remove(self, slug, name, actor):
        table = self.t('project_secrets')
        with self.db.engine.begin() as conn:
            project = self._project(conn, slug, lock=True)
            if project['state'] != 'active':
                raise Conflict('Archived projects cannot be changed')
            existing = self._current(conn, slug, name)
            if not existing:
                raise SecretNotFound(name)
            conn.execute(table.update().where(table.c.id == existing[0]['id'])
                         .values(replaced_at=datetime.now(timezone.utc), replaced_by=actor))
            self._audit(conn, slug, 'secret_removed', project['version'], actor, name)
            return {'name': name, 'removed': True}

    # ------------------------------------------------------------------ deployer service
    def reveal(self, conn, ids):
        """{name: id} -> {name: plaintext}. Only called while handing a claimed deployment to the deployer."""
        if not ids:
            return {}
        box = self._require_box()
        table = self.t('project_secrets')
        rows = {x['id']: dict(x) for x in conn.execute(select(table).where(table.c.id.in_(list(ids.values())))).mappings()}
        values = {}
        for name, row_id in ids.items():
            row = rows.get(row_id)
            if row is None or row['name'] != name:
                raise SecretUnreadable(f'Secret {name} recorded for this deployment no longer exists')
            values[name] = box.open(row)
        return values
