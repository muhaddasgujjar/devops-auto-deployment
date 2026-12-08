import test from 'node:test';
import assert from 'node:assert/strict';
import { buildSteps, duration, deploySteps } from '../src/presentation.mjs';
import { emptyForm, formFromProject, validate, createPayload, updatePayload, serverErrors, validRepository, validBranch, normalFolder, secretErrors, repoTokenErrors } from '../src/projectForm.mjs';

const project = { slug: 'shop-api', display_name: 'Shop API', version: 4, repository_url: 'https://github.com/acme/shop.git', branch: 'main',
  port: 3000, health_path: '/healthz', readiness_path: '/readyz', replicas: 2, cpu_millicores: 250, memory_mib: 256, env: { B: '2', A: '1' },
  check_path: '/', max_error_percent: 5, max_p95_ms: 1000 };
const form = overrides => ({ ...emptyForm(), slug: 'shop-api', display_name: 'Shop API', ...overrides });

test('defaults are valid and match the API defaults', () => {
  assert.deepEqual(validate(form({}), { creating: true }), {});
  assert.deepEqual(createPayload(form({})), { slug: 'shop-api', display_name: 'Shop API', port: 8080, health_path: '/healthz',
    readiness_path: '/readyz', replicas: 2, cpu_millicores: 250, memory_mib: 256, check_path: '/', max_error_percent: 5, max_p95_ms: 1000, env: {} });
});

test('names follow the same rules as the API', () => {
  for (const slug of ['Shop', 'ab', '-shop', 'shop-', 'a--b', 'release-demo', 'kube-x', 'x'.repeat(41)])
    assert.ok(validate(form({ slug }), { creating: true }).slug, slug);
  assert.equal(validate(form({ slug: 'Bad' }), { creating: false }).slug, undefined, 'slug is fixed after creation');
});

test('numbers, paths and repository rules are reported per field', () => {
  const errors = validate(form({ port: '80', replicas: '6', cpu_millicores: '1.5', memory_mib: '', health_path: 'healthz', repository_url: 'https://x.com/a' }), { creating: true });
  assert.deepEqual(Object.keys(errors).sort(), ['branch', 'cpu_millicores', 'health_path', 'memory_mib', 'port', 'replicas']);
  assert.ok(!validRepository('http://github.com/a/b'));
  assert.ok(!validRepository('https://user:pat@github.com/a/b'));
  assert.ok(!validRepository('https://github.com'));
  assert.ok(validRepository('https://github.com/acme/shop.git'));
  for (const branch of ['../x', 'a..b', 'x.lock', '/x', 'x/', 'a b']) assert.ok(!validBranch(branch), branch);
  assert.ok(validBranch('feature/login-1'));
});

test('secret-like, reserved and duplicate environment names are blocked', () => {
  const errors = validate(form({ env: [{ name: 'DB_PASSWORD', value: 'x' }, { name: 'APP_REVISION', value: 'x' }, { name: 'lower', value: 'x' },
    { name: 'LOG_LEVEL', value: 'info' }, { name: 'LOG_LEVEL', value: 'debug' }] }), { creating: true });
  assert.match(errors.env_rows[0], /secret/);
  assert.match(errors.env_rows[1], /reserved/);
  assert.match(errors.env_rows[2], /UPPER_SNAKE_CASE/);
  assert.equal(errors.env_rows[3], undefined);
  assert.match(errors.env_rows[4], /Duplicate/);
});

test('updates send only changed fields with the expected version', () => {
  assert.equal(updatePayload(project, formFromProject(project)), null, 'env order does not count as a change');
  assert.deepEqual(updatePayload(project, { ...formFromProject(project), replicas: '3' }), { expected_version: 4, replicas: 3 });
  assert.deepEqual(updatePayload(project, { ...formFromProject(project), branch: 'dev' }),
    { expected_version: 4, repository_url: 'https://github.com/acme/shop.git', branch: 'dev' });
  assert.deepEqual(updatePayload(project, { ...formFromProject(project), repository_url: '', branch: '' }),
    { expected_version: 4, repository_url: null, branch: null });
});

test('server field errors map onto the form', () => {
  assert.deepEqual(serverErrors([{ field: 'port', message: 'too low' }, { field: 'env', message: 'secret' }, { field: 'body', message: 'x' }]),
    { port: 'too low', env: 'secret', form: 'x' });
  assert.deepEqual(serverErrors('not a list'), {});
});

test('build progress shows where a build stopped', () => {
  const steps = build => buildSteps(build).map(s => s.status).join(',');
  assert.equal(steps({ state: 'building', started_at: 'x' }), 'done,done,current,pending,pending');
  assert.equal(steps({ state: 'failed', failure_stage: 'fetching', started_at: 'x' }), 'done,failed,pending,pending,pending');
  assert.equal(steps({ state: 'failed', failure_stage: 'scanning', started_at: 'x' }), 'done,done,done,failed,pending');
  assert.equal(steps({ state: 'succeeded', scan: null }), 'done,done,done,skipped,done');
  assert.equal(steps({ state: 'succeeded', scan: { high: 0 } }), 'done,done,done,done,done');
  assert.equal(duration(null, null), '—');
  assert.equal(duration('2026-01-01T00:00:00Z', '2026-01-01T00:01:05Z'), '1m 5s');
});

test('deployment progress shows the stage that failed', () => {
  const steps = item => deploySteps(item).map(s => s.status).join(',');
  assert.equal(steps({ state: 'verifying' }), 'done,done,current,pending');
  assert.equal(steps({ state: 'rolled_back', failure_stage: 'verifying' }), 'done,done,failed,pending');
  assert.equal(steps({ state: 'failed', failure_stage: 'applying' }), 'done,failed,pending,pending');
  assert.equal(steps({ state: 'live' }), 'done,done,done,done');
});

