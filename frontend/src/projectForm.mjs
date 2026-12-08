// Client-side mirror of backend/contracts.py project rules. The API stays authoritative;
// this only lets people see mistakes before submitting.

export const RESERVED = ['release-demo', 'default', 'argocd', 'monitoring', 'jenkins', 'demo-dev', 'platform', 'system'];
export const DEFAULTS = { port: 8080, health_path: '/healthz', readiness_path: '/readyz', replicas: 2, cpu_millicores: 250, memory_mib: 256,
  check_path: '/', max_error_percent: 5, max_p95_ms: 1000 };
const SLUG = /^[a-z][a-z0-9-]{1,38}[a-z0-9]$/;
const PATH = /^\/[A-Za-z0-9._~/-]{0,200}$/;
const ENV_NAME = /^[A-Z_][A-Z0-9_]{0,63}$/;
const SECRET_LIKE = /(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|CREDENTIAL)/;
const RESERVED_ENV = /^(APP_REVISION|DEMO_MODE|DEMO_FAULT_FILE|KUBERNETES_.*)$/;
const LIMITS = { port: [1024, 65535], replicas: [1, 5], cpu_millicores: [50, 2000], memory_mib: [64, 2048], max_error_percent: [0, 50], max_p95_ms: [50, 10000] };

export function emptyForm() {
  return { slug: '', display_name: '', repository_url: '', branch: '', root_directory: '', start_command: '', auto_deploy: false,
    ...Object.fromEntries(Object.entries(DEFAULTS).map(([k, v]) => [k, String(v)])), env: [] };
}

// Mirrors check_root_directory in backend/contracts.py: '' means the repository root.
const FOLDER_SEGMENT = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$/;
export function normalFolder(value) {
  let folder = String(value || '').trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
  if (folder.startsWith('./')) folder = folder.slice(2);
  return folder === '.' ? '' : folder;
}
export function validFolder(value) {
  const folder = normalFolder(value);
  return folder === '' || (folder.length <= 200 && folder.split('/').every(part => FOLDER_SEGMENT.test(part)));
}

export function formFromProject(project) {
  return {
    slug: project.slug, display_name: project.display_name, repository_url: project.repository_url || '', branch: project.branch || '',
    root_directory: project.root_directory || '', start_command: project.start_command || '', auto_deploy: Boolean(project.auto_deploy),
    port: String(project.port), health_path: project.health_path, readiness_path: project.readiness_path,
    replicas: String(project.replicas), cpu_millicores: String(project.cpu_millicores), memory_mib: String(project.memory_mib),
    check_path: project.check_path ?? '/', max_error_percent: String(project.max_error_percent ?? 5), max_p95_ms: String(project.max_p95_ms ?? 1000),
    env: Object.entries(project.env || {}).map(([name, value]) => ({ name, value })),
  };
}

function integer(value) { return /^\d{1,6}$/.test(String(value).trim()) ? Number(value) : NaN; }

export function validRepository(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' && Boolean(parsed.hostname) && !parsed.username && !parsed.password && !url.includes('@')
      && !parsed.search && !parsed.hash && !/\s/.test(url) && parsed.pathname.length > 1 && url.length <= 500;
  } catch { return false; }
}

export function validBranch(branch) {
  return /^[A-Za-z0-9._/-]{1,200}$/.test(branch) && !branch.includes('..') && !branch.includes('//')
    && !/^[/.-]/.test(branch) && !/(\/|\.lock|\.)$/.test(branch);
}

// Returns { field: message } for every problem; empty object means the form can be submitted.
export function validate(form, { creating }) {
  const errors = {};
  if (creating) {
    if (!SLUG.test(form.slug)) errors.slug = 'Use 3–40 lowercase letters, digits or hyphens, starting with a letter and not ending with a hyphen.';
    else if (RESERVED.includes(form.slug) || form.slug.startsWith('kube-') || form.slug.includes('--')) errors.slug = 'This name is reserved by the platform.';
  }
  if (!form.display_name.trim()) errors.display_name = 'Enter a display name.';
  else if (form.display_name.length > 80) errors.display_name = 'Use at most 80 characters.';
  else if (form.display_name !== form.display_name.trim()) errors.display_name = 'Remove leading or trailing spaces.';
  const repo = form.repository_url.trim(), branch = form.branch.trim();
  if (repo || branch) {
    if (!repo) errors.repository_url = 'Enter the repository URL, or clear the branch.';
    else if (!validRepository(repo)) errors.repository_url = 'Use a plain https:// repository URL without credentials, query or fragment.';
    if (!branch) errors.branch = 'Enter the branch, or clear the repository URL.';
    else if (!validBranch(branch)) errors.branch = 'This is not a valid Git branch name.';
  }
  if (!validFolder(form.root_directory)) errors.root_directory = 'Use a folder inside the repository, such as apps/web (no "..", not starting with ".").';
  const command = String(form.start_command || '').trim();
  if (command.length > 1000 || /[\u0000-\u001f\u007f]/.test(command)) errors.start_command = 'Use one line under 1,000 characters.';
  for (const [field, [min, max]] of Object.entries(LIMITS)) {
    const value = integer(form[field]);
    if (!Number.isInteger(value) || value < min || value > max) errors[field] = `Enter a whole number from ${min} to ${max}.`;
  }
  for (const field of ['health_path', 'readiness_path', 'check_path'])
    if (!PATH.test(form[field])) errors[field] = 'Use an absolute path such as /healthz (letters, digits, . _ ~ / - only).';
  const names = new Set(); const envErrors = [];
  if (form.env.length > 50) errors.env = 'At most 50 environment variables are supported.';
  form.env.forEach((row, index) => {
    let message = '';
    if (!ENV_NAME.test(row.name)) message = 'Use UPPER_SNAKE_CASE, up to 64 characters.';
    else if (RESERVED_ENV.test(row.name)) message = 'This name is reserved by the platform.';
    else if (SECRET_LIKE.test(row.name)) message = 'Looks like a secret. Secrets are not stored in project settings.';
    else if (names.has(row.name)) message = 'Duplicate name.';
    else if (row.value.length > 4096 || row.value.includes('\0')) message = 'Value is too long.';
    names.add(row.name);
    if (message) envErrors[index] = message;
  });
  if (envErrors.length) errors.env_rows = envErrors;
  return errors;
}

