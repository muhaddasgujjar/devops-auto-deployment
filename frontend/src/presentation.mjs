export const statusNames = {
  promoted: 'Promoted', rejected: 'Rejected', readiness_aborted: 'Readiness aborted',
  inconclusive: 'Inconclusive', telemetry_error: 'Telemetry error', aborted: 'Aborted',
  progressing: 'In progress', published: 'Published', SUCCESS: 'CI passed', FAILURE: 'CI failed',
  proposed: 'Proposed', applying: 'Applying', verifying: 'Verifying', recovered: 'Recovered', failed: 'Failed', superseded: 'Superseded',
  firing: 'Firing', resolved: 'Resolved', pending: 'Waiting to retry', leased: 'Delivering', delivered: 'Delivered', dead: 'Attempts exhausted',
  candidate_rejected: 'Candidate rejected', candidate_inconclusive: 'Candidate evidence inconclusive',
  post_promotion_incident: 'Post-promotion incident', recovery_failed: 'Recovery failed',
  observation_unavailable: 'Controller observation unavailable', monitor_unavailable: 'Monitoring worker unavailable',
  telemetry_unavailable: 'Prometheus unavailable', workload_signal: 'Workload signal',
  active: 'Active', archived: 'Archived',
  queued: 'Queued', fetching: 'Fetching source', building: 'Building image', scanning: 'Scanning', succeeded: 'Succeeded', cancelled: 'Cancelled',
  applying: 'Applying', live: 'Live', rolled_back: 'Rolled back', superseded: 'Superseded',
  attention: 'Needs attention', not_deployed: 'Not deployed', deploying: 'Deploying', healthy: 'Healthy', unhealthy: 'Not answering',
  restored: 'Previous version restored', not_restored: 'Restore failed', first_release_failed: 'First release failed', disabled: 'Disabled',
};

