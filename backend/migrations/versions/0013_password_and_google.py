"""Accounts beyond GitHub: username + password, Google sign-in, linked sign-in methods, and an account event log.

A person is now one account with a platform username (users.login) and any mix of sign-in methods: a password,
a linked GitHub account and a linked Google account. At least one method must remain.
"""
from alembic import op

revision = '0013_password_and_google'
down_revision = '0012_auto_deploy'
branch_labels = depends_on = None


def upgrade():
    for statement in [
        '''ALTER TABLE users ALTER COLUMN github_id DROP NOT NULL''',
        '''ALTER TABLE users ADD COLUMN email text CHECK(email IS NULL OR (length(email) <= 254 AND email ~ '^[^@\\s]+@[^@\\s]+$'))''',
        '''CREATE UNIQUE INDEX users_email_key ON users (lower(email)) WHERE email IS NOT NULL''',
        # scrypt$<log2 n>$<r>$<p>$<salt>$<hash>; never returned by any route.
        '''ALTER TABLE users ADD COLUMN password_hash text CHECK(password_hash IS NULL OR password_hash ~ '^scrypt\\$[0-9]+\\$[0-9]+\\$[0-9]+\\$[A-Za-z0-9_-]+\\$[A-Za-z0-9_-]+$')''',
        '''ALTER TABLE users ADD COLUMN password_changed_at timestamptz''',
        '''ALTER TABLE users ADD COLUMN github_login text CHECK(github_login IS NULL OR github_login ~ '^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$')''',
        '''ALTER TABLE users ADD COLUMN google_sub text UNIQUE CHECK(google_sub IS NULL OR google_sub ~ '^[0-9]{1,64}$')''',
        '''ALTER TABLE users ADD COLUMN google_email text CHECK(google_email IS NULL OR length(google_email) <= 254)''',
        '''ALTER TABLE users ADD COLUMN disabled_at timestamptz''',
        '''UPDATE users SET github_login = login''',
        '''ALTER TABLE users DROP CONSTRAINT users_avatar_url_check''',
        r'''ALTER TABLE users ADD CONSTRAINT users_avatar_url_check CHECK(avatar_url IS NULL OR avatar_url ~ '^https://(avatars\.githubusercontent\.com|lh[0-9]\.googleusercontent\.com)/')''',
        '''ALTER TABLE users ADD CONSTRAINT users_sign_in_method CHECK(github_id IS NOT NULL OR google_sub IS NOT NULL OR password_hash IS NOT NULL)''',
        '''CREATE TABLE account_events (
          id bigserial PRIMARY KEY,
          user_id text REFERENCES users(id),
          login text CHECK(length(login) <= 254),
          action text NOT NULL CHECK(action IN ('signed_up','signed_in','sign_in_failed','signed_out','password_set','password_changed',
                                                'method_linked','method_unlinked','account_disabled','account_enabled')),
          method text CHECK(method IN ('password','github','google','access_key')),
          actor text CHECK(length(actor) <= 200),
          address text CHECK(length(address) <= 64),
          created_at timestamptz NOT NULL DEFAULT now())''',
        '''CREATE INDEX account_events_recent ON account_events (created_at DESC)''',
    ]:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into an empty database')