export function toSettings(form) {
  const repo = form.repository_url.trim(), branch = form.branch.trim();
  return {
    display_name: form.display_name, repository_url: repo || null, branch: branch || null,
    root_directory: normalFolder(form.root_directory) || null, start_command: String(form.start_command || '').trim() || null,
    auto_deploy: Boolean(form.auto_deploy),
    port: integer(form.port), health_path: form.health_path, readiness_path: form.readiness_path,
    replicas: integer(form.replicas), cpu_millicores: integer(form.cpu_millicores), memory_mib: integer(form.memory_mib),
    check_path: form.check_path, max_error_percent: integer(form.max_error_percent), max_p95_ms: integer(form.max_p95_ms),
    env: Object.fromEntries(form.env.map(row => [row.name, row.value])),
  };
}

export function createPayload(form) {
  const settings = toSettings(form);
  const body = { slug: form.slug, ...settings };
  if (!settings.repository_url) { delete body.repository_url; delete body.branch; }
  if (!settings.root_directory) delete body.root_directory;
  if (!settings.start_command) delete body.start_command;
  if (!settings.auto_deploy) delete body.auto_deploy;
  return body;
}

// Only fields that actually changed, so concurrent edits to other fields are not silently reverted.
export function updatePayload(project, form) {
  const next = toSettings(form); const changes = {};
  for (const [key, value] of Object.entries(next)) {
    const before = key === 'auto_deploy' ? Boolean(project.auto_deploy) : project[key] ?? null;
    if (JSON.stringify(key === 'env' ? sortKeys(before || {}) : before) !== JSON.stringify(key === 'env' ? sortKeys(value) : value)) changes[key] = value;
  }
  if ('repository_url' in changes || 'branch' in changes) { changes.repository_url = next.repository_url; changes.branch = next.branch; }
  return Object.keys(changes).length ? { expected_version: project.version, ...changes } : null;
}

function sortKeys(object) { return Object.fromEntries(Object.entries(object).sort(([a], [b]) => a.localeCompare(b))); }

// Maps the API's [{field, message}] list onto form fields.
export function serverErrors(detail) {
  if (!Array.isArray(detail)) return {};
  const errors = {};
  for (const item of detail) {
    const field = String(item.field || 'body').split('.')[0];
    errors[field in DEFAULTS || ['slug', 'display_name', 'repository_url', 'branch', 'root_directory', 'start_command', 'env'].includes(field) ? field : 'form'] = item.message;
  }
  return errors;
}

// Mirrors check_secret_name / SecretSet in backend/contracts.py. Never echoes the value in a message.
export const SECRET_MAX_BYTES = 16 * 1024;
/**
 * @param {string} name @param {string} value
 * @param {{ existing?: string[], replacing?: boolean, env?: Record<string, string> }} [options]
 * @returns {Record<string, string>}
 */
export function secretErrors(name, value, { existing = [], replacing = false, env = {} } = {}) {
  const errors = {};
  if (!ENV_NAME.test(name)) errors.name = 'Use UPPER_SNAKE_CASE, starting with a letter or _, up to 64 characters.';
  else if (RESERVED_ENV.test(name) || name === 'PORT') errors.name = 'This name is reserved by the platform.';
  else if (name in env) errors.name = 'This name is already a plain environment variable. Remove it from the settings first.';
  else if (!replacing && existing.includes(name)) errors.name = 'This secret already exists. Use Replace to change its value.';
  else if (!replacing && existing.length >= 50) errors.name = 'A project can have at most 50 secrets.';
  const bytes = new TextEncoder().encode(value).length;
  if (!value) errors.value = 'Enter a value.';
  else if (bytes > SECRET_MAX_BYTES) errors.value = 'The value is larger than 16 KiB.';
  else if (value.includes('\0')) errors.value = 'The value cannot contain a NUL character.';
  return errors;
}

/**
 * Mirrors the API's RepoTokenSet rules. Returns '' when valid; the message never repeats the token.
 * @param {string} token @param {string} [username]
 * @returns {string}
 */
export function repoTokenErrors(token, username = '') {
  if (!token) return 'Paste the access token.';
  if (token.length < 8 || token.length > 1000) return 'The token must be 8 to 1000 characters.';
  if (/[\s\x00-\x1f\x7f]/.test(token)) return 'The token must be a single word without spaces or line breaks.';
  if (username.trim() && !/^[A-Za-z0-9._-]{1,100}$/.test(username.trim())) return 'The username uses letters, digits, dot, dash and underscore only.';
  return '';
}