test('release check limits are validated like the API', () => {
  const errors = validate({ ...emptyForm(), slug: 'shop-api', display_name: 'Shop', check_path: 'status', max_error_percent: '60', max_p95_ms: '20' }, { creating: true });
  assert.deepEqual(Object.keys(errors).sort(), ['check_path', 'max_error_percent', 'max_p95_ms']);
});

test('app folder and start command follow the API rules and are sent only when set or changed', () => {
  for (const root_directory of ['apps/web', './apps/web/', '/apps/web', 'services/api.v2', ''])
    assert.equal(validate(form({ root_directory }), { creating: true }).root_directory, undefined, root_directory);
  for (const root_directory of ['../x', 'a/../b', '.git', 'a//b/.hidden', '~/x', 'a b'])
    assert.ok(validate(form({ root_directory }), { creating: true }).root_directory, root_directory);
  assert.equal(normalFolder('./apps/web/'), 'apps/web');
  assert.ok(validate(form({ start_command: 'node a.js' + String.fromCharCode(10) + 'rm -rf /' }), { creating: true }).start_command);
  assert.ok(validate(form({ start_command: 'x'.repeat(1001) }), { creating: true }).start_command);
  const body = createPayload(form({ root_directory: './apps/web/', start_command: '  node dist/server.js ' }));
  assert.equal(body.root_directory, 'apps/web'); assert.equal(body.start_command, 'node dist/server.js');
  assert.ok(!('root_directory' in createPayload(form({}))), 'empty settings are omitted on create');
  const saved = { ...project, root_directory: 'apps/web', start_command: 'node a.js' };
  assert.deepEqual(updatePayload(saved, { ...formFromProject(saved), root_directory: '', start_command: '' }),
    { expected_version: 4, root_directory: null, start_command: null }, 'clearing sends null');
  assert.equal(updatePayload(saved, formFromProject(saved)), null, 'unchanged settings send nothing');
  assert.equal(serverErrors([{ field: 'root_directory', message: 'bad' }]).root_directory, 'bad');
});

test('secret names and values follow the API rules, and messages never echo the value', () => {
  assert.deepEqual(secretErrors('DATABASE_URL', 'postgres://u:p@db/x'), {});
  for (const name of ['database_url', '1ABC', 'A-B', 'PORT', 'APP_REVISION', 'KUBERNETES_X', 'X'.repeat(65)])
    assert.ok(secretErrors(name, 'v').name, name);
  assert.ok(secretErrors('LOG_LEVEL', 'v', { env: { LOG_LEVEL: 'info' } }).name, 'clash with plain env');
  assert.ok(secretErrors('API_TOKEN', 'v', { existing: ['API_TOKEN'] }).name, 'adding an existing name');
  assert.deepEqual(secretErrors('API_TOKEN', 'v', { existing: ['API_TOKEN'], replacing: true }), {}, 'replacing is allowed');
  assert.ok(secretErrors('NEW', 'v', { existing: Array.from({ length: 50 }, (_, i) => `S${i}`) }).name, 'at most 50');
  assert.ok(secretErrors('A', '').value);
  assert.ok(secretErrors('A', 'x'.repeat(16 * 1024 + 1)).value);
  assert.ok(secretErrors('A', 'é'.repeat(8193)).value, 'the limit counts bytes, not characters');
  assert.ok(secretErrors('A', 'a' + String.fromCharCode(0) + 'b').value);
  const multiLine = '-----BEGIN KEY-----' + String.fromCharCode(10) + 'abc' + String.fromCharCode(10) + '-----END KEY-----';
  assert.deepEqual(secretErrors('SIGNING_KEY', multiLine), {}, 'multi-line values are fine');
  const secret = 'hunter2-super-secret';
  for (const message of Object.values(secretErrors('bad name', secret + String.fromCharCode(0)))) assert.ok(!message.includes(secret));
});

test('repository token checks match the API and never repeat the token', () => {
  const token = 'ghp_hunter2TestToken0123456789';
  assert.equal(repoTokenErrors(token), '');
  assert.equal(repoTokenErrors(token, 'oauth2'), '');
  assert.ok(repoTokenErrors(''));
  assert.ok(repoTokenErrors('short'));
  assert.ok(repoTokenErrors('x'.repeat(1001)));
  assert.ok(repoTokenErrors(token + ' extra'));
  assert.ok(repoTokenErrors(token + String.fromCharCode(10)));
  assert.ok(repoTokenErrors(token, 'bad user'));
  for (const bad of [token + ' extra', token + String.fromCharCode(10)]) assert.ok(!repoTokenErrors(bad).includes('hunter2'));
});

test('auto-deploy is off unless chosen, and only a real change is sent', () => {
  const form = { ...emptyForm(), slug: 'shop', display_name: 'Shop' };
  assert.equal('auto_deploy' in createPayload(form), false);
  assert.equal(createPayload({ ...form, auto_deploy: true }).auto_deploy, true);
  const project = { slug: 'shop', display_name: 'Shop', port: 8080, health_path: '/healthz', readiness_path: '/readyz', replicas: 2,
    cpu_millicores: 250, memory_mib: 256, env: {}, check_path: '/', max_error_percent: 5, max_p95_ms: 1000, auto_deploy: false };
  const loaded = formFromProject(project);
  assert.equal(loaded.auto_deploy, false);
  assert.deepEqual(updatePayload({ ...project, version: 3 }, { ...loaded, auto_deploy: true }), { expected_version: 3, auto_deploy: true });
  assert.equal(updatePayload({ ...project, auto_deploy: true }, { ...loaded, auto_deploy: true }), null);
});