export function label(status) { return statusNames[status] || status || 'Unknown'; }
export function tone(status) {
  if (['promoted', 'SUCCESS', 'Successful', 'accepted', 'current', 'recovered', 'delivered', 'resolved', 'active', 'succeeded', 'live', 'healthy', 'restored'].includes(status)) return 'good';
  if (['rejected', 'readiness_aborted', 'aborted', 'FAILURE', 'Failed', 'failed', 'firing', 'dead', 'attention', 'unhealthy', 'not_restored', 'first_release_failed', 'disabled'].includes(status)) return 'bad';
  if (['inconclusive', 'telemetry_error', 'Error', 'Inconclusive', 'excluded', 'stale', 'unavailable', 'api_unavailable', 'historical', 'proposed', 'applying', 'verifying', 'queued', 'fetching', 'building', 'scanning', 'applying', 'rolled_back', 'deploying'].includes(status)) return 'warn';
  return 'muted';
}
export function scanSummary(artifact) {
  const value = artifact?.reported_high_critical;
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return { text: 'Not recorded', tone: 'muted' };
  return { text: `${value} high / critical`, tone: value === 0 ? 'good' : 'bad' };
}
export function metricValue(metric) {
  const values = metric?.measurements || [];
  const measurement = values.at(-1);
  if (!measurement) return 'Not measured';
  try {
    const parsed = JSON.parse(measurement.value);
    if (!Array.isArray(parsed) || parsed.length !== 1 || typeof parsed[0] !== 'number' || !Number.isFinite(parsed[0])) return 'No result';
    if (metric.name.includes('error-ratio')) return `${Number((parsed[0] * 100).toFixed(2))}%`;
    if (metric.name.includes('latency')) return `${Number(parsed[0].toFixed(4))} s`;
    return String(parsed[0]);
  } catch { return 'No result'; }
}
export function observationSummary(observation) {
  if (observation.quality === 'excluded') return 'Excluded from acceptance';
  if (!observation.stable_requests) return 'Not measured';
  if (observation.quality === 'accepted' && observation.stable_non_200 === 0) return 'Accepted sample';
  return observation.quality === 'historical' ? 'Historical sample' : 'Recorded sample';
}
export function freshnessName(value) {
  return { current: 'Current observation', stale: 'Observation stale', historical: 'Historical evidence',
    unavailable: 'Source unavailable', api_unavailable: 'API unavailable', unknown: 'State unknown' }[value] || 'State unknown';
}
export function short(value, size = 12) { return value ? value.slice(0, size) : 'Not recorded'; }
export function relative(value, now = Date.now()) {
  if (!value || !Number.isFinite(Date.parse(value))) return 'Not observed yet';
  const seconds = Math.max(0, Math.floor((now - Date.parse(value)) / 1000));
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export const BUILD_STEPS = ['queued', 'fetching', 'building', 'scanning', 'succeeded'];
export const ACTIVE_BUILD = ['queued', 'fetching', 'building', 'scanning'];
// Each step's status for the progress tracker: done, current, failed, skipped or pending.
export function buildSteps(build) {
  const reached = build.state === 'failed' ? build.failure_stage : build.state === 'cancelled' ? null : build.state;
  const index = BUILD_STEPS.indexOf(reached);
  return BUILD_STEPS.map((step, i) => {
    if (build.state === 'failed' && step === build.failure_stage) return { step, status: 'failed' };
    if (build.state === 'succeeded') return { step, status: step === 'scanning' && !build.scan ? 'skipped' : 'done' };
    if (build.state === 'cancelled') return { step, status: build.started_at || i === 0 ? (i === 0 ? 'done' : 'pending') : 'pending' };
    if (i < index) return { step, status: 'done' };
    if (i === index) return { step, status: build.state === 'failed' ? 'failed' : 'current' };
    return { step, status: 'pending' };
  });
}
export function duration(start, end, now = Date.now()) {
  if (!start) return '—';
  const seconds = Math.max(0, Math.round(((end ? Date.parse(end) : now) - Date.parse(start)) / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

export const DEPLOY_STEPS = ['queued', 'applying', 'verifying', 'live'];
export const ACTIVE_DEPLOY = ['queued', 'applying', 'verifying'];
export function deploySteps(item) {
  if (['live', 'superseded'].includes(item.state)) return DEPLOY_STEPS.map(step => ({ step, status: 'done' }));
  const failedAt = ['failed', 'rolled_back'].includes(item.state) ? item.failure_stage : null;
  const index = DEPLOY_STEPS.indexOf(failedAt || item.state);
  return DEPLOY_STEPS.map((step, i) => ({ step, status: i < index ? 'done' : i === index ? (failedAt ? 'failed' : 'current') : 'pending' }));
}

const auditActions = {
  project_created: () => 'Created', project_updated: () => 'Settings changed', project_archived: () => 'Archived',
  build_requested: d => `Build #${d.build} requested${d.branch ? ` (${d.branch})` : ''}`,
  build_cancel_requested: d => `Build #${d.build} cancellation requested`,
  deploy_requested: d => `Deployment #${d.deployment} requested (build #${d.build})`,
  member_added: d => `${d.login} added as ${d.role}`,
  member_role_changed: d => `${d.login} changed from ${d.previous} to ${d.role}`,
  member_removed: d => `${d.login} removed (was ${d.role})`,
  secret_added: d => `Secret ${d.name} added`,
  secret_changed: d => `Secret ${d.name} replaced`,
  secret_removed: d => `Secret ${d.name} removed`,
  repo_token_set: () => 'Repository token saved',
  repo_token_removed: () => 'Repository token removed',
};
/** Plain-language title for a project history entry; unknown actions show their raw name rather than a guess. */
export function auditTitle(entry) {
  const describe = auditActions[entry.action];
  return describe ? describe(entry.data || {}) : entry.action;
}

const accountActions = {
  signed_up: 'Account created', signed_in: 'Signed in', sign_in_failed: 'Sign-in failed', signed_out: 'Signed out',
  password_set: 'Password set', password_changed: 'Password changed', method_linked: 'Sign-in method connected',
  method_unlinked: 'Sign-in method disconnected', account_disabled: 'Account disabled', account_enabled: 'Account enabled',
};
const methodNames = { password: 'password', github: 'GitHub', google: 'Google', access_key: 'access key' };
/** Plain-language title for an account event, e.g. "Signed in with Google". */
export function accountEventTitle(entry) {
  const base = accountActions[entry.action] || entry.action;
  return entry.method && !['account_disabled', 'account_enabled'].includes(entry.action) ? `${base} · ${methodNames[entry.method] || entry.method}` : base;
}
/** "3 min", "2 h 5 min" for a number of seconds; null stays "—". */
export function seconds(value) {
  if (value === null || value === undefined) return '—';
  if (value < 60) return `${Math.round(value)} s`;
  if (value < 3600) return `${Math.round(value / 60)} min`;
  return `${Math.floor(value / 3600)} h ${Math.round((value % 3600) / 60)} min`;
}
