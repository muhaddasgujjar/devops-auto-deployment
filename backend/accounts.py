"""People (accounts with a password, GitHub and/or Google sign-in), who is calling, and what they may do on each project."""
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.passwords import hash_password, password_problem, verify_password
from backend.projects import ProjectNotFound
from backend.service import Conflict

VIEW, DEVELOP, OWN = 0, 1, 2
MEMBER_LEVEL = {'viewer': VIEW, 'developer': DEVELOP, 'owner': OWN}
# Access keys keep their previous meaning: read views, developer changes and builds, admin also archives and manages members.
KEY_LEVEL = {'read': VIEW, 'developer': DEVELOP, 'admin': OWN}
NEEDED = {'view': VIEW, 'develop': DEVELOP, 'own': OWN}


@dataclass(frozen=True)
class Identity:
    """Who is calling. role is the global role: an access-key role, or 'admin'/'member' for a signed-in person."""
    role: str
    actor: str
    user_id: str | None = None
    login: str | None = None

    @property
    def is_user(self):
        return self.user_id is not None

    @property
    def is_admin(self):
        return self.role == 'admin'


def utcnow():
    return datetime.now(timezone.utc)


class AccountService:
    def __init__(self, service):
        self.db, self.t = service.db, service.t

    # ------------------------------------------------------------------ users
    PUBLIC = ('login', 'name', 'email', 'avatar_url', 'created_at', 'last_login_at', 'disabled_at', 'github_login', 'google_email')

    def event(self, conn, action, *, user=None, login=None, method=None, actor=None, address=None):
        conn.execute(self.t('account_events').insert().values(
            user_id=user['id'] if user else None, login=(login or (user and user['login']) or None) and str(login or user['login'])[:254],
            action=action, method=method, actor=actor and actor[:200], address=address and address[:64]))

    def _free_login(self, conn, wanted, reserved=(), keep=None):
        """A username like wanted that nobody has yet: letters, digits and hyphens, then -2, -3, ... when taken.
        Reserved names (configured admins) are skipped, except keep: a GitHub login GitHub itself vouches for."""
        users = self.t('users')
        base = re.sub(r'-{2,}', '-', re.sub(r'[^A-Za-z0-9-]', '-', wanted or '')).strip('-')[:32].strip('-') or 'user'
        for n in range(1, 200):
            candidate = base if n == 1 else f'{base}-{n}'
            if candidate.lower() in reserved and candidate.lower() != (keep or '').lower():
                continue
            if conn.scalar(select(users.c.id).where(func.lower(users.c.login) == candidate.lower())) is None:
                return candidate
        return f'{base[:20]}-{uuid.uuid4().hex[:8]}'

    def create_password_user(self, login, email, password, name=None, address=None, reserved=(), actor=None):
        """Sign-up (and the operator's create_user command). Raises Conflict when the username or email is taken
        or the username is reserved for a configured admin."""
        users = self.t('users')
        with self.db.engine.begin() as conn:
            if login.lower() in reserved:
                raise Conflict('That username is taken. Choose another.')
            if conn.scalar(select(users.c.id).where(func.lower(users.c.login) == login.lower())) is not None:
                raise Conflict('That username is taken. Choose another.')
            if conn.scalar(select(users.c.id).where(func.lower(users.c.email) == email.lower())) is not None:
                raise Conflict('An account with that email already exists. Sign in instead.')
            try:
                row = conn.execute(users.insert().values(id=str(uuid.uuid4()), login=login, email=email, name=name or None,
                                   password_hash=hash_password(password), password_changed_at=utcnow(), last_login_at=utcnow())
                                   .returning(*users.c)).mappings().one()
            except IntegrityError:
                raise Conflict('That username or email was just taken. Choose another.')
            self.event(conn, 'signed_up', user=row, method='password', address=address, actor=actor)
            return dict(row)

    def password_sign_in(self, identifier, password, address=None):
        """The account for a username or email and password, or None. Every failure takes the same time."""
        users = self.t('users')
        column = users.c.email if '@' in identifier else users.c.login
        with self.db.engine.begin() as conn:
            row = conn.execute(select(users).where(func.lower(column) == identifier.lower())).mappings().first()
            ok = verify_password(password, row['password_hash'] if row else None)
            if not ok or row['disabled_at'] is not None:
                self.event(conn, 'sign_in_failed', user=row, login=None if row else identifier[:254], method='password', address=address)
                return None
            conn.execute(users.update().where(users.c.id == row['id']).values(last_login_at=utcnow()))
            self.event(conn, 'signed_in', user=row, method='password', address=address)
            return dict(row)

    def sso_sign_in(self, profile, *, link_user_id=None, may_create=True, reserved=(), keep=None, address=None):
        """Sign in (or link) with a verified provider profile. Returns (user, None) or (None, message).

        An existing account is never taken over by matching email: connecting a provider to an existing account
        is done while signed in to that account (link_user_id).
        """
        users = self.t('users')
        provider = profile['provider']
        id_column = users.c.github_id if provider == 'github' else users.c.google_sub
        extra = {'github_login': profile['display']} if provider == 'github' else {'google_email': profile['display']}
        with self.db.engine.begin() as conn:
            owner = conn.execute(select(users).where(id_column == profile['id'])).mappings().first()
            name = 'GitHub' if provider == 'github' else 'Google'
            if link_user_id:
                me = conn.execute(select(users).where(users.c.id == link_user_id).with_for_update()).mappings().first()
                if me is None or me['disabled_at'] is not None:
                    return None, 'Your session ended. Sign in again, then connect the account.'
                if owner is not None and owner['id'] != me['id']:
                    return None, f"This {name} account is already connected to another Release Lab account ({owner['login']})."
                if me[id_column.name] is not None and me[id_column.name] != profile['id']:
                    return None, f'A different {name} account is already connected. Disconnect it first.'
                values = {id_column.name: profile['id'], **extra}
                if not me['avatar_url'] and profile.get('avatar_url'):
                    values['avatar_url'] = profile['avatar_url']
                row = conn.execute(users.update().where(users.c.id == me['id']).values(**values).returning(*users.c)).mappings().one()
                self.event(conn, 'method_linked', user=row, method=provider, address=address)
                return dict(row), None
            if owner is not None:
                if owner['disabled_at'] is not None:
                    self.event(conn, 'sign_in_failed', user=owner, method=provider, address=address)
                    return None, 'This account has been disabled. Ask a platform administrator.'
                values = {'last_login_at': utcnow(), **extra}
                if profile.get('avatar_url'):
                    values['avatar_url'] = profile['avatar_url']
                if not owner['name'] and profile.get('name'):
                    values['name'] = profile['name']
                row = conn.execute(users.update().where(users.c.id == owner['id']).values(**values).returning(*users.c)).mappings().one()
                self.event(conn, 'signed_in', user=row, method=provider, address=address)
                return dict(row), None
            if not may_create:
                return None, 'New accounts cannot be created here. Ask an administrator for an account.'
            email = profile.get('email')
            if email and conn.scalar(select(users.c.id).where(func.lower(users.c.email) == email.lower())) is not None:
                return None, (f'An account with {email} already exists. Sign in to it with its password, then connect '
                              f'{name} from your Account page.')
            for _ in range(3):
                try:
                    with conn.begin_nested():
                        row = conn.execute(users.insert().values(
                            id=str(uuid.uuid4()), login=self._free_login(conn, profile['login_hint'], reserved, keep), email=email,
                            name=profile.get('name'), avatar_url=profile.get('avatar_url'), last_login_at=utcnow(),
                            **{id_column.name: profile['id']}, **extra).returning(*users.c)).mappings().one()
                    break
                except IntegrityError:
                    continue
            else:
                return None, 'The account could not be created. Try again.'
            self.event(conn, 'signed_up', user=row, method=provider, address=address)
            return dict(row), None

    def change_password(self, user_id, current, new, address=None):
        users = self.t('users')
        with self.db.engine.begin() as conn:
            me = conn.execute(select(users).where(users.c.id == user_id).with_for_update()).mappings().one()
            had = me['password_hash'] is not None
            if had and not verify_password(current or '', me['password_hash']):
                raise PermissionError('The current password is not correct.')
            problem = password_problem(new, me['login'], me['email'])
            if problem:
                raise ValueError(problem)
            conn.execute(users.update().where(users.c.id == user_id).values(password_hash=hash_password(new), password_changed_at=utcnow()))
            self.event(conn, 'password_changed' if had else 'password_set', user=me, method='password', address=address)
            return {'password': True}

    def unlink(self, user_id, provider, address=None):
        users = self.t('users')
        column = {'github': 'github_id', 'google': 'google_sub'}[provider]
        with self.db.engine.begin() as conn:
            me = conn.execute(select(users).where(users.c.id == user_id).with_for_update()).mappings().one()
            if me[column] is None:
                raise Conflict(f'No {provider} account is connected.')
            others = [m for m in ('password_hash', 'github_id', 'google_sub') if m != column and me[m] is not None]
            if not others:
                raise Conflict('This is your only way to sign in. Set a password or connect another account first.')
            conn.execute(users.update().where(users.c.id == user_id).values(
                **{column: None, 'github_login' if provider == 'github' else 'google_email': None}))
            self.event(conn, 'method_unlinked', user=me, method=provider, address=address)
            return {'unlinked': provider}

    def set_disabled(self, login, disabled, ident):
        users = self.t('users')
        with self.db.engine.begin() as conn:
            row = self.by_login(conn, login)
            if row is None:
                raise Conflict(f'No account named {login}.')
            if ident.user_id == row['id']:
                raise Conflict('You cannot disable your own account.')
            conn.execute(users.update().where(users.c.id == row['id']).values(disabled_at=utcnow() if disabled else None))
            self.event(conn, 'account_disabled' if disabled else 'account_enabled', user=row, actor=ident.actor)
            return {'login': row['login'], 'disabled': disabled}

    def profile(self, user):
        return {**{k: user[k] for k in self.PUBLIC}, 'methods': {
            'password': user['password_hash'] is not None, 'github': user['github_login'] if user['github_id'] is not None else None,
            'google': user['google_email'] if user['google_sub'] is not None else None}}

    def user(self, user_id):
        users = self.t('users')
        with self.db.engine.connect() as conn:
            row = conn.execute(select(users).where(users.c.id == user_id)).mappings().first()
            return dict(row) if row else None

    def by_login(self, conn, login):
        users = self.t('users')
        row = conn.execute(select(users).where(func.lower(users.c.login) == login.lower())).mappings().first()
        return dict(row) if row else None

    def list_users(self):
        users = self.t('users')
        with self.db.engine.connect() as conn:
            return [self.profile(dict(x)) for x in conn.execute(select(users).order_by(func.lower(users.c.login))).mappings()]

    def events(self, limit=100):
        events = self.t('account_events')
        with self.db.engine.connect() as conn:
            return [dict(x) for x in conn.execute(select(events.c.id, events.c.login, events.c.action, events.c.method, events.c.actor,
                                                         events.c.address, events.c.created_at)
                                                  .order_by(events.c.id.desc()).limit(limit)).mappings()]

    # ------------------------------------------------------------------ access
    def level(self, conn, ident, slug):
        """Access level on a project, or None when the caller may not even know it exists."""
        settings = self.t('project_settings')
        if conn.scalar(select(settings.c.slug).where(settings.c.slug == slug)) is None:
            return None
        if not ident.is_user:
            return KEY_LEVEL.get(ident.role, VIEW)   # service keys (builder, deployer, ...) may only view
        if ident.is_admin:
            return OWN
        members = self.t('project_members')
        role = conn.scalar(select(members.c.role).where(members.c.project == slug, members.c.user_id == ident.user_id,
                                                        members.c.removed_at.is_(None)))
        return MEMBER_LEVEL.get(role)

    def require(self, ident, slug, need):
        """Raise 404 for projects the caller cannot see and 403 when they can see it but lack the role."""
        with self.db.engine.connect() as conn:
            level = self.level(conn, ident, slug)
        if level is None:
            raise ProjectNotFound(slug)
        if level < NEEDED[need]:
            raise HTTPException(403, {'view': 'You cannot view this project',
                                      'develop': 'Your project role cannot change, build or deploy this project',
                                      'own': 'Only project owners can do this'}[need])
        return level

    def describe(self, level):
        name = {VIEW: 'viewer', DEVELOP: 'developer', OWN: 'owner'}[level]
        return {'role': name, 'can_develop': level >= DEVELOP, 'can_own': level >= OWN}

    def visible_projects(self, conn, ident):
        """None means every project; otherwise the set of project slugs a signed-in person belongs to."""
        if not ident.is_user or ident.is_admin:
            return None
        members = self.t('project_members')
        return set(conn.scalars(select(members.c.project).where(members.c.user_id == ident.user_id, members.c.removed_at.is_(None))))

    def can_create_projects(self, ident):
        return ident.is_user or ident.role in ('developer', 'admin')

    # ------------------------------------------------------------------ members
    def _settings_version(self, conn, slug):
        return conn.scalar(select(self.t('project_settings').c.version).where(self.t('project_settings').c.slug == slug))

    def add_owner(self, conn, slug, ident):
        """The person who creates a project becomes its owner, in the same transaction as the project."""
        conn.execute(self.t('project_members').insert().values(project=slug, user_id=ident.user_id, role='owner', added_by=ident.actor))

    def members(self, slug):
        members, users = self.t('project_members'), self.t('users')
        with self.db.engine.connect() as conn:
            rows = conn.execute(select(users.c.login, users.c.name, users.c.avatar_url, members.c.role, members.c.added_by, members.c.added_at)
                                .join(users, users.c.id == members.c.user_id)
                                .where(members.c.project == slug, members.c.removed_at.is_(None))
                                .order_by(members.c.role.desc(), func.lower(users.c.login))).mappings()
            order = {'owner': 0, 'developer': 1, 'viewer': 2}
            return sorted((dict(x) for x in rows), key=lambda m: (order[m['role']], m['login'].lower()))

    def _owners(self, conn, slug):
        members = self.t('project_members')
        return conn.scalar(select(func.count()).select_from(members).where(members.c.project == slug, members.c.role == 'owner',
                                                                          members.c.removed_at.is_(None)))

    def set_member(self, slug, login, role, ident, *, adding):
        members = self.t('project_members')
        with self.db.engine.begin() as conn:
            conn.execute(select(self.t('project_settings').c.slug).where(self.t('project_settings').c.slug == slug).with_for_update())
            person = self.by_login(conn, login)
            if person is None:
                raise Conflict(f'No account named {login}. Ask them to create an account (or sign in once with Google or GitHub), then add them.')
            current = conn.execute(select(members).where(members.c.project == slug, members.c.user_id == person['id'])).mappings().first()
            active = current is not None and current['removed_at'] is None
            if adding and active:
                raise Conflict(f"{person['login']} is already a {current['role']} on this project")
            if not adding and not active:
                raise Conflict(f"{person['login']} is not a member of this project")
            if active and current['role'] == 'owner' and role != 'owner' and self._owners(conn, slug) <= 1:
                raise Conflict('A project needs at least one owner. Make someone else an owner first.')
            now = utcnow()
            if current is None:
                conn.execute(members.insert().values(project=slug, user_id=person['id'], role=role, added_by=ident.actor))
            else:
                conn.execute(members.update().where(members.c.project == slug, members.c.user_id == person['id']).values(
                    role=role, updated_at=now, removed_at=None, **({'added_by': ident.actor, 'added_at': now} if not active else {})))
            action = 'member_added' if adding else 'member_role_changed'
            conn.execute(self.t('project_audit').insert().values(project=slug, action=action, version=self._settings_version(conn, slug),
                         actor=ident.actor, data={'login': person['login'], 'role': role, 'previous': current['role'] if active else None}))
            return {'login': person['login'], 'role': role}

    def remove_member(self, slug, login, ident):
        members = self.t('project_members')
        with self.db.engine.begin() as conn:
            conn.execute(select(self.t('project_settings').c.slug).where(self.t('project_settings').c.slug == slug).with_for_update())
            person = self.by_login(conn, login)
            current = person and conn.execute(select(members).where(members.c.project == slug, members.c.user_id == person['id'],
                                                                    members.c.removed_at.is_(None))).mappings().first()
            if not current:
                raise Conflict(f'{login} is not a member of this project')
            if current['role'] == 'owner' and self._owners(conn, slug) <= 1:
                raise Conflict('A project needs at least one owner. Make someone else an owner first.')
            conn.execute(members.update().where(members.c.project == slug, members.c.user_id == person['id']).values(
                removed_at=utcnow(), updated_at=utcnow()))
            conn.execute(self.t('project_audit').insert().values(project=slug, action='member_removed', version=self._settings_version(conn, slug),
                         actor=ident.actor, data={'login': person['login'], 'role': current['role']}))
            return {'login': person['login'], 'removed': True}
