import hashlib
import hmac
import json
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from backend.config import load_settings
from backend.contracts import (CallbackRequest, ImportRequest, HealthWindow, RecoveryEvent, MonitoringTick, DeliveryResult,
                               ProjectArchive, ProjectCreate, ProjectSlug, ProjectUpdate, BuildEvent, DeployEvent, DeployRequest, GitHubLogin, MemberAdd, MemberUpdate,
                               SecretName, SecretSet, RepoTokenSet, WatchClaim, WatchReport, check_secret_name,
                               SignUp, PasswordSignIn, PasswordChange)
from backend.db import Database
from backend.imports import negative_gate, normalize
from backend.service import Conflict, StateService
from backend.browser import browser_identity, key_role, mount_browser
from backend.projects import ProjectNotFound, ProjectService
from backend.builds import BuildNotFound, BuildService
from backend.deployments import DeploymentNotFound, DeploymentService
from backend.accounts import AccountService, Identity
from backend.secrets_store import SecretNotFound, SecretService, SecretsUnavailable
from backend.repo_tokens import RepoTokenNotFound, RepoTokenService
from backend.auto_deploy import WatchService
from backend.oauth import mount_oauth
from backend.browser import COOKIE, same_origin
from backend.platform_views import PlatformService


def content_hash(payload):
    # Optimistic version is transport control, not the identity of a source event.
    content = {key: value for key, value in payload.items() if key != 'expected_version'}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def create_app(settings=None, github_transport=None, google_transport=None):
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app):
        db = Database(settings.database_url)
        app.state.service = StateService(db, settings)
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title='Release Lab State API', version='0.1.0', lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    key_header = APIKeyHeader(name='X-API-Key', auto_error=False)
    admins = settings.admin_logins
    github_allowed = (settings.github or {}).get('allowed_logins')
    github_allowed = {x.lower() for x in github_allowed} if github_allowed is not None else None

    def user_lookup(user_id):
        """Checked on every request: a person keeps access only while their account exists and is not disabled.
        An account that can only sign in with GitHub also loses access when its login leaves github.allowed_logins."""
        user = AccountService(app.state.service).user(user_id)
        if not user or user['disabled_at'] is not None:
            return None
        github_only = user['github_id'] is not None and user['password_hash'] is None and user['google_sub'] is None
        if github_only and github_allowed is not None and (user['github_login'] or '').lower() not in github_allowed:
            return None
        return {'user': user, 'role': 'admin' if user['login'].lower() in admins else 'member'}

    sessions = mount_browser(app, settings, user_lookup)

    def identify(request: Request, token=Depends(key_header)):
        if token is not None:
            if not token or len(token) > 1024:
                raise HTTPException(401, 'API key required')
            digest = hashlib.sha256(token.encode()).hexdigest()
            role = key_role(settings, digest)
            if role is None:
                raise HTTPException(401, 'Invalid API key')
            return Identity(role, 'api:' + role + ':' + digest[:12])
        session, role = browser_identity(request, sessions, settings, user_lookup=user_lookup,
                                         mutation=request.method not in ('GET', 'HEAD', 'OPTIONS'))
        if role is None:
            raise HTTPException(401, 'Your access is no longer available')
        if session.user_id:
            user = request.state.person['user']
            return Identity(role, 'user:' + user['login'], session.user_id, user['login'])
        return Identity(role, 'browser:' + role + ':' + session.key_hash[:12])

    def authorize(*allowed, full=False):
        def dependency(ident=Depends(identify)):
            if ident.role not in allowed:
                raise HTTPException(403, 'Role cannot perform this action')
            return ident if full else ident.actor
        return dependency

    read = authorize('read', 'developer', 'admin', 'recovery', 'notifier', 'builder', 'deployer', 'member')
    # Project routes: anyone who may read gets an Identity; the project role decides the rest.
    person = authorize('read', 'developer', 'admin', 'recovery', 'notifier', 'builder', 'deployer', 'member', full=True)
    write = authorize('developer', 'admin')
    admin = authorize('admin')
    recover = authorize('admin', 'recovery')
    notify = authorize('admin', 'notifier')
    builder = authorize('builder')
    deployer = authorize('deployer')

    mount_oauth(app, settings, sessions, user_lookup, {'github': github_transport, 'google': google_transport})

    # ---------------------------------------------------------------- accounts: username + password
    def client_address(request):
        return request.client.host if request.client else 'local'

    def start_session(request, user):
        token, csrf = sessions.issue('', request.cookies.get(COOKIE), user_id=user['id'])
        response = JSONResponse({'role': 'admin' if user['login'].lower() in admins else 'member', 'csrf_token': csrf,
                                 'user': {'login': user['login'], 'name': user['name'], 'avatar_url': user['avatar_url'],
                                          'admin': user['login'].lower() in admins}})
        response.set_cookie(COOKIE, token, max_age=3600, httponly=True, samesite='strict', secure=request.url.scheme == 'https', path='/')
        return response

    async def small_json(request):
        same_origin(request)
        sessions.throttle(client_address(request))
        if request.headers.get('content-type', '').split(';')[0] != 'application/json':
            raise HTTPException(415, 'Send the form as JSON')
        raw = await body(request)
        if len(raw) > 4096:
            raise HTTPException(413, 'Request is too large')
        return raw

    @app.post('/auth/signup', include_in_schema=False)
    async def sign_up(request: Request):
        raw = await small_json(request)
        if not settings.signup_open:
            raise HTTPException(403, 'Sign-up is closed on this Release Lab. Ask an administrator for an account.')
        form = parse(raw, SignUp)
        user = await run_in_threadpool(accounts(request).create_password_user, form.username, form.email, form.password, form.name,
                                       client_address(request), admins)
        return start_session(request, user)

    @app.post('/auth/login', include_in_schema=False)
    async def password_login(request: Request):
        raw = await small_json(request)
        try:
            form = PasswordSignIn.model_validate_json(raw)
        except (ValidationError, ValueError):
            raise HTTPException(422, 'Enter your username (or email) and password')
        user = await run_in_threadpool(accounts(request).password_sign_in, form.login.strip(), form.password, client_address(request))
        if user is None:
            raise HTTPException(401, 'That username or password is not correct')
        return start_session(request, user)

    def me(request, ident):
        if not ident.is_user:
            raise HTTPException(403, 'Access-key sessions have no personal account')
        return request.state.person['user']

    @app.get('/account')
    def account(request: Request, ident=Depends(person)):
        user = me(request, ident)
        return {**accounts(request).profile(user), 'admin': ident.is_admin,
                'providers': {'github': bool(settings.github), 'google': bool(settings.google)}}

    @app.post('/account/password')
    async def account_password(request: Request, ident=Depends(person)):
        user = me(request, ident)
        form = parse(await body(request), PasswordChange)
        try:
            return await run_in_threadpool(accounts(request).change_password, user['id'], form.current_password, form.new_password,
                                           client_address(request))
        except PermissionError as error:
            raise HTTPException(422, [{'field': 'current_password', 'message': str(error)}])
        except ValueError as error:
            if isinstance(error, Conflict):
                raise
            raise HTTPException(422, [{'field': 'new_password', 'message': str(error)}])

    @app.post('/account/{provider}/unlink')
    def account_unlink(request: Request, provider: str = Path(pattern='^(github|google)$'), ident=Depends(person)):
        return accounts(request).unlink(me(request, ident)['id'], provider, client_address(request))

    from backend.monitoring import MonitoringService

    @app.get('/monitoring', dependencies=[Depends(read)])
    def monitoring(request: Request):
        return MonitoringService(request.app.state.service).snapshot()

    @app.post('/monitoring/tick')
    async def monitoring_tick(request: Request, actor=Depends(notify)):
        try:
            return await run_in_threadpool(MonitoringService(request.app.state.service).tick,
                parse(await body(request), MonitoringTick), actor)
        except ValueError as error:
            if isinstance(error, Conflict): raise
            raise HTTPException(422, str(error))

    @app.post('/notifications/claim')
    def notification_claim(request: Request, actor=Depends(notify)):
        return MonitoringService(request.app.state.service).claim(actor)

    @app.post('/notifications/{notification_id}/result')
    async def notification_result(notification_id: str, request: Request, actor=Depends(notify)):
        try:
            return await run_in_threadpool(MonitoringService(request.app.state.service).finish,
                notification_id, parse(await body(request), DeliveryResult), actor)
        except ValueError as error:
            if isinstance(error, Conflict): raise
            raise HTTPException(422, str(error))

    from backend.recovery import RecoveryService, InvalidRecovery
    from backend.recovery_policy import POLICY

    @app.exception_handler(InvalidRecovery)
    async def invalid_recovery(request, exc):
        return JSONResponse(status_code=422, content={'detail': str(exc)})

    @app.get('/recoveries', dependencies=[Depends(read)])
    def recoveries(request: Request, limit: int = Query(50, ge=1, le=100)):
        return RecoveryService(request.app.state.service).history(limit)

    @app.get('/recovery/policy', dependencies=[Depends(read)])
    def recovery_policy():
        return POLICY

    @app.get('/recovery/health', dependencies=[Depends(read)])
    def health_windows(request: Request, release_id: str, limit: int = Query(3, ge=1, le=100)):
        return RecoveryService(request.app.state.service).windows(release_id, limit)

    @app.post('/recovery/health')
    async def post_health(request: Request, actor=Depends(recover)):
        envelope = parse(await body(request), HealthWindow)
        return await run_in_threadpool(RecoveryService(request.app.state.service).observe, envelope, actor)

    @app.post('/recoveries/{recovery_id}/events')
    async def recovery_event(recovery_id: str, request: Request, actor=Depends(recover)):
        envelope = parse(await body(request), RecoveryEvent)
        return await run_in_threadpool(RecoveryService(request.app.state.service).event, recovery_id, envelope, actor)

    @app.exception_handler(ProjectNotFound)
    async def project_not_found(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'Project not found'})

    def accounts(request):
        return AccountService(request.app.state.service)

    def allowed(request, ident, slug, need):
        """Runs in a worker thread: checks the caller's project role before touching the project."""
        return accounts(request).require(ident, slug, need)

    @app.get('/projects')
    def projects(request: Request, include_archived: bool = False, limit: int = Query(100, ge=1, le=100), ident=Depends(person)):
        service = request.app.state.service
        with service.db.engine.connect() as conn:
            only = accounts(request).visible_projects(conn, ident)
        return ProjectService(service).list(include_archived, limit, only)

    @app.post('/projects', status_code=201)
    async def create_project(request: Request, ident=Depends(person)):
        if not accounts(request).can_create_projects(ident):
            raise HTTPException(403, 'Your role cannot create projects')
        envelope = parse(await body(request), ProjectCreate)
        owner = (lambda conn, slug: accounts(request).add_owner(conn, slug, ident)) if ident.is_user else None
        return await run_in_threadpool(ProjectService(request.app.state.service).create, envelope, ident.actor, owner)

    @app.get('/projects/{slug}')
    def project(request: Request, slug: ProjectSlug, ident=Depends(person)):
        level = allowed(request, ident, slug, 'view')
        return {**ProjectService(request.app.state.service).get(slug), 'access': accounts(request).describe(level)}

    @app.patch('/projects/{slug}')
    async def update_project(slug: ProjectSlug, request: Request, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'develop')
        envelope = parse(await body(request), ProjectUpdate)
        return await run_in_threadpool(ProjectService(request.app.state.service).update, slug, envelope, ident.actor)

    @app.post('/projects/{slug}/archive')
    async def archive_project(slug: ProjectSlug, request: Request, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'own')
        envelope = parse(await body(request), ProjectArchive)
        return await run_in_threadpool(ProjectService(request.app.state.service).archive, slug, envelope, ident.actor)

    @app.get('/projects/{slug}/audit')
    def project_audit(request: Request, slug: ProjectSlug, limit: int = Query(50, ge=1, le=100), ident=Depends(person)):
        allowed(request, ident, slug, 'own')
        return ProjectService(request.app.state.service).audit(slug, limit)

    @app.get('/projects/{slug}/members')
    def project_members(request: Request, slug: ProjectSlug, ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return accounts(request).members(slug)

    @app.post('/projects/{slug}/members', status_code=201)
    async def add_member(slug: ProjectSlug, request: Request, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'own')
        envelope = parse(await body(request), MemberAdd)
        return await run_in_threadpool(accounts(request).set_member, slug, envelope.login, envelope.role, ident, adding=True)

    @app.patch('/projects/{slug}/members/{login}')
    async def change_member(slug: ProjectSlug, login: GitHubLogin, request: Request, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'own')
        envelope = parse(await body(request), MemberUpdate)
        return await run_in_threadpool(accounts(request).set_member, slug, login, envelope.role, ident, adding=False)

    @app.post('/projects/{slug}/members/{login}/remove')
    def remove_member(slug: ProjectSlug, login: GitHubLogin, request: Request, ident=Depends(person)):
        allowed(request, ident, slug, 'own')
        return accounts(request).remove_member(slug, login, ident)

    @app.exception_handler(SecretNotFound)
    async def secret_not_found(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'Secret not found'})

    @app.exception_handler(SecretsUnavailable)
    async def secrets_unavailable(request, exc):
        return JSONResponse(status_code=503, content={'detail': str(exc)})

    def secret_name(name):
        try:
            return check_secret_name(name)
        except ValueError as error:
            raise HTTPException(422, [{'field': 'name', 'message': str(error)}])

    # Values are write-only: no route returns one. Viewers see names and who changed them last.
    @app.get('/projects/{slug}/secrets')
    def project_secrets(request: Request, slug: ProjectSlug, ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return SecretService(request.app.state.service).list(slug)

    @app.put('/projects/{slug}/secrets/{name}')
    async def set_secret(slug: ProjectSlug, name: SecretName, request: Request, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'develop')
        envelope = parse(await body(request), SecretSet)
        return await run_in_threadpool(SecretService(request.app.state.service).put, slug, secret_name(name), envelope.value, ident.actor)

    @app.post('/projects/{slug}/secrets/{name}/remove')
    def remove_secret(request: Request, slug: ProjectSlug, name: SecretName, ident=Depends(person)):
        allowed(request, ident, slug, 'develop')
        return SecretService(request.app.state.service).remove(slug, name, ident.actor)

    @app.get('/projects/{slug}/auto-deploy')
    def auto_deploy_status(request: Request, slug: ProjectSlug, ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return WatchService(request.app.state.service).status(slug)

    # A private repository's read-only token: write-only like secrets, and only ever handed to the build worker.
    @app.get('/projects/{slug}/repository-token')
    def repository_token(request: Request, slug: ProjectSlug, ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return RepoTokenService(request.app.state.service).get(slug)

    @app.put('/projects/{slug}/repository-token')
    async def set_repository_token(slug: ProjectSlug, request: Request, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'develop')
        envelope = parse(await body(request), RepoTokenSet)
        return await run_in_threadpool(RepoTokenService(request.app.state.service).put, slug, envelope.token, envelope.username, ident.actor)

    @app.post('/projects/{slug}/repository-token/remove')
    def remove_repository_token(request: Request, slug: ProjectSlug, ident=Depends(person)):
        allowed(request, ident, slug, 'develop')
        return RepoTokenService(request.app.state.service).remove(slug, ident.actor)

    @app.exception_handler(RepoTokenNotFound)
    async def repo_token_not_found(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'This project has no repository token'})

    @app.get('/users', dependencies=[Depends(admin)])
    def users(request: Request):
        return [{**u, 'admin': u['login'].lower() in admins} for u in accounts(request).list_users()]

    @app.post('/users/{login}/disable')
    def disable_user(request: Request, login: GitHubLogin, ident=Depends(authorize('admin', full=True))):
        return accounts(request).set_disabled(login, True, ident)

    @app.post('/users/{login}/enable')
    def enable_user(request: Request, login: GitHubLogin, ident=Depends(authorize('admin', full=True))):
        return accounts(request).set_disabled(login, False, ident)

    # ---------------------------------------------------------------- platform-wide pages (sidebar)
    def platform(request):
        return PlatformService(request.app.state.service)

    def visible(request, ident):
        with request.app.state.service.db.engine.connect() as conn:
            return accounts(request).visible_projects(conn, ident)

    @app.get('/platform/overview')
    def platform_overview(request: Request, ident=Depends(person)):
        return platform(request).overview(visible(request, ident))

    @app.get('/platform/builds')
    def platform_builds(request: Request, limit: int = Query(100, ge=1, le=200), ident=Depends(person)):
        return platform(request).builds(visible(request, ident), limit)

    @app.get('/platform/deployments')
    def platform_deployments(request: Request, limit: int = Query(100, ge=1, le=200), ident=Depends(person)):
        return platform(request).deployments(visible(request, ident), limit)

    @app.get('/platform/recoveries')
    def platform_recoveries(request: Request, limit: int = Query(100, ge=1, le=200), ident=Depends(person)):
        return platform(request).recoveries(visible(request, ident), limit)

    @app.get('/platform/health')
    async def platform_health(request: Request, ident=Depends(person)):
        only = await run_in_threadpool(visible, request, ident)
        return await platform(request).health(only)

    @app.get('/platform/audit')
    def platform_audit(request: Request, limit: int = Query(100, ge=1, le=200), ident=Depends(person)):
        """Admins see every project's changes and account events; others see the projects they own."""
        if not (ident.is_admin or ident.is_user):
            raise HTTPException(403, 'Your role cannot read the audit trail')
        owned = None
        if not ident.is_admin:
            with request.app.state.service.db.engine.connect() as conn:
                owned = {slug for slug in (accounts(request).visible_projects(conn, ident) or set())
                         if accounts(request).level(conn, ident, slug) == 2}
        return {'projects': platform(request).audit(owned, limit),
                'accounts': accounts(request).events(limit) if ident.is_admin else []}

    @app.exception_handler(BuildNotFound)
    async def build_not_found(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'Build not found'})

    @app.post('/projects/{slug}/builds', status_code=201)
    def request_build(request: Request, slug: ProjectSlug, ident=Depends(person)):
        allowed(request, ident, slug, 'develop')
        return BuildService(request.app.state.service).request(slug, ident.actor)

    @app.get('/projects/{slug}/builds')
    def project_builds(request: Request, slug: ProjectSlug, limit: int = Query(50, ge=1, le=100), ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return BuildService(request.app.state.service).list(slug, limit)

    @app.get('/projects/{slug}/builds/{number}')
    def project_build(request: Request, slug: ProjectSlug, number: int = Path(ge=1), ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return BuildService(request.app.state.service).get(slug, number)

    @app.get('/projects/{slug}/builds/{number}/logs')
    def project_build_logs(request: Request, slug: ProjectSlug, number: int = Path(ge=1),
                           after: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=1000), ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return BuildService(request.app.state.service).logs(slug, number, after, limit)

    @app.post('/projects/{slug}/builds/{number}/cancel')
    def cancel_build(request: Request, slug: ProjectSlug, number: int = Path(ge=1), ident=Depends(person)):
        allowed(request, ident, slug, 'develop')
        return BuildService(request.app.state.service).cancel(slug, number, ident.actor)

    @app.exception_handler(DeploymentNotFound)
    async def deployment_not_found(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'Deployment not found'})

    @app.post('/projects/{slug}/deployments', status_code=201)
    async def request_deployment(request: Request, slug: ProjectSlug, ident=Depends(person)):
        await run_in_threadpool(allowed, request, ident, slug, 'develop')
        envelope = parse(await body(request), DeployRequest)
        return await run_in_threadpool(DeploymentService(request.app.state.service).request, slug, envelope.build, ident.actor)

    @app.get('/projects/{slug}/deployments')
    def project_deployments(request: Request, slug: ProjectSlug, limit: int = Query(50, ge=1, le=100), ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return DeploymentService(request.app.state.service).list(slug, limit)

    @app.get('/projects/{slug}/deployments/{number}')
    def project_deployment(request: Request, slug: ProjectSlug, number: int = Path(ge=1), ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return DeploymentService(request.app.state.service).get(slug, number)

    @app.get('/projects/{slug}/deployments/{number}/logs')
    def project_deployment_logs(request: Request, slug: ProjectSlug, number: int = Path(ge=1),
                                after: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=1000), ident=Depends(person)):
        allowed(request, ident, slug, 'view')
        return DeploymentService(request.app.state.service).logs(slug, number, after, limit)

    @app.post('/deployer/claim')
    def deployer_claim(request: Request, actor=Depends(deployer)):
        return DeploymentService(request.app.state.service).claim(actor)

    @app.post('/deployer/deployments/{deployment_id}/events')
    async def deployer_event(deployment_id: str, request: Request, actor=Depends(deployer)):
        envelope = parse(await body(request), DeployEvent)
        return await run_in_threadpool(DeploymentService(request.app.state.service).event, deployment_id, envelope, actor)

    @app.post('/builder/claim')
    def builder_claim(request: Request, actor=Depends(builder)):
        return BuildService(request.app.state.service).claim(actor)

    @app.post('/builder/watch/claim')
    async def builder_watch_claim(request: Request, actor=Depends(builder)):
        envelope = parse(await body(request), WatchClaim)
        return await run_in_threadpool(WatchService(request.app.state.service).claim_due, envelope.interval_seconds)

    @app.post('/builder/watch/{slug}')
    async def builder_watch_report(slug: ProjectSlug, request: Request, actor=Depends(builder)):
        envelope = parse(await body(request), WatchReport)
        return await run_in_threadpool(WatchService(request.app.state.service).report, slug, envelope.commit, envelope.error)

    @app.post('/builder/builds/{build_id}/events')
    async def builder_event(build_id: str, request: Request, actor=Depends(builder)):
        envelope = parse(await body(request), BuildEvent)
        return await run_in_threadpool(BuildService(request.app.state.service).event, build_id, envelope, actor)

    async def body(request):
        chunks, length = [], 0
        async for chunk in request.stream():
            length += len(chunk)
            if length > settings.max_body_bytes:
                raise HTTPException(413, 'Request body exceeds the configured limit')
            chunks.append(chunk)
        return b''.join(chunks)

    def parse(raw, contract):
        try:
            json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
            return contract.model_validate_json(raw)
        except ValidationError as error:
            if contract in (ProjectCreate, ProjectUpdate, ProjectArchive, SecretSet, RepoTokenSet, SignUp, PasswordChange):
                # People fix these by hand: name each field and rule, never echo submitted values.
                raise HTTPException(422, [{'field': '.'.join(str(p) for p in item['loc']) or 'body',
                                           'message': item['msg'].removeprefix('Value error, ')}
                                          for item in error.errors(include_input=False, include_url=False)[:20]])
            raise HTTPException(422, 'Payload does not match the release evidence contract')
        except ValueError:
            raise HTTPException(422, 'Payload does not match the release evidence contract')

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse(status_code=409, content={'detail': str(exc)})

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request, exc):
        return JSONResponse(status_code=503, content={'detail': 'Database unavailable; state was not accepted'})

    @app.get('/health/live')
    def live():
        return {'alive': True}

    @app.get('/health/ready', dependencies=[Depends(read)])
    def ready(request: Request):
        if not request.app.state.service.db.ready():
            raise HTTPException(503, 'Database migration required')
        return {'ready': True}

    @app.get('/environment', dependencies=[Depends(read)])
    def environment(request: Request):
        return request.app.state.service.state()

    @app.get('/releases', dependencies=[Depends(read)])
    def history(request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        return request.app.state.service.history(limit, offset)

    @app.get('/releases/{release_id}', dependencies=[Depends(read)])
    def release(request: Request, release_id: str):
        service = request.app.state.service
        with service.db.engine.connect() as conn:
            result = service.release(conn, release_id)
        if result is None:
            raise HTTPException(404, 'Release not found')
        return result

    @app.get('/audit', dependencies=[Depends(admin)])
    def audit(request: Request, limit: int = Query(50, ge=1, le=100)):
        return request.app.state.service.audit(limit)

    @app.get('/builds', dependencies=[Depends(read)])
    def builds(request: Request, limit: int = Query(50, ge=1, le=100)):
        return request.app.state.service.builds(limit)

    @app.get('/openapi.json', dependencies=[Depends(read)])
    def specification():
        document = app.openapi()
        schemas = document.setdefault('components', {}).setdefault('schemas', {})
        # Bodies are streamed manually for size and exact-byte HMAC validation.
        # Publish their actual Pydantic contracts explicitly for API consumers.
        for path, method, contract in (('/imports', 'post', ImportRequest), ('/callbacks', 'post', CallbackRequest),
                               ('/recovery/health', 'post', HealthWindow), ('/recoveries/{recovery_id}/events', 'post', RecoveryEvent),
                               ('/projects', 'post', ProjectCreate), ('/projects/{slug}', 'patch', ProjectUpdate),
                               ('/projects/{slug}/archive', 'post', ProjectArchive)):
            body_schema = contract.model_json_schema(ref_template='#/components/schemas/{model}')
            schemas.update(body_schema.pop('$defs', {}))
            schemas[contract.__name__] = body_schema
            document['paths'][path][method]['requestBody'] = {'required': True, 'content': {
                'application/json': {'schema': {'$ref': '#/components/schemas/' + contract.__name__}}}}
        document['paths']['/callbacks']['post']['parameters'] = [
            {'in': 'header', 'name': name, 'required': True, 'schema': {'type': 'string'}}
            for name in ('X-Release-Timestamp', 'X-Release-Signature')]
        return document

    @app.post('/imports')
    async def import_evidence(request: Request, actor=Depends(write)):
        raw = await body(request)
        envelope = parse(raw, ImportRequest)
        try:
            failures = [negative_gate(envelope.report, settings.job)] if envelope.kind == 'ci_negative_gate' else []
            observations = [] if failures else normalize(envelope.kind, envelope.report)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, 'Evidence report is incomplete or inconsistent')
        payload = envelope.model_dump(mode='json')
        return await run_in_threadpool(request.app.state.service.ingest,
            external_id='import:' + envelope.event_id, expected_version=envelope.expected_version,
            payload=payload, payload_hash=content_hash(payload), request_hash=hashlib.sha256(raw).hexdigest(),
            releases=observations, failed_builds=failures, actor=actor, source='import')

    @app.post('/callbacks')
    async def callback(request: Request):
        raw = await body(request)
        stamp, supplied = request.headers.get('X-Release-Timestamp', ''), request.headers.get('X-Release-Signature', '')
        try:
            if len(stamp) > 12 or abs(time.time() - int(stamp)) > 300:
                raise ValueError()
        except ValueError:
            raise HTTPException(401, 'Callback timestamp is missing or expired')
        expected = 'v1=' + hmac.new(settings.callback_secret.encode(), stamp.encode() + b'.' + raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), supplied.encode()):
            raise HTTPException(401, 'Invalid callback signature')
        envelope = parse(raw, CallbackRequest)
        if envelope.release and envelope.release.quality != 'not_measured':
            raise HTTPException(422, 'Callbacks cannot claim curated HTTP experiment acceptance')
        payload = envelope.model_dump(mode='json')
        return await run_in_threadpool(request.app.state.service.ingest,
            external_id='callback:' + envelope.event_id, expected_version=envelope.expected_version,
            payload=payload, payload_hash=content_hash(payload), request_hash=hashlib.sha256(raw).hexdigest(),
            releases=[envelope.release] if envelope.release else [], unavailable=envelope.unavailable,
            actor='signed-collector', source='callback')

    return app
