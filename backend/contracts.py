import json
import re
from urllib.parse import urlsplit
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Sha = Annotated[str, Field(pattern=r'^[a-f0-9]{40}$')]
DigestImage = Annotated[str, Field(pattern=r'^[a-zA-Z0-9./:_-]+@sha256:[a-f0-9]{64}$', max_length=512)]
PodHash = Annotated[str, Field(pattern=r'^[a-z0-9]{5,32}$')]
Revision = Annotated[str, Field(pattern=r'^[a-f0-9]{40}-jenkins-[1-9][0-9]*$')]
EventId = Annotated[str, Field(pattern=r'^[A-Za-z0-9_.:-]{1,160}$')]
Status = Literal['published', 'progressing', 'promoted', 'rejected', 'readiness_aborted',
                 'inconclusive', 'telemetry_error', 'aborted']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Analysis(Contract):
    name: str = Field(min_length=1, max_length=253)
    phase: Literal['Pending', 'Running', 'Successful', 'Failed', 'Error', 'Inconclusive']
    metrics: list[dict] = Field(default_factory=list, max_length=20)


class ReleaseObservation(Contract):
    build_number: int = Field(gt=0, le=2**63 - 1)
    source_commit: Sha
    image: DigestImage
    environment_commit: Sha
    candidate_hash: PodHash | None = None
    status: Status
    observation_sequence: int = Field(default=1, ge=1, le=2**63 - 1)
    source_uid: str | None = Field(default=None, min_length=1, max_length=64)
    observed_at: datetime
    stable_revision: Revision | None = None
    stable_hash: PodHash | None = None
    stable_image: DigestImage | None = None
    scanned_image_id: Annotated[str, Field(pattern=r'^sha256:[a-f0-9]{64}$')] | None = None
    reported_high_critical: int | None = Field(default=None, ge=0)
    artifacts: dict[str, str] = Field(default_factory=dict)
    analyses: list[Analysis] = Field(default_factory=list, max_length=20)
    quality: Literal['accepted', 'historical', 'excluded', 'not_measured'] = 'not_measured'
    stable_requests: int = Field(default=0, ge=0)
    stable_non_200: int = Field(default=0, ge=0)
    observation_details: dict = Field(default_factory=dict)
    recovery_id: Annotated[str, Field(pattern=r'^[a-f0-9-]{36}$')] | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.observed_at.tzinfo is None:
            raise ValueError('Observed time must include a timezone')
        if self.stable_non_200 > self.stable_requests:
            raise ValueError('Non-200 count exceeds total samples')
        if self.quality == 'accepted' and (self.stable_requests < 2 or self.stable_non_200):
            raise ValueError('Accepted observations require measured healthy stable requests')
        if self.status == 'promoted' and (not self.candidate_hash or self.stable_hash != self.candidate_hash or
                self.stable_revision != f'{self.source_commit}-jenkins-{self.build_number}'):
            raise ValueError('Promoted candidate must match the serving revision and hash')
        if bool(self.stable_hash) != bool(self.stable_revision):
            raise ValueError('Stable hash and revision must be supplied together')
        if len({x.name for x in self.analyses}) != len(self.analyses):
            raise ValueError('Duplicate analysis identity')
        return self


class ImportRequest(Contract):
    event_id: EventId
    expected_version: int = Field(ge=0)
    kind: Literal['ci_acceptance', 'runtime_acceptance', 'ci_negative_gate', 'recovery_target']
    report: dict


class CallbackRequest(Contract):
    event_id: EventId
    expected_version: int = Field(ge=0)
    release: ReleaseObservation | None = None
    unavailable: Literal['sources_unavailable', 'sources_changing', 'identity_mismatch'] | None = None

    @model_validator(mode='after')
    def exactly_one(self):
        if (self.release is None) == (self.unavailable is None):
            raise ValueError('Supply one release observation or an unavailability code')
        if self.release and self.release.status != 'published' and not self.release.source_uid:
            raise ValueError('Controller observations require a controller UID')
        return self


class FailedBuild(Contract):
    build_number: int = Field(gt=0, le=2**63 - 1)
    source_commit: Sha


class HealthWindow(Contract):
    event_id: EventId
    expected_version: int = Field(ge=0)
    release_id: str = Field(max_length=64)
    pod_hash: PodHash
    window_end: datetime
    quality: Literal['measured', 'unavailable']
    data: dict


class RecoveryEvent(Contract):
    event_id: EventId
    expected_version: int = Field(ge=0)
    expected_recovery_version: int = Field(ge=0)
    phase: Literal['applying', 'verifying', 'recovered', 'failed', 'superseded']
    recovery_commit: Sha | None = None
    outcome: Literal['git_unavailable','concurrent_git_change','verification_timeout','source_unavailable',
                     'no_accepted_target','healthy_target_verified','newer_release'] | None = None
    evidence: dict = Field(default_factory=dict)


