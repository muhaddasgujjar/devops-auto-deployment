"""Repository tokens: a write-only, encrypted credential that lets the build worker clone a private repository.

One current token per project. It is never returned to people, never passed to the app or the image, and only the
builder receives it, in the response to claiming a build that recorded it.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from backend.secrets_store import SecretService, SecretUnreadable
from backend.service import Conflict

PURPOSE = 'repo-token'
NAME = 'REPOSITORY_TOKEN'        # fixed name inside the encryption binding; also what error messages call it
DEFAULT_USERNAME = 'x-access-token'


class RepoTokenNotFound(LookupError):
    pass


def public(row):
    if row is None:
        return {'configured': False}
    return {'configured': True, 'username': row['username'], 'updated_by': row['created_by'], 'updated_at': row['created_at']}


class RepoTokenService(SecretService):
    """Reuses the secrets key and project locking; stores rows in project_repo_tokens with their own binding."""

    def _token(self, conn, slug):
        table = self.t('project_repo_tokens')
        row = conn.execute(select(table).where(table.c.project == slug, table.c.replaced_at.is_(None))).mappings().first()
        return dict(row) if row else None

    def current_id(self, conn, slug):
        row = self._token(conn, slug)
        return row['id'] if row else None

    def get(self, slug):
        with self.db.engine.connect() as conn:
            self._project(conn, slug)
            return public(self._token(conn, slug))

    def put(self, slug, token, username, actor):
        box = self._require_box()
        table = self.t('project_repo_tokens')
        with self.db.engine.begin() as conn:
            project = self._project(conn, slug, lock=True)
            if project['state'] != 'active':
                raise Conflict('Archived projects cannot be changed')
            existing, now, row_id = self._token(conn, slug), datetime.now(timezone.utc), str(uuid.uuid4())
            if existing:
                conn.execute(table.update().where(table.c.id == existing['id']).values(replaced_at=now, replaced_by=actor))
            key_id, nonce, ciphertext = box.seal(row_id, slug, NAME, token, PURPOSE)
            conn.execute(table.insert().values(id=row_id, project=slug, username=username or DEFAULT_USERNAME, key_id=key_id,
                                               nonce=nonce, ciphertext=ciphertext, created_by=actor, created_at=now))
            self._audit(conn, slug, 'repo_token_set', project['version'], actor, NAME)
            return {**public(self._token(conn, slug)), 'replaced': bool(existing)}

    def remove(self, slug, actor):
        table = self.t('project_repo_tokens')
        with self.db.engine.begin() as conn:
            project = self._project(conn, slug, lock=True)
            if project['state'] != 'active':
                raise Conflict('Archived projects cannot be changed')
            existing = self._token(conn, slug)
            if not existing:
                raise RepoTokenNotFound(slug)
            conn.execute(table.update().where(table.c.id == existing['id'])
                         .values(replaced_at=datetime.now(timezone.utc), replaced_by=actor))
            self._audit(conn, slug, 'repo_token_removed', project['version'], actor, NAME)
            return {'configured': False, 'removed': True}

    # ------------------------------------------------------------------ builder service
    def reveal_token(self, conn, row_id):
        """(username, token) for the version a build recorded. Only called while handing a claimed build to the builder."""
        box = self._require_box()
        table = self.t('project_repo_tokens')
        row = conn.execute(select(table).where(table.c.id == row_id)).mappings().first()
        if row is None:
            raise SecretUnreadable('The repository token recorded for this build no longer exists')
        return row['username'], box.open({**dict(row), 'name': NAME}, PURPOSE)
