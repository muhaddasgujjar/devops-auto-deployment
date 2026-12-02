"""People (GitHub accounts), who is calling, and what they may do on each project."""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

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
    def upsert_github(self, profile):
        """Create or refresh the person for a GitHub profile; GitHub's numeric id is the stable identity."""
        users = self.t('users')
        values = {'login': profile['login'], 'name': (profile.get('name') or None) and str(profile['name'])[:200],
                  'avatar_url': profile.get('avatar_url') if str(profile.get('avatar_url', '')).startswith('https://avatars.githubusercontent.com/') else None,
                  'last_login_at': utcnow()}
        with self.db.engine.begin() as conn:
            # GitHub logins can be renamed and reused. If another account still holds this login here, it is stale:
            # keep its history under a placeholder login so the current owner of the name can sign in.
            conn.execute(users.update().where(func.lower(users.c.login) == profile['login'].lower(), users.c.github_id != int(profile['id']))
                         .values(login=func.concat('renamed-', users.c.github_id)))
            row = conn.execute(insert(users).values(id=str(uuid.uuid4()), github_id=int(profile['id']), **values)
                               .on_conflict_do_update(index_elements=['github_id'], set_=values).returning(*users.c)).mappings().one()
            return dict(row)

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
            return [dict(x) for x in conn.execute(select(users).order_by(func.lower(users.c.login))).mappings()]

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
                raise Conflict(f'{login} has not signed in yet. Ask them to sign in once with GitHub, then add them.')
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