class NativeAlert(Contract):
    name: Literal['DemoPodsUnavailable','DemoRequestErrors','DemoRequestLatency']
    revision: str = Field(max_length=64,pattern=r'^[a-z0-9-]*$')
    state: Literal['pending','firing']


class MonitoringTick(Contract):
    observed_at: datetime
    telemetry_available: bool = Field(strict=True)
    alerts: list[NativeAlert] = Field(default_factory=list,max_length=20)

    @model_validator(mode='after')
    def consistent_probe(self):
        if not self.telemetry_available and self.alerts:
            raise ValueError('Unavailable telemetry cannot supply current native alerts')
        return self


class DeliveryResult(Contract):
    lease_id: str = Field(min_length=36,max_length=36)
    delivered: bool = Field(strict=True)
    receipt_id: str | None = Field(default=None,max_length=64)
    receipt_sha256: str | None = Field(default=None,pattern=r'^[a-f0-9]{64}$')
    result: Literal['receiver_acknowledged','receiver_unavailable','invalid_receipt']


# Project onboarding. Names become Kubernetes labels/namespaces later, so they follow DNS-1123.
ProjectSlug = Annotated[str, Field(pattern=r'^[a-z][a-z0-9-]{1,38}[a-z0-9]$')]
HttpPath = Annotated[str, Field(pattern=r'^/[A-Za-z0-9._~/-]{0,200}$')]
RESERVED_PROJECTS = {'release-demo', 'default', 'argocd', 'monitoring', 'jenkins', 'demo-dev', 'platform', 'system'}
SECRET_LIKE = re.compile(r'(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|CREDENTIAL)')
RESERVED_ENV = re.compile(r'^(APP_REVISION|DEMO_MODE|DEMO_FAULT_FILE|KUBERNETES_.*)$')


def check_env(env):
    if env is None:
        return env
    if len(env) > 50:
        raise ValueError('At most 50 environment variables are supported')
    for name, value in env.items():
        if not re.fullmatch(r'[A-Z_][A-Z0-9_]{0,63}', name):
            raise ValueError(f'Environment variable {name!r} must be UPPER_SNAKE_CASE (max 64 characters)')
        if RESERVED_ENV.match(name):
            raise ValueError(f'Environment variable {name!r} is reserved by the platform')
        if SECRET_LIKE.search(name):
            raise ValueError(f'Environment variable {name!r} looks like a secret; store it as a project secret instead, so it is encrypted and never shown again')
        if len(value) > 4096 or '\x00' in value:
            raise ValueError(f'Environment variable {name!r} value is too long or contains NUL')
    return env


def check_repository(url):
    if url is None:
        return url
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or parts.query or parts.fragment or len(url) > 500:
        raise ValueError('Repository must be a plain https:// URL without query or fragment')
    if parts.username or parts.password or '@' in parts.netloc:
        raise ValueError('Repository URL must not embed credentials')
    if parts.path in ('', '/') or any(c.isspace() for c in url):
        raise ValueError('Repository URL must name a repository path')
    return url


def check_branch(branch):
    if branch is None:
        return branch
    if (not re.fullmatch(r'[A-Za-z0-9._/-]{1,200}', branch) or '..' in branch or branch.startswith(('/', '-', '.'))
            or branch.endswith(('/', '.lock', '.')) or '//' in branch):
        raise ValueError('Branch is not a valid Git branch name')
    return branch


FOLDER_SEGMENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}')


def check_root_directory(folder):
    """A folder inside the repository, relative to its root. Blank means the root itself."""
    if folder is None:
        return None
    folder = folder.strip().replace('\\', '/').strip('/')
    if folder.startswith('./'):
        folder = folder[2:]
    if folder in ('', '.'):
        return None
    if len(folder) > 200 or not all(FOLDER_SEGMENT.fullmatch(part) for part in folder.split('/')):
        raise ValueError('App folder must be a path inside the repository, such as apps/web: letters, digits, '
                         '".", "_" and "-", with no ".." and not starting with "/" or "."')
    return folder


def check_start_command(command):
    if command is None:
        return None
    command = command.strip()
    if not command:
        return None
    if len(command) > 1000 or any(ord(c) < 32 or ord(c) == 127 for c in command):
        raise ValueError('Start command must be one line under 1,000 characters')
    return command


class ProjectFields(Contract):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    repository_url: str | None = None
    branch: str | None = None
    port: int | None = Field(default=None, ge=1024, le=65535)
    health_path: HttpPath | None = None
    readiness_path: HttpPath | None = None
    replicas: int | None = Field(default=None, ge=1, le=5)
    cpu_millicores: int | None = Field(default=None, ge=50, le=2000)
    memory_mib: int | None = Field(default=None, ge=64, le=2048)
    env: dict[str, str] | None = None
    check_path: HttpPath | None = None
    max_error_percent: int | None = Field(default=None, ge=0, le=50)
    max_p95_ms: int | None = Field(default=None, ge=50, le=10000)
    root_directory: str | None = None    # app folder inside the repository; None = repository root
    start_command: str | None = None     # overrides the detected start command (builds without a Dockerfile)
    auto_deploy: bool | None = None      # build and deploy when the branch moves (polled by the build worker)

    # Field validators (not a model validator) so every invalid field is reported in one response.
    _env = field_validator('env')(check_env)
    _repository = field_validator('repository_url')(check_repository)
    _branch = field_validator('branch')(check_branch)
    _root_directory = field_validator('root_directory')(check_root_directory)
    _start_command = field_validator('start_command')(check_start_command)

    @field_validator('display_name')
    @classmethod
    def clean_name(cls, value):
        if value is not None and (value != value.strip() or any(ord(c) < 32 for c in value)):
            raise ValueError('Display name must not have surrounding spaces or control characters')
        return value


class ProjectCreate(ProjectFields):
    slug: ProjectSlug
    display_name: str = Field(min_length=1, max_length=80)
    port: int = Field(default=8080, ge=1024, le=65535)
    health_path: HttpPath = '/healthz'
    readiness_path: HttpPath = '/readyz'
    replicas: int = Field(default=2, ge=1, le=5)
    cpu_millicores: int = Field(default=250, ge=50, le=2000)
    memory_mib: int = Field(default=256, ge=64, le=2048)
    env: dict[str, str] = Field(default_factory=dict)
    check_path: HttpPath = '/'
    max_error_percent: int = Field(default=5, ge=0, le=50)
    max_p95_ms: int = Field(default=1000, ge=50, le=10000)
    auto_deploy: bool = False

    @model_validator(mode='after')
    def available_name(self):
        if self.slug in RESERVED_PROJECTS or self.slug.startswith('kube-') or '--' in self.slug:
            raise ValueError(f'Project name {self.slug!r} is reserved or not allowed')
        if (self.repository_url is None) != (self.branch is None):
            raise ValueError('Supply repository_url and branch together')
        return self


class ProjectUpdate(ProjectFields):
    expected_version: int = Field(ge=1)
    # Explicit null clears the repository; omitted fields stay unchanged.

    @model_validator(mode='after')
    def has_change(self):
        if not (self.model_fields_set - {'expected_version'}):
            raise ValueError('Supply at least one field to change')
        for name in ('display_name', 'port', 'health_path', 'readiness_path', 'replicas', 'cpu_millicores', 'memory_mib', 'env',
                     'check_path', 'max_error_percent', 'max_p95_ms', 'auto_deploy'):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f'{name} cannot be cleared')
        if ('repository_url' in self.model_fields_set) != ('branch' in self.model_fields_set):
            raise ValueError('Change repository_url and branch together')
        if (self.repository_url is None) != (self.branch is None):
            raise ValueError('Supply repository_url and branch together, or set both to null')
        return self


class ProjectArchive(Contract):
    expected_version: int = Field(ge=1)


# Project secrets: names follow the environment variable rules; values are write-only.
SecretName = Annotated[str, Field(pattern=r'^[A-Z_][A-Z0-9_]{0,63}$')]
MAX_SECRET_BYTES = 16384


def check_secret_name(name):
    if RESERVED_ENV.match(name) or name == 'PORT':
        raise ValueError(f'{name} is set by the platform and cannot be a secret')
    return name


class SecretSet(Contract):
    value: str = Field(min_length=1)

    @field_validator('value')
    @classmethod
    def storable(cls, value):
        if len(value.encode()) > MAX_SECRET_BYTES or '\x00' in value:
            raise ValueError(f'Secret values are at most {MAX_SECRET_BYTES} bytes and cannot contain NUL')
        return value


class RepoTokenSet(Contract):
    """A read-only access token for a private repository. Validation messages never repeat it."""
    token: str = Field(min_length=8, max_length=1000)
    username: str | None = Field(default=None, pattern=r'^[A-Za-z0-9._-]{1,100}$')

    @field_validator('token')
    @classmethod
    def plain_token(cls, value):
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('The token must be a single word without spaces or line breaks')
        return value


# Project builds: the builder service reports progress through these envelopes only.
BuildStage = Literal['queued', 'fetching', 'building', 'scanning', 'finished']


class BuildLogLine(Contract):
    stage: BuildStage
    stream: Literal['system', 'output', 'warning', 'error']
    line: str = Field(max_length=2000)

    @field_validator('line')
    @classmethod
    def printable(cls, value):
        return value.replace('\x00', '')


class WatchClaim(Contract):
    interval_seconds: int = Field(ge=30, le=86400)


class WatchReport(Contract):
    """What the build worker saw on a project branch: its head commit, or why it could not read it."""
    commit: str | None = Field(default=None, pattern=r'^[0-9a-f]{40}$')
    error: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode='after')
    def one_of(self):
        if (self.commit is None) == (self.error is None):
            raise ValueError('Report either the commit or the error')
        return self


class BuildEvent(Contract):
    lease_id: str = Field(min_length=36, max_length=36)
    state: Literal['building', 'scanning', 'succeeded', 'failed', 'cancelled'] | None = None
    logs: list[BuildLogLine] = Field(default_factory=list, max_length=200)
    source_commit: Sha | None = None
    image: str | None = Field(default=None, max_length=512, pattern=r'^[A-Za-z0-9./:_@-]+$')
    image_digest: str | None = Field(default=None, pattern=r'^sha256:[a-f0-9]{64}$')
    scan: dict | None = None
    failure_stage: Literal['fetching', 'building', 'scanning'] | None = None
    failure_reason: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode='after')
    def consistent(self):
        if (self.state == 'failed') != (self.failure_reason is not None) or (self.state == 'failed') != (self.failure_stage is not None):
            raise ValueError('failure_stage and failure_reason are required exactly when the build failed')
        if self.scan is not None and len(json.dumps(self.scan)) > 20000:
            raise ValueError('Scan summary is too large')
        return self


class DeployRequest(Contract):
    build: int = Field(ge=1, le=2**63 - 1)


class DeployLogLine(Contract):
    stage: Literal['queued', 'applying', 'verifying', 'rollback', 'finished']
    stream: Literal['system', 'output', 'warning', 'error']
    line: str = Field(max_length=2000)

    @field_validator('line')
    @classmethod
    def printable(cls, value):
        return value.replace('\x00', '')


class DeployEvent(Contract):
    lease_id: str = Field(min_length=36, max_length=36)
    state: Literal['verifying', 'live', 'failed', 'rolled_back'] | None = None
    logs: list[DeployLogLine] = Field(default_factory=list, max_length=200)
    manifest_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    diagnosis: dict | None = None
    failure_stage: Literal['applying', 'verifying'] | None = None
    failure_reason: str | None = Field(default=None, min_length=1, max_length=800)
    url: str | None = Field(default=None, max_length=300, pattern=r'^https?://[a-z0-9.-]+(:[0-9]{1,5})?/?$')
    checks: dict | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.checks is not None and len(json.dumps(self.checks)) > 20000:
            raise ValueError('Release check results are too large')
        failing = self.state in ('failed', 'rolled_back')
        if failing != (self.failure_reason is not None) or failing != (self.failure_stage is not None):
            raise ValueError('failure_stage and failure_reason are required exactly when the deployment failed or was rolled back')
        if self.diagnosis is not None and len(json.dumps(self.diagnosis)) > 20000:
            raise ValueError('Diagnosis is too large')
        return self


GitHubLogin = Annotated[str, Field(pattern=r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$')]


class MemberAdd(Contract):
    login: GitHubLogin
    role: Literal['owner', 'developer', 'viewer']


class MemberUpdate(Contract):
    role: Literal['owner', 'developer', 'viewer']


# ---------------------------------------------------------------- accounts
EMAIL = re.compile(r'^[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$')
USERNAME = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9-]{1,37}[A-Za-z0-9])$')


class SignUp(Contract):
    username: str = Field(max_length=39)
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)
    name: str | None = Field(default=None, max_length=200)

    @field_validator('username')
    @classmethod
    def valid_username(cls, value):
        if not USERNAME.match(value) or '--' in value:
            raise ValueError('Use 3-39 letters, digits or single hyphens, starting and ending with a letter or digit')
        return value

    @field_validator('email')
    @classmethod
    def valid_email(cls, value):
        if not EMAIL.match(value):
            raise ValueError('Enter a valid email address')
        return value

    @field_validator('name')
    @classmethod
    def plain_name(cls, value):
        value = (value or '').strip()
        if any(ord(c) < 32 for c in value):
            raise ValueError('The name cannot contain control characters')
        return value or None

    @field_validator('password')
    @classmethod
    def strong_password(cls, value, info):
        from backend.passwords import password_problem
        problem = password_problem(value, info.data.get('username'), info.data.get('email'))
        if problem:
            raise ValueError(problem)
        return value


class PasswordSignIn(Contract):
    login: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class PasswordChange(Contract):
    current_password: str | None = Field(default=None, max_length=128)
    new_password: str = Field(max_length=128)
