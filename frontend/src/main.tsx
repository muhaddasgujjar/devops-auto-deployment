import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { api, ApiError } from './api';
import { label, tone, scanSummary, metricValue, observationSummary, freshnessName, short, relative, buildSteps, duration, ACTIVE_BUILD, deploySteps, ACTIVE_DEPLOY, auditTitle } from './presentation.mjs';
import type { Audit, Build, Data, Environment, Release, Recovery, Monitoring, Project, ProjectAudit, ProjectBuild, BuildLog, ProjectDeployment, ReleaseChecks, ProjectMember, ProjectSecret, RepoToken, AutoDeploy, Session } from './types';
import { emptyForm, formFromProject, validate, createPayload, updatePayload, serverErrors, secretErrors, repoTokenErrors } from './projectForm.mjs';
import './style.css';

const iconPaths: Record<string, ReactNode> = {
  grid: <><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></>,
  releases: <><path d="M12 3 3 8l9 5 9-5-9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/></>,
  build: <><path d="m14 6 4-3 3 3-3 4M13 7l4 4-9 9H4v-4l9-9Z"/><path d="m5 3 4 4M3 5l4 4"/></>,
  audit: <><rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2h6v2M9 9h6M9 13h6M9 17h4"/></>,
  arrow: <><path d="M5 12h14m-5-5 5 5-5 5"/></>,
  refresh: <><path d="M20 7V3l-3 3a8 8 0 1 0 2 11M20 3h-5"/></>,
  check: <path d="m5 12 4 4L19 6"/>,
  clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  shield: <><path d="m12 2 8 3v6c0 5-8 11-8 11S4 16 4 11V5l8-3Z"/><path d="m8 11 3 3 5-6"/></>,
  copy: <><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V3H3v13h5"/></>,
  search: <><circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/></>,
  chevron: <path d="m9 5 7 7-7 7"/>,
  back: <path d="M20 12H4m6-6-6 6 6 6"/>,
  logout: <><path d="M9 4H4v16h5M13 12h8m-4-4 4 4-4 4"/></>,
  key: <><circle cx="8" cy="8" r="5"/><path d="m12 12 9 9m-5-5 3-3m-6 0 3-3"/></>,
  lock: <><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V6a4 4 0 0 1 8 0v4"/></>,
  info: <><circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7v1"/></>,
  download: <><path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/></>,
  git: <><circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="5" r="2"/><path d="M6 7v10m12-10c0 6-12 3-12 8"/></>,
  folder: <><path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6Z"/></>,
  plus: <path d="M12 5v14M5 12h14"/>,
  close: <path d="M6 6l12 12M18 6 6 18"/>,
  edit: <><path d="M4 20h4L19 9l-4-4L4 16v4Z"/><path d="m13 7 4 4"/></>,
  empty: <><path d="m3 8 9-5 9 5v12H3V8Z"/><path d="M3 13h5l2 3h4l2-3h5"/></>,
};
function Icon({ name, className = '' }: { name: string; className?: string }) {
  return <svg className={`icon ${className}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{iconPaths[name] || iconPaths.info}</svg>;
}
function Brand() { return <span className="brand"><span className="brand-mark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 2 9 5v10l-9 5-9-5V7l9-5Z" fill="none" stroke="currentColor" strokeWidth="1.6"/><path d="m8 8 4-2 4 2v4l-4 2v4m0-4-4-2V8m4 2 4-2m-4 2L8 8" fill="none" stroke="currentColor" strokeWidth="1.4"/></svg></span>release<span className="brand-light">lab</span></span>; }
function Badge({ value, children }: { value: string; children?: ReactNode }) { return <span className={`badge ${tone(value)}`}><span className="dot"/>{children || label(value)}</span>; }
function Empty({ title, children }: { title: string; children?: ReactNode }) { return <div className="empty"><Icon name="empty"/><h3>{title}</h3><p>{children}</p></div>; }
function Code({ value, onCopy, full = false }: { value?: string | null; onCopy?: (value: string) => void; full?: boolean }) {
  if (!value) return <span className="not-recorded">Not recorded</span>;
  return <span className={`code-value ${full ? 'full' : ''}`}><code title={value}>{full ? value : short(value)}</code>{onCopy && <button className="icon-button" aria-label="Copy value" title="Copy value" onClick={() => onCopy(value)}><Icon name="copy"/></button>}</span>;
}
function date(value?: string | null) { return value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : 'Not recorded'; }
function useRoute() {
  const [route, setRoute] = useState(() => window.location.hash.slice(1) || '/');
  useEffect(() => { const update = () => setRoute(window.location.hash.slice(1) || '/'); window.addEventListener('hashchange', update); return () => window.removeEventListener('hashchange', update); }, []);
  return route;
}

function SignIn({ onSession, notice }: { onSession: (session: Session) => void; notice: string }) {
  const [key, setKey] = useState(''); const [error, setError] = useState(notice); const [busy, setBusy] = useState(false);
  const [github, setGithub] = useState(false);
  useEffect(() => { api<{ github: boolean }>('/auth/providers').then(p => setGithub(p.github)).catch(() => setGithub(false)); }, []);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (!key.trim() || busy) return;
    setBusy(true); setError(''); const supplied = key.trim(); setKey('');
    try { onSession(await api<Session>('/auth/session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: supplied }) })); }
    catch (failure) { setError(failure instanceof ApiError && failure.status === 401 ? 'That access key was not recognized.' : (failure as Error).message); }
    finally { setBusy(false); }
  }
  return <main className="login"><section className="login-story"><Brand/><div className="login-heading"><span className="eyebrow">THE DELIVERY CONSOLE</span><h1>Know what shipped.<br/><em>Understand why.</em></h1><p>A clear view of the release you want, the version serving traffic, and the evidence behind each decision.</p><div className="story-flow"><span><Icon name="git"/>Source</span><Icon name="arrow"/><span><Icon name="build"/>Build</span><Icon name="arrow"/><span><Icon name="shield"/>Observe</span></div></div><footer>Release visibility, grounded in evidence.<a className="site-link" href="/site/">About Release Lab</a></footer></section><section className="login-form-panel"><div className="mobile-brand"><Brand/></div><div className="login-form"><span className="login-lock"><Icon name="key"/></span><h2>Welcome to your release lab</h2><p>Sign in to inspect your environment.</p>{github && <><a className="button github-sign-in" href="/auth/github/start"><Icon name="git"/>Sign in with GitHub</a><p className="input-help">Only GitHub accounts an administrator has allowed can sign in.</p></>}<details className="key-sign-in" open={!github}><summary>{github ? 'Use an access key instead' : 'Access key'}</summary><form onSubmit={submit}><label htmlFor="access-key">Access key</label><input id="access-key" type="password" name="access-key" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} placeholder="Enter your access key" required aria-describedby="key-help"/><p id="key-help" className="input-help">Use the key issued for your role. Your access stays permission-scoped.</p>{error && <div className="form-error" role="alert"><Icon name="info"/>{error}</div>}<button className="button primary sign-in" disabled={busy || !key.trim()}>{busy ? 'Signing in…' : 'Sign in'}<Icon name="arrow"/></button></form></details><div className="login-foot"><Icon name="lock"/><span>This portal does not save your access key.</span></div></div><span className="login-version">RELEASE LAB / LOCAL WORKSPACE</span></section></main>;
}

function ReleaseTable({ releases }: { releases: Release[] }) {
  if (!releases.length) return <Empty title="No matching releases">Try another search or wait for a release observation.</Empty>;
  return <div className="table-scroll"><table><thead><tr><th>Release</th><th>Decision</th><th>Source</th><th>Scan evidence</th><th>Observed</th><th><span className="sr-only">Details</span></th></tr></thead><tbody>{releases.map(release => { const scan = scanSummary(release.artifact); return <tr key={release.id}><td><a className="release-link" href={`#/releases/${encodeURIComponent(release.id)}`}><span className="release-number">#{release.build.number}</span><span>{release.build.job}</span></a></td><td><Badge value={release.status}/></td><td><span className="source-cell"><Icon name="git"/><code title={release.build.source_commit}>{short(release.build.source_commit, 8)}</code></span></td><td><span className={`scan-label ${scan.tone}`}><Icon name="shield"/>{scan.text}</span></td><td><time title={date(release.observed_at)}>{relative(release.observed_at)}</time></td><td><a className="row-arrow" href={`#/releases/${encodeURIComponent(release.id)}`} aria-label={`View release ${release.build.number}`}><Icon name="chevron"/></a></td></tr>; })}</tbody></table></div>;
}

function Overview({ data, disconnected, onCopy }: { data: Data; disconnected: boolean; onCopy: (value: string) => void }) {
  const env = data.environment; const desired = env.desired; const stable = env.stable;
  const freshness = disconnected ? 'api_unavailable' : env.freshness;
  const synced = desired && stable && desired.id === stable.id;
  const blocked = data.releases.filter(r => ['rejected', 'readiness_aborted', 'inconclusive', 'telemetry_error', 'aborted'].includes(r.status)).length;
  return <><div className="page-heading"><div><span className="eyebrow">ENVIRONMENT / {env.name.toUpperCase()}</span><h1>Environment overview</h1><p>Desired state, serving state, and the decisions between them.</p></div><span className="environment-label"><span className="dot"/>{env.name}</span></div>
    <section className="environment-panel"><div className="panel-top"><div className="panel-title"><Icon name="releases"/><h2>{env.project}</h2><span className="subtle-tag">{env.name}</span></div><Badge value={freshness}>{freshnessName(freshness)}</Badge></div>{!desired && !env.stable_revision ? <Empty title="No release has been recorded">Your environment will appear here after an observation is received.</Empty> : <div className="state-comparison"><div className="release-state serving"><span className="state-caption"><span className={`state-indicator ${freshness !== 'current' ? 'historical-indicator' : ''}`}/>{freshness === 'current' ? 'SERVING TRAFFIC' : 'LAST RECORDED STABLE'}</span><div className="state-number">{stable ? `#${stable.build.number}` : 'Recorded revision'}<span>Stable release</span></div><div className="state-reference"><Icon name="git"/><Code value={stable?.build.source_commit || env.stable_revision?.split('-jenkins-')[0]} onCopy={onCopy}/></div><dl className="compact-meta"><div><dt>Pod hash</dt><dd><Code value={env.stable_hash}/></dd></div><div><dt>Last observed</dt><dd title={date(env.last_observed_at)}>{relative(env.last_observed_at)}</dd></div></dl></div><div className="state-link"><span className={synced ? 'link-confirmed' : 'link-pending'}><Icon name={synced ? 'check' : 'arrow'}/></span><span>{synced ? 'Same release' : 'Separate states'}</span></div><div className="release-state"><span className="state-caption">DESIRED CANDIDATE</span><div className="state-number">{desired ? `#${desired.build.number}` : 'Not recorded'}<span>{desired ? <Badge value={desired.status}/> : 'No candidate'}</span></div><div className="state-reference"><Icon name="git"/><Code value={desired?.build.source_commit} onCopy={onCopy}/></div><dl className="compact-meta"><div><dt>Environment Git</dt><dd><Code value={desired?.environment_commit}/></dd></div><div><dt>Candidate hash</dt><dd><Code value={desired?.candidate_hash}/></dd></div></dl></div></div>}<div className="panel-foot"><Icon name="clock"/><span>Observation: {date(env.last_observed_at)}</span><span className="foot-version">State version {env.version}</span></div></section>
    <div className="summary-grid"><div className="summary-item"><span>Recorded releases</span><strong>{data.releases.length}</strong><span>Latest release records</span></div><div className="summary-item"><span>Promotion blocked</span><strong>{blocked}<Icon name="shield"/></strong><span>Rejected or awaiting clear evidence</span></div><div className="summary-item"><span>Failed CI builds</span><strong>{data.builds.filter(b => b.result === 'FAILURE').length}</strong><span>Publication did not proceed</span></div><div className="summary-item"><span>Serving scan evidence</span><strong className="summary-text">{scanSummary(stable?.artifact).text}</strong><span>Reported findings; missing stays unknown</span></div></div>
    <section className="section-panel"><div className="section-heading"><div><h2>Recent releases</h2><p>Follow each candidate from source to decision.</p></div><a className="text-link" href="#/releases">View all releases <Icon name="arrow"/></a></div><ReleaseTable releases={data.releases.slice(0, 6)}/></section>
    <div className="principle"><Icon name="info"/><span>CI success records publication. Promotion is a separate controller decision.</span><span>Git → Argo CD → Rollouts</span></div></>;
}

function Releases({ releases }: { releases: Release[] }) {
  const [search, setSearch] = useState(''); const [filter, setFilter] = useState('all');
  const filtered = releases.filter(r => (filter === 'all' || r.status === filter) && `${r.build.number} ${r.build.source_commit} ${r.environment_commit} ${label(r.status)}`.toLowerCase().includes(search.toLowerCase()));
  return <><div className="page-heading"><div><span className="eyebrow">DELIVERY HISTORY</span><h1>Releases</h1><p>Inspect candidate decisions and the evidence retained for each release.</p></div><span className="record-count">{releases.length} records</span></div><section className="section-panel"><div className="table-toolbar"><label className="search-field"><Icon name="search"/><input aria-label="Search releases" placeholder="Search build, source or commit…" value={search} onChange={e => setSearch(e.target.value)}/></label><select aria-label="Filter release decision" value={filter} onChange={e => setFilter(e.target.value)}><option value="all">All decisions</option>{Array.from(new Set(releases.map(r => r.status))).map(status => <option key={status} value={status}>{label(status)}</option>)}</select></div><ReleaseTable releases={filtered}/><div className="table-footer">{filtered.length} matching records · latest 100 releases at most</div></section></>;
}

function BuildHistory({ builds, releases }: { builds: Build[]; releases: Release[] }) {
  const [search, setSearch] = useState('');
  const filtered = builds.filter(b => `${b.number} ${b.source_commit} ${b.job} ${b.result}`.toLowerCase().includes(search.toLowerCase()));
  return <><div className="page-heading"><div><span className="eyebrow">SUPPLY CHAIN</span><h1>Builds & artifacts</h1><p>CI outcomes and reported scan evidence, kept separate from promotion.</p></div></div><section className="section-panel"><div className="table-toolbar"><label className="search-field"><Icon name="search"/><input aria-label="Search builds" placeholder="Search build, source or result…" value={search} onChange={e => setSearch(e.target.value)}/></label><span className="subtle">{filtered.length} builds</span></div>{filtered.length ? <div className="table-scroll"><table><thead><tr><th>Build</th><th>CI result</th><th>Source</th><th>Scan evidence</th><th>SBOM</th><th>Release</th></tr></thead><tbody>{filtered.map(build => { const release = releases.find(r => r.build.id === build.id); const scan = scanSummary(build.artifact); return <tr key={build.id}><td><div className="release-link"><strong>#{build.number}</strong><span>{build.job}</span></div></td><td><Badge value={build.result}/></td><td><code title={build.source_commit}>{short(build.source_commit, 8)}</code></td><td><span className={`scan-label ${scan.tone}`}>{scan.text}</span></td><td>{build.artifact?.refs?.['sbom.json'] ? <span className="reference-present"><Icon name="check"/>Hash recorded</span> : <span className="not-recorded">Not recorded</span>}</td><td>{release ? <a className="text-link" href={`#/releases/${release.id}`}>View release <Icon name="arrow"/></a> : <span className="not-recorded">No release</span>}</td></tr>; })}</tbody></table></div> : <Empty title="No matching builds">Try another source or build number.</Empty>}<div className="table-footer">Latest 100 builds at most · scan results reflect recorded evidence</div></section></>;
}

function Details({ release, onCopy }: { release: Release; onCopy: (value: string) => void }) {
  const scan = scanSummary(release.artifact);
  function download() { const url = URL.createObjectURL(new Blob([JSON.stringify(release, null, 2)], { type: 'application/json' })); const a = document.createElement('a'); a.href = url; a.download = `release-${release.build.number}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
  return <><a href="#/releases" className="back-link"><Icon name="back"/>All releases</a><div className="page-heading"><div><span className="eyebrow">RELEASE EVIDENCE</span><h1>Release #{release.build.number} <Badge value={release.status}/></h1><p>{release.build.job} · observed {date(release.observed_at)}</p></div><button className="button secondary" onClick={download}><Icon name="download"/>Download record</button></div>
    <div className="detail-grid"><section className="section-panel"><div className="section-heading"><h2>Release identity</h2><Icon name="git"/></div><dl className="identity-list">{[['Source commit', release.build.source_commit], ['Environment Git', release.environment_commit], ['Candidate hash', release.candidate_hash], ['Registry image digest', release.artifact.image], ['Scanned image ID', release.artifact.scanned_image_id]].map(([name, value]) => <div key={name}><dt>{name}</dt><dd><Code value={value} full onCopy={onCopy}/></dd></div>)}</dl></section><section className="section-panel"><div className="section-heading"><h2>Supply-chain evidence</h2><Icon name="shield"/></div><div className="scan-focus"><span className={`scan-focus-icon ${scan.tone}`}><Icon name="shield"/></span><strong>{scan.text}</strong><p>{scan.tone === 'muted' ? 'A scan result is not present in this release record.' : 'Reported HIGH / CRITICAL findings for the recorded artifact.'}</p></div><div className="artifact-list">{Object.entries(release.artifact.refs || {}).map(([name, hash]) => <div key={name}><span>{name}</span><Code value={hash} onCopy={onCopy}/></div>)}{!Object.keys(release.artifact.refs || {}).length && <p className="subtle">No artifact hashes recorded.</p>}</div><div className="panel-note">Original scan and SBOM files remain in the CI archive. This view retains their recorded hashes.</div></section></div>
    <section className="section-panel"><div className="section-heading"><div><h2>Candidate analysis</h2><p>Results belong to this candidate, not an earlier release.</p></div></div>{release.analyses.length ? release.analyses.map(analysis => <div className="analysis" key={analysis.id}><div className="analysis-heading"><code>{analysis.name}</code><Badge value={analysis.phase}>{analysis.phase}</Badge></div><div className="metric-grid">{(analysis.data.metrics || []).map(metric => <div className="metric" key={metric.name}><span>{metric.name === 'candidate-error-ratio' ? 'HTTP error ratio' : metric.name === 'candidate-p95-latency' ? 'P95 latency' : metric.name}</span><strong>{metricValue(metric)}</strong><Badge value={metric.phase}>{metric.phase}</Badge>{metric.measurements?.at(-1)?.message && <details><summary>Provider message</summary><pre>{metric.measurements.at(-1)?.message}</pre></details>}</div>)}</div></div>) : <Empty title="No analysis result recorded">A readiness timeout can abort a candidate before analysis starts.</Empty>}</section>
    <section className="section-panel"><div className="section-heading"><div><h2>Stable-service observations</h2><p>Finite client samples, not a production availability guarantee.</p></div></div><div className="observations">{release.observations.map(observation => <article className={`observation ${observation.quality === 'excluded' ? 'excluded-observation' : ''}`} key={observation.id}><div className="observation-heading"><Badge value={observation.quality}>{observationSummary(observation)}</Badge><time>{date(observation.data.observed_at)}</time></div>{observation.quality === 'excluded' && <div className="observation-warning"><Icon name="info"/>{observation.data.exclusion_reason || 'This observation is excluded from acceptance.'}</div>}<div className="observation-stats"><div><span>Stable requests</span><strong>{observation.stable_requests || 'Not measured'}</strong></div><div><span>Non-200 responses</span><strong>{observation.stable_requests ? observation.stable_non_200 : 'Not measured'}</strong></div><div className="observation-revision"><span>Serving revision</span><Code value={observation.data.stable_revision} full onCopy={onCopy}/></div></div>{observation.data.availability_boundary && <p className="observation-boundary">{observation.data.availability_boundary}</p>}</article>)}{!release.observations.length && <Empty title="No client observations recorded"/>}</div></section></>;
}

function AuditTrail({ entries, allowed }: { entries: Audit[]; allowed: boolean }) {
  if (!allowed) return <><div className="page-heading"><div><span className="eyebrow">ACCOUNTABILITY</span><h1>Audit trail</h1></div></div><section className="section-panel"><div className="permission-empty"><Icon name="lock"/><h2>Admin access required</h2><p>Your role can inspect releases and builds. Audit records require an admin session.</p><a className="text-link" href="#/">Back to overview <Icon name="arrow"/></a></div></section></>;
  return <><div className="page-heading"><div><span className="eyebrow">ACCOUNTABILITY</span><h1>Audit trail</h1><p>Durable ingestion, state changes, and source availability.</p></div><span className="record-count">Latest {entries.length} events</span></div><section className="section-panel"><div className="audit-list">{entries.map(entry => <article key={entry.id} className="audit-entry"><div className={`audit-icon ${entry.action === 'source_unavailable' ? 'warn' : 'muted'}`}><Icon name={entry.action === 'source_unavailable' ? 'info' : 'audit'}/></div><div className="audit-content"><div><h3>{entry.action === 'source_unavailable' ? 'Source unavailable' : entry.action.startsWith('recovery_') ? entry.action.replaceAll('_', ' ') : entry.action === 'post_promotion_health' ? 'Serving health sampled' : 'Evidence received'}</h3><span className="subtle-tag">v{entry.version}</span></div><p><code>{entry.data.actor || 'Not recorded'}</code><span>·</span>{entry.data.source || 'Unknown source'}</p>{entry.data.detail && <p>{entry.data.detail}</p>}{entry.data.changes?.map((change, index) => <div key={index} className="audit-change"><span>Build #{change.build}</span><Badge value={change.status || 'unknown'}/><span>{change.state_applied ? 'State applied' : 'State unchanged'}</span>{change.quality === 'excluded' && <span className="excluded-text">Excluded observation</span>}</div>)}</div><time>{date(entry.created_at)}</time></article>)}{!entries.length && <Empty title="No audit records yet"/>}</div></section></>;
}

function Recoveries({ entries, onCopy }: { entries: Recovery[]; onCopy: (value: string) => void }) {
  return <><div className="page-heading"><div><span className="eyebrow">POST-PROMOTION PROTECTION</span><h1>Recovery history</h1><p>Serving health, accepted targets, and Git-authoritative outcomes.</p></div><span className="record-count">{entries.length} incidents</span></div>
    <div className="notice"><Icon name="info"/><div><strong>Recovery follows environment Git</strong><p>Three consecutive sampled health windows open an incident. Only verified healthy serving evidence closes it. Argo CD and Rollouts own deployment.</p></div></div>
    {!entries.length ? <section className="section-panel"><Empty title="No incidents recorded">Healthy or inconclusive observations do not imply a recovery occurred.</Empty></section> : entries.map(item => <section className="section-panel" key={item.id}><div className="section-heading"><div><h2>Incident {short(item.id, 8)}</h2><p>{date(item.created_at)} · {item.policy}</p></div><Badge value={item.phase}/></div>
      <div className="recovery-body"><div className="recovery-pair"><div><span className="eyebrow">AFFECTED RELEASE</span><h3><a className="text-link" href={`#/releases/${item.origin.id}`}>Build #{item.origin.build.number}<Icon name="arrow"/></a></h3><Code value={item.origin.artifact.image} full onCopy={onCopy}/></div><div><span className="eyebrow">ACCEPTED TARGET</span><h3>{item.target ? <a className="text-link" href={`#/releases/${item.target.id}`}>Build #{item.target.build.number}<Icon name="arrow"/></a> : 'No eligible target'}</h3><Code value={item.target?.artifact.image} full onCopy={onCopy}/></div></div>
      <dl className="identity-list"><div><dt>Original environment Git</dt><dd><Code value={item.base_commit} full onCopy={onCopy}/></dd></div><div><dt>Recovery environment Git</dt><dd><Code value={item.recovery_commit} full onCopy={onCopy}/></dd></div><div><dt>Outcome</dt><dd>{item.outcome?.replaceAll('_', ' ') || 'In progress'}</dd></div></dl>
      <details><summary>Trigger measurements</summary><div className="table-scroll"><table><thead><tr><th>Window end</th><th>Requests</th><th>Error ratio</th><th>P95 latency</th></tr></thead><tbody>{item.trigger.windows.map(window => <tr key={window.window_end}><td>{date(window.window_end)}</td><td>{window.data.requests.toFixed(1)}</td><td>{(100 * window.data.errors / window.data.requests).toFixed(2)}%</td><td>{window.data.p95_seconds.toFixed(4)} s</td></tr>)}</tbody></table></div></details>
      <ol className="recovery-timeline">{item.events.map(event => <li key={event.id}><Badge value={event.phase}/><time>{date(event.created_at)}</time>{event.data.outcome && <span>{event.data.outcome.replaceAll('_', ' ')}</span>}</li>)}</ol><p className="subtle">Last transition {date(item.updated_at)} · Independent finite HTTP verification is retained with the terminal event.</p></div></section>)}</>;
}

function MonitoringView({data}: {data: Data}) {
  const monitor=data.monitoring; const probeAvailable=monitor.fresh && monitor.probe?.telemetry_available;
  return <><div className="page-heading"><div><span className="eyebrow">SIGNALS & DELIVERY</span><h1>Monitoring</h1><p>Workload signals, release decisions and local notification receipts.</p></div><Badge value={probeAvailable ? 'current' : 'unavailable'}>{probeAvailable ? 'Prometheus available' : 'Probe unavailable or stale'}</Badge></div>
    <div className="summary-grid"><div className="summary-item"><span>Desired candidate</span><strong>#{data.environment.desired?.build.number || '—'}</strong><span>{data.environment.desired?.status || 'Unknown'}</span></div><div className="summary-item"><span>Recorded stable</span><strong>#{data.environment.stable?.build.number || '—'}</strong><span>{freshnessName(data.environment.freshness)}</span></div><div className="summary-item"><span>Active alerts</span><strong>{monitor.alerts.filter(x=>x.state==='firing').length}</strong><span>{monitor.policy.id}</span></div><div className="summary-item"><span>Local deliveries</span><strong>{monitor.notifications.filter(x=>x.state==='delivered').length}</strong><span>Latest 100 notifications</span></div></div>
    <section className="section-panel"><div className="section-heading"><div><h2>Alert history</h2><p>A workload signal does not imply a rejected candidate or a completed recovery.</p></div></div><div className="table-scroll"><table><thead><tr><th>Condition</th><th>State</th><th>Subject</th><th>Occurrence</th><th>Updated</th></tr></thead><tbody>{monitor.alerts.map(item=><tr key={item.id}><td>{label(item.kind)}</td><td><Badge value={item.state}/></td><td><code title={item.subject}>{short(item.subject,24)}</code></td><td>{item.generation}</td><td>{date(item.updated_at)}</td></tr>)}</tbody></table></div>{!monitor.alerts.length && <Empty title="No alert transitions recorded"/>}</section>
    <section className="section-panel"><div className="section-heading"><div><h2>Notification outbox</h2><p>Local receiver only · at most {monitor.policy.maximum_attempts} attempts · duplicate requests share one inbox receipt.</p></div></div><div className="table-scroll"><table><thead><tr><th>Alert transition</th><th>Delivery</th><th>Attempts</th><th>Created</th><th>Receipt recorded</th></tr></thead><tbody>{monitor.notifications.map(item=><tr key={item.id}><td>{label(item.payload.kind)} · {item.payload.state}</td><td><Badge value={item.state}/></td><td>{item.attempts}</td><td>{date(item.created_at)}</td><td>{item.delivered_at ? date(item.delivered_at) : 'Not acknowledged'}</td></tr>)}</tbody></table></div>{!monitor.notifications.length && <Empty title="No notifications queued"/>}</section><p className="subtle">Prometheus probe: {date(monitor.probe?.checked_at)}. Failed deliveries retry within the configured limit. The local inbox keeps one receipt per notification.</p></>;
}

// ---------------------------------------------------------------- Projects (settings only; no build/deploy yet)

type FormState = { slug: string; display_name: string; repository_url: string; branch: string; root_directory: string; start_command: string; auto_deploy: boolean; port: string; health_path: string; readiness_path: string;
  replicas: string; cpu_millicores: string; memory_mib: string; check_path: string; max_error_percent: string; max_p95_ms: string;
  env: { name: string; value: string }[] };
type FieldErrors = Record<string, string | string[] | undefined>;
const sized = (url: string) => url + (url.includes('?') ? '&' : '?') + 's=64';
// Anyone signed in with GitHub may create projects (and owns them); access keys need developer or admin.
const canCreate = (session: Session) => Boolean(session.user) || session.role === 'developer' || session.role === 'admin';

function writeHeaders(session: Session) { return { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf_token }; }

function Field({ id, label, help, error, children }: { id: string; label: string; help?: string; error?: string; children: ReactNode }) {
  return <div className={`field ${error ? 'has-error' : ''}`}>
    <label htmlFor={id}>{label}</label>
    {children}
    {error ? <span className="field-error" id={id + '-error'} role="alert">{error}</span> : help ? <span className="field-help">{help}</span> : null}
  </div>;
}

function ProjectEditor({ session, project, onSaved, onCancel, onExpired }: { session: Session; project?: Project; onSaved: (project: Project) => void; onCancel: () => void; onExpired: (message: string) => void }) {
  const creating = !project;
  const [form, setForm] = useState<FormState>(() => (project ? formFromProject(project) : emptyForm()) as FormState);
  const [errors, setErrors] = useState<FieldErrors>({}); const [attempted, setAttempted] = useState(false);
  const [busy, setBusy] = useState(false); const [banner, setBanner] = useState(''); const [conflict, setConflict] = useState(false);
  const set = (field: keyof FormState, value: string | boolean) => { const next = { ...form, [field]: value }; setForm(next); if (attempted) setErrors(validate(next, { creating })); };
  const setEnv = (rows: FormState['env']) => { const next = { ...form, env: rows }; setForm(next); if (attempted) setErrors(validate(next, { creating })); };
  const input = (field: keyof FormState, props: Record<string, unknown> = {}) => <input id={'project-' + field} value={form[field] as string}
    onChange={event => set(field, event.target.value)} aria-invalid={Boolean(errors[field])} aria-describedby={errors[field] ? `project-${field}-error` : undefined} {...props}/>;
  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    setAttempted(true); setBanner(''); setConflict(false);
    const found = validate(form, { creating }); setErrors(found);
    if (Object.keys(found).length) { setBanner('Fix the highlighted fields, then save again.'); return; }
    const body = creating ? createPayload(form) : updatePayload(project!, form);
    if (!body) { setBanner('Nothing changed.'); return; }
    setBusy(true);
    try {
      const saved = await api<Project>(creating ? '/projects' : `/projects/${encodeURIComponent(project!.slug)}`,
        { method: creating ? 'POST' : 'PATCH', headers: writeHeaders(session), body: JSON.stringify(body) });
      onSaved(saved);
    } catch (failure) {
      const error = failure as ApiError;
      if (error.status === 401) onExpired(error.message);
      else if (error.status === 422) { setErrors(serverErrors(error.detail)); setBanner('The service rejected some fields. Fix them and save again.'); }
      else if (error.status === 409) {
        setConflict(!creating);
        setBanner(creating ? 'A project with this name already exists. Choose another name.' : 'Your changes were not saved: someone else saved a newer version while you were editing.');
        if (creating) setErrors({ slug: 'This name is taken.' });
      }
      else setBanner(error.message);
    } finally { setBusy(false); }
  }
  const top = useRef<HTMLFormElement>(null);
  useEffect(() => { if (banner) top.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, [banner]);
  const envRowErrors = (errors.env_rows as string[] | undefined) || [];
  return <form ref={top} className="project-form" onSubmit={submit} noValidate>
    {banner && <div className="form-error" role="alert"><Icon name="info"/><span>{banner}{conflict && <> <button type="button" className="inline-link" onClick={onCancel}>Discard my changes and reload</button></>}</span></div>}
    {errors.form && <div className="form-error" role="alert"><Icon name="info"/><span>{errors.form as string}</span></div>}
    <fieldset><legend>Identity</legend><div className="form-grid">
      {creating
        ? <Field id="project-slug" label="Project name" help="Lowercase letters, digits and hyphens. Cannot be changed later." error={errors.slug as string}>{input('slug', { placeholder: 'shop-api', autoComplete: 'off', spellCheck: false, maxLength: 40 })}</Field>
        : <Field id="project-slug" label="Project name" help="Fixed after creation."><input id="project-slug" value={form.slug} disabled/></Field>}
      <Field id="project-display_name" label="Display name" error={errors.display_name as string}>{input('display_name', { placeholder: 'Shop API', maxLength: 80 })}</Field>
    </div></fieldset>
    <fieldset><legend>Source <span className="optional">optional</span></legend><div className="form-grid">
      <Field id="project-repository_url" label="Git repository (https)" help="Public https URL. Do not include tokens or passwords." error={errors.repository_url as string}>{input('repository_url', { placeholder: 'https://github.com/acme/shop-api.git', spellCheck: false, inputMode: 'url' })}</Field>
      <Field id="project-branch" label="Branch" error={errors.branch as string}>{input('branch', { placeholder: 'main', spellCheck: false })}</Field>
      <Field id="project-root_directory" label="App folder" help="Leave empty if the app is at the top of the repository. For a monorepo, the folder to build, such as apps/web." error={errors.root_directory as string}>{input('root_directory', { placeholder: 'apps/web', spellCheck: false, maxLength: 200 })}</Field>
      <Field id="project-start_command" label="Start command" help="Leave empty to detect it. Overrides the Procfile and package.json start script; $PORT is set. Ignored if the app has its own Dockerfile." error={errors.start_command as string}>{input('start_command', { placeholder: 'node dist/server.js', spellCheck: false, maxLength: 1000 })}</Field>
    </div>
      <label className="toggle auto-deploy-toggle"><input type="checkbox" checked={form.auto_deploy} onChange={event => set('auto_deploy', event.target.checked)}/>
        <span><strong>Deploy automatically</strong> when the branch gets a new commit. The platform checks the branch about once a minute, builds the new commit and, if the build succeeds, deploys it.</span></label>
    </fieldset>
    <fieldset><legend>Runtime</legend><div className="form-grid three">
      <Field id="project-port" label="Container port" help="1024–65535" error={errors.port as string}>{input('port', { inputMode: 'numeric' })}</Field>
      <Field id="project-health_path" label="Health check path" error={errors.health_path as string}>{input('health_path', { spellCheck: false })}</Field>
      <Field id="project-readiness_path" label="Readiness path" error={errors.readiness_path as string}>{input('readiness_path', { spellCheck: false })}</Field>
      <Field id="project-replicas" label="Replicas" help="1–5" error={errors.replicas as string}>{input('replicas', { inputMode: 'numeric' })}</Field>
      <Field id="project-cpu_millicores" label="CPU (millicores)" help="50–2000 · 1000 = 1 CPU" error={errors.cpu_millicores as string}>{input('cpu_millicores', { inputMode: 'numeric' })}</Field>
      <Field id="project-memory_mib" label="Memory (MiB)" help="64–2048" error={errors.memory_mib as string}>{input('memory_mib', { inputMode: 'numeric' })}</Field>
    </div></fieldset>
    <fieldset><legend>Release checks <span className="optional">after each deployment</span></legend>
      <p className="field-help">Requests are sent through the public address. Server errors (5xx) and timeouts count as failures; 4xx does not, unless nearly every request is refused. A version that breaks a limit is rolled back.</p>
      <div className="form-grid three">
      <Field id="project-check_path" label="Path to check" help="A page or endpoint real users hit" error={errors.check_path as string}>{input('check_path', { spellCheck: false })}</Field>
      <Field id="project-max_error_percent" label="Max errors (%)" help="0–50" error={errors.max_error_percent as string}>{input('max_error_percent', { inputMode: 'numeric' })}</Field>
      <Field id="project-max_p95_ms" label="Max p95 response (ms)" help="50–10000" error={errors.max_p95_ms as string}>{input('max_p95_ms', { inputMode: 'numeric' })}</Field>
    </div></fieldset>
    <fieldset><legend>Environment variables <span className="optional">non-secret only</span></legend>
      <p className="field-help">Stored in plain text. Names that look like secrets (PASSWORD, TOKEN, API_KEY…) are refused.</p>
      {errors.env && <span className="field-error" role="alert">{errors.env as string}</span>}
      <div className="env-rows">{form.env.map((row, index) => <div className={`env-row ${envRowErrors[index] ? 'has-error' : ''}`} key={index}>
        <input aria-label={`Variable ${index + 1} name`} placeholder="LOG_LEVEL" value={row.name} spellCheck={false} aria-invalid={Boolean(envRowErrors[index])}
          onChange={event => setEnv(form.env.map((r, i) => i === index ? { ...r, name: event.target.value.toUpperCase() } : r))}/>
        <input aria-label={`Variable ${index + 1} value`} placeholder="info" value={row.value}
          onChange={event => setEnv(form.env.map((r, i) => i === index ? { ...r, value: event.target.value } : r))}/>
        <button type="button" className="icon-button" aria-label={`Remove variable ${index + 1}`} title="Remove" onClick={() => setEnv(form.env.filter((_, i) => i !== index))}><Icon name="close"/></button>
        {envRowErrors[index] && <span className="field-error" role="alert">{envRowErrors[index]}</span>}
      </div>)}</div>
      <button type="button" className="button secondary" disabled={form.env.length >= 50} onClick={() => setEnv([...form.env, { name: '', value: '' }])}><Icon name="plus"/>Add variable</button>
    </fieldset>
    <div className="form-actions"><button type="button" className="button secondary" onClick={onCancel} disabled={busy}>Cancel</button>
      <button type="submit" className="button primary" disabled={busy}>{busy ? 'Saving…' : creating ? 'Create project' : 'Save changes'}</button></div>
  </form>;
}

function ProjectList({ session, onExpired }: { session: Session; onExpired: (message: string) => void }) {
  const [projects, setProjects] = useState<Project[] | null>(null); const [error, setError] = useState('');
  const [search, setSearch] = useState(''); const [archived, setArchived] = useState(false);
  useEffect(() => {
    const active = new AbortController();
    api<Project[]>('/projects?include_archived=true', { signal: active.signal }).then(setProjects).catch(failure => {
      if ((failure as Error).name === 'AbortError') return;
      if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message);
    });
    return () => active.abort();
  }, [onExpired]);
  const shown = (projects || []).filter(p => (archived || p.state === 'active') && `${p.slug} ${p.display_name} ${p.repository_url || ''}`.toLowerCase().includes(search.toLowerCase()));
  return <>
    <div className="page-heading"><div><span className="eyebrow">ONBOARDING</span><h1>Projects</h1><p>Applications registered for delivery and their runtime settings.</p></div>
      {canCreate(session) && <a className="button primary" href="#/projects/new"><Icon name="plus"/>New project</a>}</div>
    <div className="notice"><Icon name="info"/><div><strong>From repository to running app</strong><p>Register a public Git repository, then build and deploy it from the project page. No Dockerfile? Node.js, Python and static sites are detected and built automatically.</p></div></div>
    {error ? <section className="section-panel"><Empty title="Projects are unavailable">{error}</Empty></section> : !projects ? <div className="skeleton" aria-label="Loading projects"><span/><span/><span/></div> :
    <section className="section-panel">
      <div className="table-toolbar"><label className="search-field"><Icon name="search"/><input aria-label="Search projects" placeholder="Search name or repository…" value={search} onChange={event => setSearch(event.target.value)}/></label>
        <label className="toggle"><input type="checkbox" checked={archived} onChange={event => setArchived(event.target.checked)}/>Show archived</label></div>
      {!shown.length ? <Empty title={projects.length ? 'No matching projects' : 'No projects yet'}>{projects.length ? 'Try another search or show archived projects.' : canCreate(session) ? 'Create the first project to register an application.' : 'A developer or admin can register the first project.'}</Empty> :
      <div className="table-scroll"><table><thead><tr><th>Project</th><th>State</th><th>Source</th><th>Runtime</th><th>Version</th><th>Updated</th><th><span className="sr-only">Details</span></th></tr></thead>
        <tbody>{shown.map(p => <tr key={p.slug}>
          <td><a className="release-link" href={`#/projects/${p.slug}`}><strong>{p.display_name}</strong><span>{p.slug}</span></a></td>
          <td><Badge value={p.state}/></td>
          <td>{p.repository_url ? <span className="code-value"><code title={p.repository_url}>{p.repository_url.replace(/^https:\/\//, '')}</code> · {p.branch}</span> : <span className="not-recorded">No source yet</span>}</td>
          <td>:{p.port} · {p.replicas}× {p.cpu_millicores}m / {p.memory_mib}Mi</td>
          <td>v{p.version}</td><td><time title={date(p.updated_at)}>{relative(p.updated_at)}</time></td>
          <td><a className="row-link" href={`#/projects/${p.slug}`} aria-label={`View project ${p.slug}`}><Icon name="chevron"/></a></td>
        </tr>)}</tbody></table></div>}
      <div className="table-footer">{shown.length} of {projects.length} projects</div>
    </section>}
  </>;
}

function ProjectDetail({ session, slug, onExpired, onToast }: { session: Session; slug: string; onExpired: (message: string) => void; onToast: (message: string) => void }) {
  const [project, setProject] = useState<Project | null>(null); const [error, setError] = useState(''); const [editing, setEditing] = useState(false);
  const [history, setHistory] = useState<ProjectAudit[] | null>(null); const [confirm, setConfirm] = useState(''); const [archiving, setArchiving] = useState(false); const [archiveError, setArchiveError] = useState('');
  const load = useCallback(async () => {
    setError('');
    try {
      const loaded = await api<Project>(`/projects/${encodeURIComponent(slug)}`); setProject(loaded);
      if (loaded.access?.can_own) setHistory(await api<ProjectAudit[]>(`/projects/${encodeURIComponent(slug)}/audit`));
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message);
      else setError(failure instanceof ApiError && (failure.status === 404 || failure.status === 422) ? 'This project does not exist.' : (failure as Error).message);
    }
  }, [slug, onExpired]);
  useEffect(() => { void load(); }, [load]);
  async function archive() {
    if (!project || confirm !== project.slug || archiving) return;
    setArchiving(true); setArchiveError('');
    try {
      await api<Project>(`/projects/${encodeURIComponent(project.slug)}/archive`, { method: 'POST', headers: writeHeaders(session), body: JSON.stringify({ expected_version: project.version }) });
      setConfirm(''); onToast('Project archived'); await load();
    } catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setArchiveError((failure as Error).message); }
    finally { setArchiving(false); }
  }
  const back = <a href="#/projects" className="back-link"><Icon name="back"/>All projects</a>;
  if (error) return <>{back}<section className="section-panel"><Empty title="Project unavailable">{error}</Empty></section></>;
  if (!project) return <>{back}<div className="skeleton" aria-label="Loading project"><span/><span/></div></>;
  const active = project.state === 'active';
  const rows: [string, ReactNode][] = [
    ['Repository', project.repository_url ? <code>{project.repository_url}</code> : <span className="not-recorded">No source yet</span>], ['Branch', project.branch || '—'],
    ['App folder', project.root_directory ? <code>{project.root_directory}/</code> : 'Repository root'],
    ['Start command', project.start_command ? <code>{project.start_command}</code> : 'Detected automatically'],
    ['Deploy automatically', project.auto_deploy ? 'On, when the branch gets a new commit' : 'Off'],
    ['Container port', project.port], ['Health check path', <code>{project.health_path}</code>], ['Readiness path', <code>{project.readiness_path}</code>],
    ['Replicas', project.replicas], ['CPU', `${project.cpu_millicores} millicores`], ['Memory', `${project.memory_mib} MiB`],
    ['Release check', `GET ${project.check_path} · ≤ ${project.max_error_percent}% errors · p95 ≤ ${project.max_p95_ms} ms`],
    ['Created', `${date(project.created_at)} · ${project.created_by}`], ['Last change', `${date(project.updated_at)} · ${project.updated_by}`],
  ];
  return <>{back}
    <div className="page-heading"><div><span className="eyebrow">PROJECT · v{project.version}</span><h1>{project.display_name} <Badge value={project.state}/></h1><p><code>{project.slug}</code></p></div>
      {project.access?.can_develop && active && !editing && <button className="button secondary" onClick={() => setEditing(true)}><Icon name="edit"/>Edit settings</button>}</div>
    {!active && <div className="notice"><Icon name="lock"/><div><strong>Archived</strong><p>Archived projects are read-only. The name stays reserved so history remains unambiguous.</p></div></div>}
    {editing ? <section className="section-panel"><div className="section-heading"><div><h2>Edit settings</h2><p>Only changed fields are sent. If someone else saved in the meantime, you will be asked to reload.</p></div></div>
      <ProjectEditor session={session} project={project} onExpired={onExpired} onCancel={() => { setEditing(false); void load(); }}
        onSaved={saved => { setProject(saved); setEditing(false); onToast('Project saved'); void load(); }}/></section> :
    <div className="detail-grid">
      <section className="section-panel"><div className="section-heading"><h2>Settings</h2><Icon name="build"/></div>
        <dl className="identity-list">{rows.map(([term, value]) => <div key={term}><dt>{term}</dt><dd>{value}</dd></div>)}</dl></section>
      <section className="section-panel"><div className="section-heading"><div><h2>Environment variables</h2><p>Non-secret configuration passed to the application.</p></div></div>
        {Object.keys(project.env).length
          ? <dl className="identity-list">{Object.entries(project.env).sort(([a], [b]) => a.localeCompare(b)).map(([name, value]) => <div key={name}><dt><code>{name}</code></dt><dd><code>{value || '(empty)'}</code></dd></div>)}</dl>
          : <Empty title="No variables">This project does not set any environment variables.</Empty>}</section>
    </div>}
    {!editing && <DeploymentsPanel session={session} project={project} onExpired={onExpired} onToast={onToast}/>}
    {!editing && project.auto_deploy && <AutoDeployStatus project={project} onExpired={onExpired}/>}
    {!editing && <BuildsPanel session={session} project={project} onExpired={onExpired} onToast={onToast}/>}
    {!editing && <RepoTokenPanel session={session} project={project} onExpired={onExpired} onToast={onToast} onChanged={() => void load()}/>}
    {!editing && <SecretsPanel session={session} project={project} onExpired={onExpired} onToast={onToast} onChanged={() => void load()}/>}
    {!editing && <MembersPanel session={session} project={project} onExpired={onExpired} onToast={onToast} onChanged={() => void load()}/>}
    {project.access?.can_own && history && <section className="section-panel"><div className="section-heading"><div><h2>Change history</h2><p>Every change with who made it. Owners only.</p></div></div>
      <div className="audit-list">{history.map(entry => <article key={entry.id} className="audit-entry"><time>{date(entry.created_at)}</time><div>
        <strong>{auditTitle(entry)} · v{entry.version}</strong> <span className="subtle">{entry.actor}</span>
        {entry.data.changes && <ul className="change-list">{Object.entries(entry.data.changes).map(([field, change]) => <li key={field}><code>{field}</code>: {JSON.stringify(change.from)} → {JSON.stringify(change.to)}</li>)}</ul>}
      </div></article>)}</div></section>}
    {project.access?.can_own && active && !editing && <section className="section-panel danger-zone"><div className="section-heading"><div><h2>Archive project</h2><p>Hides the project and makes it read-only. This cannot be undone from the portal.</p></div></div>
      <div className="danger-body"><label htmlFor="archive-confirm">Type <code>{project.slug}</code> to confirm</label>
        <div className="danger-row"><input id="archive-confirm" value={confirm} onChange={event => setConfirm(event.target.value)} autoComplete="off" spellCheck={false}/>
          <button className="button danger" disabled={confirm !== project.slug || archiving} onClick={() => void archive()}>{archiving ? 'Archiving…' : 'Archive project'}</button></div>
        {archiveError && <span className="field-error" role="alert">{archiveError}</span>}</div></section>}
  </>;
}

// ---------------------------------------------------------------- Project builds (source intake + container build)

const isActiveBuild = (build: ProjectBuild) => (ACTIVE_BUILD as string[]).includes(build.state);

function BuildsPanel({ session, project, onExpired, onToast }: { session: Session; project: Project; onExpired: (message: string) => void; onToast: (message: string) => void }) {
  const [builds, setBuilds] = useState<ProjectBuild[] | null>(null); const [error, setError] = useState(''); const [starting, setStarting] = useState(false);
  const load = useCallback(async () => {
    try { setBuilds(await api<ProjectBuild[]>(`/projects/${encodeURIComponent(project.slug)}/builds?limit=20`)); setError(''); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message); }
  }, [project.slug, onExpired]);
  useEffect(() => { void load(); }, [load]);
  const running = builds?.find(isActiveBuild);
  useEffect(() => { if (!running) return; const timer = setInterval(() => void load(), 3000); return () => clearInterval(timer); }, [running, load]);
  async function start() {
    setStarting(true); setError('');
    try {
      const build = await api<ProjectBuild>(`/projects/${encodeURIComponent(project.slug)}/builds`, { method: 'POST', headers: writeHeaders(session) });
      onToast(`Build #${build.number} queued`); window.location.hash = `/projects/${project.slug}/builds/${build.number}`;
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else { setError((failure as Error).message); void load(); }
    } finally { setStarting(false); }
  }
  const noSource = !project.repository_url;
  const develop = Boolean(project.access?.can_develop);
  const canBuild = develop && project.state === 'active' && !noSource && !running;
  return <section className="section-panel">
    <div className="section-heading"><div><h2>Builds</h2><p>Fetch the configured branch, build it into an image (with its Dockerfile, or a generated one for Node.js, Python and static sites), and scan it.</p></div>
      {develop && project.state === 'active' && <button className="button primary" disabled={!canBuild || starting} onClick={() => void start()}
        title={noSource ? 'Set a Git repository and branch first' : running ? `Build #${running.number} is still running` : 'Start a build'}><Icon name="build"/>{starting ? 'Starting…' : 'Build now'}</button>}</div>
    {noSource && <div className="notice inset"><Icon name="info"/><div><strong>No source configured</strong><p>Edit settings and add a Git repository and branch to build this project.</p></div></div>}
    {error && <div className="form-error inset" role="alert"><Icon name="info"/><span>{error}</span></div>}
    {!builds ? <div className="skeleton" aria-label="Loading builds"><span/></div> : !builds.length ? <Empty title="No builds yet">{noSource ? 'Add a source to start building.' : develop ? 'Use Build now to fetch and build the configured branch.' : 'A developer can start the first build.'}</Empty> :
    <div className="table-scroll"><table><thead><tr><th>Build</th><th>State</th><th>Commit</th><th>Image</th><th>Requested</th><th>Duration</th><th><span className="sr-only">Details</span></th></tr></thead>
      <tbody>{builds.map(build => <tr key={build.id}>
        <td><a className="release-link" href={`#/projects/${project.slug}/builds/${build.number}`}><strong>#{build.number}</strong><span>{build.branch}</span></a></td>
        <td><Badge value={build.state}/>{build.cancel_requested && isActiveBuild(build) && <span className="subtle"> stopping…</span>}</td>
        <td>{build.source_commit ? <code title={build.source_commit}>{short(build.source_commit, 10)}</code> : <span className="not-recorded">—</span>}</td>
        <td>{build.image ? <code title={build.image}>{build.image.split('/').pop()}</code> : <span className="not-recorded">—</span>}</td>
        <td><time title={date(build.requested_at)}>{relative(build.requested_at)}</time><span className="subtle"> · {build.requested_by.split(':').slice(0, 2).join(':')}</span></td>
        <td>{duration(build.started_at, build.finished_at)}</td>
        <td><a className="row-link" href={`#/projects/${project.slug}/builds/${build.number}`} aria-label={`View build ${build.number}`}><Icon name="chevron"/></a></td>
      </tr>)}</tbody></table></div>}
  </section>;
}

function BuildDetail({ session, slug, number, onExpired, onToast }: { session: Session; slug: string; number: number; onExpired: (message: string) => void; onToast: (message: string) => void }) {
  const [build, setBuild] = useState<ProjectBuild | null>(null); const [lines, setLines] = useState<BuildLog['lines']>([]);
  const [error, setError] = useState(''); const [follow, setFollow] = useState(true); const [cancelling, setCancelling] = useState(false);
  const after = useRef(0); const logBox = useRef<HTMLDivElement>(null); const [develop, setDevelop] = useState(false);
  useEffect(() => { api<Project>(`/projects/${encodeURIComponent(slug)}`).then(p => setDevelop(Boolean(p.access?.can_develop) && p.state === 'active')).catch(() => setDevelop(false)); }, [slug]);
  const base = `/projects/${encodeURIComponent(slug)}/builds/${number}`;
  const poll = useCallback(async () => {
    try {
      const [current, log] = await Promise.all([api<ProjectBuild>(base), api<BuildLog>(`${base}/logs?after=${after.current}&limit=1000`)]);
      if (log.lines.length) { after.current = log.lines[log.lines.length - 1].seq; setLines(previous => [...previous, ...log.lines]); }
      setBuild(current); setError('');
      return isActiveBuild(current) || log.lines.length === 1000;
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message);
      else setError(failure instanceof ApiError && failure.status === 404 ? 'This build does not exist.' : (failure as Error).message);
      return false;
    }
  }, [base, onExpired]);
  useEffect(() => {
    let stopped = false; let timer: ReturnType<typeof setTimeout>;
    const loop = async () => { const again = await poll(); if (!stopped && again) timer = setTimeout(loop, 2000); };
    void loop(); return () => { stopped = true; clearTimeout(timer); };
  }, [poll]);
  useEffect(() => { if (follow && logBox.current) logBox.current.scrollTop = logBox.current.scrollHeight; }, [lines, follow]);
  async function cancel() {
    setCancelling(true);
    try { const updated = await api<ProjectBuild>(`${base}/cancel`, { method: 'POST', headers: writeHeaders(session) }); setBuild(updated); onToast(updated.state === 'cancelled' ? 'Build cancelled' : 'Cancellation requested'); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message); }
    finally { setCancelling(false); }
  }
  const back = <a href={`#/projects/${slug}`} className="back-link"><Icon name="back"/>{slug}</a>;
  if (error && !build) return <>{back}<section className="section-panel"><Empty title="Build unavailable">{error}</Empty></section></>;
  if (!build) return <>{back}<div className="skeleton" aria-label="Loading build"><span/><span/></div></>;
  const active = isActiveBuild(build);
  return <>{back}
    <div className="page-heading"><div><span className="eyebrow">BUILD · {slug}</span><h1>Build #{build.number} <Badge value={build.state}/></h1>
      <p>{build.branch} · requested {date(build.requested_at)} by {build.requested_by.split(':').slice(0, 2).join(':')} · {duration(build.started_at, build.finished_at)}</p></div>
      {develop && active && <button className="button secondary" disabled={cancelling || build.cancel_requested} onClick={() => void cancel()}>{build.cancel_requested ? 'Stopping…' : cancelling ? 'Cancelling…' : 'Cancel build'}</button>}</div>
    {error && <div className="form-error" role="alert"><Icon name="info"/><span>{error}</span></div>}
    <ol className="build-steps" aria-label="Build progress">{buildSteps(build).map(({ step, status }) =>
      <li key={step} className={`step ${status}`}><span className="step-dot" aria-hidden="true">{status === 'done' ? <Icon name="check"/> : status === 'failed' ? '!' : ''}</span>
        <span>{step === 'succeeded' ? 'Image ready' : label(step)}</span><span className="sr-only"> — {status}</span></li>)}</ol>
    {build.state === 'failed' && <div className="failure-card" role="alert"><Icon name="info"/><div><strong>Failed while {label(build.failure_stage || '').toLowerCase()}</strong><p>{build.failure_reason}</p></div></div>}
    {build.state === 'cancelled' && <div className="notice"><Icon name="info"/><div><strong>Cancelled</strong><p>This build was stopped before it finished. Start a new build when ready.</p></div></div>}
    {build.state === 'succeeded' && <div className="success-card"><Icon name="check"/><div><strong>Image built{build.scan ? ' and scanned' : ''}</strong><p>{build.image?.includes('@sha256:') ? 'This image is pinned by its registry digest and can be deployed.' : 'This image was not pushed to a registry, so it cannot be deployed. Configure the builder with a registry and push.'}</p></div>
      {develop && build.image?.includes('@sha256:') && <DeployButton session={session} slug={slug} build={build.number} onExpired={onExpired} onToast={onToast} onError={setError}/>}</div>}
    <div className="detail-grid">
      <section className="section-panel"><div className="section-heading"><h2>Source and image</h2><Icon name="git"/></div>
        <dl className="identity-list">{([['Repository', build.repository_url], ['Branch', build.branch], ['Commit', build.source_commit], ['Image', build.image], ['Image digest', build.image_digest]] as [string, string | null][]).map(([term, value]) =>
          <div key={term}><dt>{term}</dt><dd>{value ? <span className="code-value full"><code>{value}</code></span> : <span className="not-recorded">{active ? 'Not yet' : 'Not recorded'}</span>}</dd></div>)}</dl></section>
      <section className="section-panel"><div className="section-heading"><div><h2>Vulnerability scan</h2><p>HIGH and CRITICAL findings block the build.</p></div><Icon name="shield"/></div>
        {build.scan ? <><dl className="identity-list"><div><dt>Result</dt><dd><span className={`scan-label ${build.scan.critical + build.scan.high ? 'bad' : 'good'}`}>{build.scan.critical} critical · {build.scan.high} high</span></dd></div></dl>
          {build.scan.findings?.length ? <ul className="change-list scan-findings">{build.scan.findings.map(f => <li key={f.id + f.package}><strong>{f.severity}</strong> {f.id} in <code>{f.package}</code>{f.fixed ? ` — fixed in ${f.fixed}` : ' — no fix yet'}</li>)}</ul> : null}</>
          : <Empty title={active ? 'Not scanned yet' : 'No scan recorded'}>{active ? 'The scan runs after the image is built.' : 'The build ended before scanning, or scanning is turned off on the builder.'}</Empty>}</section>
    </div>
    <section className="section-panel"><div className="section-heading"><div><h2>Build log</h2><p>{lines.length} of {build.log_lines} lines{active ? ' · updating live' : ''}</p></div>
      <label className="toggle"><input type="checkbox" checked={follow} onChange={event => setFollow(event.target.checked)}/>Follow output</label></div>
      <div className="build-log" ref={logBox} role="log" aria-live="off" tabIndex={0}>{lines.length ? lines.map(entry =>
        <div key={entry.seq} className={`log-line ${entry.stream}`}><span className="log-stage">{entry.stage}</span><span className="log-text">{entry.line}</span></div>)
        : <div className="log-line system"><span className="log-text">Waiting for the build worker…</span></div>}</div></section>
  </>;
}

// ---------------------------------------------------------------- Project deployments

const isActiveDeploy = (item: ProjectDeployment) => (ACTIVE_DEPLOY as string[]).includes(item.state);

async function startDeployment(session: Session, slug: string, build: number) {
  return api<ProjectDeployment>(`/projects/${encodeURIComponent(slug)}/deployments`,
    { method: 'POST', headers: writeHeaders(session), body: JSON.stringify({ build }) });
}

function DeployButton({ session, slug, build, label: text = 'Deploy this build', className = 'button primary', onExpired, onToast, onError }:
  { session: Session; slug: string; build: number; label?: string; className?: string; onExpired: (m: string) => void; onToast: (m: string) => void; onError: (m: string) => void }) {
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true); onError('');
    try { const item = await startDeployment(session, slug, build); onToast(`Deployment #${item.number} queued`); window.location.hash = `/projects/${slug}/deployments/${item.number}`; }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else onError((failure as Error).message); }
    finally { setBusy(false); }
  }
  return <button className={className} disabled={busy} onClick={() => void go()}><Icon name="arrow"/>{busy ? 'Starting…' : text}</button>;
}

function DeploymentsPanel({ session, project, onExpired, onToast }: { session: Session; project: Project; onExpired: (message: string) => void; onToast: (message: string) => void }) {
  const [items, setItems] = useState<ProjectDeployment[] | null>(null); const [error, setError] = useState('');
  const load = useCallback(async () => {
    try { setItems(await api<ProjectDeployment[]>(`/projects/${encodeURIComponent(project.slug)}/deployments?limit=20`)); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message); }
  }, [project.slug, onExpired]);
  useEffect(() => { void load(); }, [load]);
  const running = items?.find(isActiveDeploy);
  useEffect(() => { if (!running) return; const timer = setInterval(() => void load(), 3000); return () => clearInterval(timer); }, [running, load]);
  const live = items?.find(item => item.state === 'live');
  const write = Boolean(project.access?.can_develop) && project.state === 'active' && !running;
  return <section className="section-panel">
    <div className="section-heading"><div><h2>Deployments</h2><p>Each project runs in its own namespace. A failed update is rolled back to the live version automatically.</p></div></div>
    {error && <div className="form-error inset" role="alert"><Icon name="info"/><span>{error}</span></div>}
    {!items ? <div className="skeleton" aria-label="Loading deployments"><span/></div> : <>
      <div className={`live-card ${live ? 'is-live' : ''}`}>
        {live ? <><Badge value="live">Live now</Badge><div><strong>Deployment #{live.number} · build #{live.build_number}</strong>
          <span className="subtle">since {date(live.live_at)} · {live.settings.replicas} replica(s) on port {live.settings.port}</span>
          {live.url && <a className="public-link" href={live.url} target="_blank" rel="noopener noreferrer">{live.url} ↗</a>}
          <code title={live.image}>{live.image}</code></div>
          <a className="text-link" href={`#/projects/${project.slug}/deployments/${live.number}`}>Details <Icon name="arrow"/></a></>
          : <><Badge value="muted">Not deployed</Badge><div><strong>Nothing is serving yet</strong><span className="subtle">Open a successful build and choose “Deploy this build”.</span></div></>}
      </div>
      {running && <div className="notice inset"><Icon name="clock"/><div><strong>Deployment #{running.number} in progress</strong><p>{label(running.state)} build #{running.build_number}. <a className="text-link" href={`#/projects/${project.slug}/deployments/${running.number}`}>Follow it <Icon name="arrow"/></a></p></div></div>}
      {items.length ? <div className="table-scroll"><table><thead><tr><th>Deployment</th><th>State</th><th>Build</th><th>Outcome</th><th>Requested</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{items.map(item => <tr key={item.id}>
          <td><a className="release-link" href={`#/projects/${project.slug}/deployments/${item.number}`}><strong>#{item.number}</strong><span>settings v{item.settings_version}</span></a></td>
          <td><Badge value={item.state}/></td>
          <td><a className="text-link" href={`#/projects/${project.slug}/builds/${item.build_number}`}>#{item.build_number}</a></td>
          <td className="outcome-cell">{item.failure_reason ? <span title={item.failure_reason}>{item.diagnosis?.summary || item.failure_reason}</span> : item.state === 'live' ? 'Serving' : item.state === 'superseded' ? `Replaced ${relative(item.finished_at)}` : '—'}</td>
          <td><time title={date(item.requested_at)}>{relative(item.requested_at)}</time></td>
          <td>{write && item.state === 'superseded' && <DeployButton session={session} slug={project.slug} build={item.build_number} label="Redeploy" className="button secondary small" onExpired={onExpired} onToast={onToast} onError={setError}/>}</td>
        </tr>)}</tbody></table></div> : <Empty title="No deployments yet">Deploy a successful build to run this project.</Empty>}</>}
  </section>;
}

function ReleaseCheckCard({ checks }: { checks: ReleaseChecks }) {
  const errorOk = checks.error_percent <= checks.max_error_percent; const latencyOk = checks.p95_ms !== null && checks.p95_ms <= checks.max_p95_ms;
  return <section className="section-panel"><div className="section-heading"><div><h2>Release check</h2><p>{checks.requests} requests to <code>{checks.path}</code> through the public address.</p></div>
    <Badge value={checks.passed ? 'succeeded' : 'failed'}>{checks.passed ? 'Passed' : 'Failed'}</Badge></div>
    <div className="summary-grid check-grid">
      <div className="summary-item"><span>Errors</span><strong className={errorOk ? 'good' : 'bad'}>{checks.error_percent}%</strong><span>limit {checks.max_error_percent}% · {checks.errors} of {checks.requests}</span></div>
      <div className="summary-item"><span>p95 response</span><strong className={latencyOk ? 'good' : 'bad'}>{checks.p95_ms ?? '—'} ms</strong><span>limit {checks.max_p95_ms} ms</span></div>
      <div className="summary-item"><span>p50 response</span><strong>{checks.p50_ms ?? '—'} ms</strong><span>typical request</span></div>
      <div className="summary-item"><span>Status codes</span><strong className="summary-text">{Object.entries(checks.statuses).map(([k, v]) => `${k}×${v}`).join(' ')}</strong><span>responses seen</span></div>
    </div></section>;
}

function DeploymentDetail({ session, slug, number, onExpired }: { session: Session; slug: string; number: number; onExpired: (message: string) => void }) {
  const [item, setItem] = useState<ProjectDeployment | null>(null); const [lines, setLines] = useState<BuildLog['lines']>([]);
  const [error, setError] = useState(''); const after = useRef(0); const logBox = useRef<HTMLDivElement>(null);
  const base = `/projects/${encodeURIComponent(slug)}/deployments/${number}`;
  const poll = useCallback(async () => {
    try {
      const [current, log] = await Promise.all([api<ProjectDeployment>(base), api<BuildLog>(`${base}/logs?after=${after.current}&limit=1000`)]);
      if (log.lines.length) { after.current = log.lines[log.lines.length - 1].seq; setLines(previous => [...previous, ...log.lines]); }
      setItem(current); setError('');
      return isActiveDeploy(current) || log.lines.length === 1000;
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message);
      else setError(failure instanceof ApiError && failure.status === 404 ? 'This deployment does not exist.' : (failure as Error).message);
      return false;
    }
  }, [base, onExpired]);
  useEffect(() => {
    let stopped = false; let timer: ReturnType<typeof setTimeout>;
    const loop = async () => { const again = await poll(); if (!stopped && again) timer = setTimeout(loop, 2000); };
    void loop(); return () => { stopped = true; clearTimeout(timer); };
  }, [poll]);
  useEffect(() => { if (logBox.current) logBox.current.scrollTop = logBox.current.scrollHeight; }, [lines]);
  const back = <a href={`#/projects/${slug}`} className="back-link"><Icon name="back"/>{slug}</a>;
  if (error && !item) return <>{back}<section className="section-panel"><Empty title="Deployment unavailable">{error}</Empty></section></>;
  if (!item) return <>{back}<div className="skeleton" aria-label="Loading deployment"><span/><span/></div></>;
  const s = item.settings; const diagnosis = item.diagnosis;
  return <>{back}
    <div className="page-heading"><div><span className="eyebrow">DEPLOYMENT · {slug}</span><h1>Deployment #{item.number} <Badge value={item.state}/></h1>
      <p>Build <a className="text-link" href={`#/projects/${slug}/builds/${item.build_number}`}>#{item.build_number}</a> · requested {date(item.requested_at)} by {item.requested_by.split(':').slice(0, 2).join(':')} · {duration(item.started_at, item.finished_at)}</p></div></div>
    <ol className="build-steps" aria-label="Deployment progress">{deploySteps(item).map(({ step, status }) =>
      <li key={step} className={`step ${status}`}><span className="step-dot" aria-hidden="true">{status === 'done' ? <Icon name="check"/> : status === 'failed' ? '!' : ''}</span>
        <span>{step === 'live' ? 'Live' : label(step)}</span><span className="sr-only"> — {status}</span></li>)}</ol>
    {item.state === 'live' && <div className="success-card"><Icon name="check"/><div><strong>Live</strong><p>{s.replicas} replica(s) passed their health checks{item.checks ? ' and the release check' : ''}. {item.url ? <>Public address: <a className="public-link" href={item.url} target="_blank" rel="noopener noreferrer">{item.url} ↗</a></> : <>Reachable inside the cluster at <code>app.rl-{slug}:80</code>.</>}</p></div></div>}
    {item.checks && <ReleaseCheckCard checks={item.checks}/>}
    {item.state === 'superseded' && <div className="notice"><Icon name="info"/><div><strong>Replaced</strong><p>A newer deployment took over {relative(item.finished_at)}.</p></div></div>}
    {(item.state === 'failed' || item.state === 'rolled_back') && <div className={item.state === 'rolled_back' ? 'notice warn-card' : 'failure-card'} role="alert"><Icon name="info"/><div>
      <strong>{item.state === 'rolled_back' ? 'Rolled back — the previous version kept serving' : `Failed while ${label(item.failure_stage || '').toLowerCase()}`}</strong>
      <p>{item.failure_reason}</p></div></div>}
    {diagnosis && <section className="section-panel"><div className="section-heading"><div><h2>What went wrong</h2><p>Read from the cluster when the new version was not healthy.</p></div></div>
      <div className="diagnosis"><p className="diagnosis-summary">{diagnosis.summary}</p>
        {diagnosis.problems.length > 0 && <ul className="change-list">{diagnosis.problems.map((p, i) => <li key={i}><code>{p.pod}</code> · <strong>{p.kind.replace(/_/g, ' ')}</strong> — {p.message}</li>)}</ul>}
        {diagnosis.logs?.length ? <><h3>Last lines from the app</h3><div className="build-log compact">{diagnosis.logs.map((l, i) => <div key={i} className="log-line output"><span className="log-text">{l}</span></div>)}</div></> : null}</div></section>}
    <div className="detail-grid">
      <section className="section-panel"><div className="section-heading"><h2>Version</h2><Icon name="git"/></div>
        <dl className="identity-list">{([['Public address', item.url], ['Image', item.image], ['Namespace', `rl-${slug}`], ['Manifest', item.manifest_sha256 ? 'sha256:' + item.manifest_sha256 : null]] as [string, string | null][]).map(([t, v]) =>
          <div key={t}><dt>{t}</dt><dd>{v ? <span className="code-value full"><code>{v}</code></span> : <span className="not-recorded">Not yet</span>}</dd></div>)}</dl></section>
      <section className="section-panel"><div className="section-heading"><div><h2>Settings used</h2><p>Project settings v{item.settings_version}, frozen when requested.</p></div></div>
        <dl className="identity-list">{([['Port', s.port], ['Health / readiness', `${s.health_path} · ${s.readiness_path}`], ['Replicas', s.replicas], ['CPU / memory', `${s.cpu_millicores}m · ${s.memory_mib} MiB`], ['Environment variables', Object.keys(s.env).length ? Object.keys(s.env).sort().join(', ') : 'none']] as [string, ReactNode][]).map(([t, v]) =>
          <div key={t}><dt>{t}</dt><dd>{v}</dd></div>)}</dl></section>
    </div>
    <section className="section-panel"><div className="section-heading"><div><h2>Deployment log</h2><p>{lines.length} of {item.log_lines} lines{isActiveDeploy(item) ? ' · updating live' : ''}</p></div></div>
      <div className="build-log" ref={logBox} role="log" tabIndex={0}>{lines.length ? lines.map(entry =>
        <div key={entry.seq} className={`log-line ${entry.stream}`}><span className="log-stage">{entry.stage}</span><span className="log-text">{entry.line}</span></div>)
        : <div className="log-line system"><span className="log-text">Waiting for the deploy worker…</span></div>}</div></section>
  </>;
}


function MembersPanel({ session, project, onExpired, onToast, onChanged }: { session: Session; project: Project; onExpired: (message: string) => void; onToast: (message: string) => void; onChanged?: () => void }) {
  const [members, setMembers] = useState<ProjectMember[] | null>(null); const [error, setError] = useState('');
  const [login, setLogin] = useState(''); const [role, setRole] = useState<ProjectMember['role']>('developer'); const [busy, setBusy] = useState(false);
  const owner = Boolean(project.access?.can_own) && project.state === 'active';
  const base = `/projects/${encodeURIComponent(project.slug)}/members`;
  const load = useCallback(async () => {
    try { setMembers(await api<ProjectMember[]>(base)); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message); }
  }, [base, onExpired]);
  useEffect(() => { void load(); }, [load]);
  async function change(method: string, path: string, body?: unknown, done?: string) {
    setBusy(true); setError('');
    try { await api(path, { method, headers: writeHeaders(session), body: body ? JSON.stringify(body) : undefined }); if (done) onToast(done); await load(); onChanged?.(); return true; }
    catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message);
      else setError(failure instanceof ApiError && failure.status === 422 ? 'Enter a valid GitHub login.' : (failure as Error).message);
      return false;
    } finally { setBusy(false); }
  }
  async function add(event: FormEvent) {
    event.preventDefault(); const name = login.trim().replace(/^@/, '');
    if (name && await change('POST', base, { login: name, role }, `${name} added as ${role}`)) setLogin('');
  }
  const me = session.user?.login.toLowerCase();
  return <section className="section-panel">
    <div className="section-heading"><div><h2>Members</h2><p>Owners manage members and can archive. Developers edit, build and deploy. Viewers can only look.</p></div></div>
    {error && <div className="form-error inset" role="alert"><Icon name="info"/><span>{error}</span></div>}
    {!members ? <div className="skeleton" aria-label="Loading members"><span/></div> : members.length ? <ul className="member-list">{members.map(m =>
      <li key={m.login}>{m.avatar_url ? <img className="member-avatar" src={sized(m.avatar_url)} alt=""/> : <span className="member-avatar placeholder" aria-hidden="true">{m.login.slice(0, 1).toUpperCase()}</span>}
        <div className="member-name"><strong>{m.name || m.login}</strong><span className="subtle">@{m.login}{m.login.toLowerCase() === me ? ' · you' : ''}</span></div>
        {owner ? <select aria-label={`Role for ${m.login}`} value={m.role} disabled={busy} onChange={event => void change('PATCH', `${base}/${m.login}`, { role: event.target.value }, `${m.login} is now ${event.target.value}`)}>
            <option value="owner">Owner</option><option value="developer">Developer</option><option value="viewer">Viewer</option></select>
          : <Badge value={m.role === 'owner' ? 'succeeded' : 'muted'}>{m.role}</Badge>}
        {owner && <button className="icon-button" disabled={busy} aria-label={`Remove ${m.login}`} title="Remove from project" onClick={() => void change('POST', `${base}/${m.login}/remove`, undefined, `${m.login} removed`)}><Icon name="close"/></button>}
      </li>)}</ul> : <Empty title="No members">{session.user ? 'Only platform admins and access keys can see this project.' : 'This project was created with an access key; add people by their GitHub login.'}</Empty>}
    {owner && <form className="member-add" onSubmit={add}>
      <input aria-label="GitHub login to add" placeholder="GitHub login, e.g. octocat" value={login} onChange={event => setLogin(event.target.value)} spellCheck={false} autoComplete="off" maxLength={40}/>
      <select aria-label="Role for the new member" value={role} onChange={event => setRole(event.target.value as ProjectMember['role'])}><option value="developer">Developer</option><option value="viewer">Viewer</option><option value="owner">Owner</option></select>
      <button className="button primary" disabled={busy || !login.trim()}><Icon name="plus"/>Add member</button>
      <p className="field-help">People must have signed in once with GitHub before they can be added.</p></form>}
  </section>;
}

// Polled every 20 s while shown, so a new commit, build or waiting reason appears without a reload.
function AutoDeployStatus({ project, onExpired }: { project: Project; onExpired: (message: string) => void }) {
  const [status, setStatus] = useState<AutoDeploy | null>(null);
  const path = `/projects/${encodeURIComponent(project.slug)}/auto-deploy`;
  useEffect(() => {
    let alive = true;
    const load = () => api<AutoDeploy>(path).then(value => { if (alive) setStatus(value); })
      .catch(failure => { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); });
    void load(); const timer = window.setInterval(load, 20000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [path, onExpired]);
  if (!status) return null;
  return <div className={`notice inset auto-deploy-status ${status.error ? 'warning' : ''}`} role="status"><Icon name={status.error ? 'info' : 'refresh'}/><div>
    <strong>Deploying automatically from {project.branch}</strong>
    <p>{status.checked_at ? <>Checked {relative(status.checked_at)}{status.head_commit && <> · branch at <code>{short(status.head_commit, 12)}</code></>}
      {status.triggered_commit && <> · last started a build for <code>{short(status.triggered_commit, 12)}</code> {relative(status.triggered_at!)}</>}.</>
      : 'Waiting for the first check (about a minute).'}</p>
    {status.error && <p>{status.error}</p>}</div></div>;
}

// The token is write-only like secrets; only the build worker ever receives it, to clone the repository.
function RepoTokenPanel({ session, project, onExpired, onToast, onChanged }: { session: Session; project: Project; onExpired: (message: string) => void; onToast: (message: string) => void; onChanged?: () => void }) {
  const [state, setState] = useState<RepoToken | null>(null); const [error, setError] = useState('');
  const [open, setOpen] = useState(false); const [token, setToken] = useState(''); const [username, setUsername] = useState('');
  const [fieldError, setFieldError] = useState(''); const [busy, setBusy] = useState(false); const [confirming, setConfirming] = useState(false);
  const developer = Boolean(project.access?.can_develop) && project.state === 'active';
  const base = `/projects/${encodeURIComponent(project.slug)}/repository-token`;
  const load = useCallback(async () => {
    try { setState(await api<RepoToken>(base)); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message); }
  }, [base, onExpired]);
  useEffect(() => { void load(); }, [load]);
  function failed(failure: unknown) {
    if (failure instanceof ApiError && failure.status === 401) { onExpired(failure.message); return; }
    if (failure instanceof ApiError && failure.status === 503) { setError('Private repositories need secrets to be enabled on this platform. The operator must configure an encryption key.'); return; }
    if (failure instanceof ApiError && failure.status === 422 && Array.isArray(failure.detail)) {
      setFieldError((failure.detail as { message: string }[]).map(item => item.message).join(' ')); return;
    }
    setError((failure as Error).message);
  }
  async function save(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    const problem = repoTokenErrors(token, username); setFieldError(problem); setError('');
    if (problem) return;
    setBusy(true);
    try {
      const saved = await api<RepoToken & { replaced: boolean }>(base, { method: 'PUT', headers: writeHeaders(session),
        body: JSON.stringify({ token, ...(username.trim() ? { username: username.trim() } : {}) }) });
      onToast(saved.replaced ? 'Repository token replaced' : 'Repository token saved'); setToken(''); setUsername(''); setOpen(false); await load(); onChanged?.();
    } catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  async function remove() {
    setBusy(true); setError('');
    try { await api(`${base}/remove`, { method: 'POST', headers: writeHeaders(session) }); onToast('Repository token removed'); setConfirming(false); await load(); onChanged?.(); }
    catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  return <section className="section-panel" aria-labelledby="repo-token-heading">
    <div className="section-heading"><div><h2 id="repo-token-heading">Private repository</h2><p>A read-only access token lets builds clone a private repository. Only the build worker receives it; it is never passed to the app or the image.</p></div><Icon name="git"/></div>
    {error && <div className="form-error inset" role="alert"><Icon name="info"/><span>{error}</span></div>}
    {!state ? <div className="skeleton" aria-label="Loading repository access"><span/></div>
      : <ul className="member-list secret-list"><li><span className="member-avatar placeholder" aria-hidden="true"><Icon name={state.configured ? 'lock' : 'git'}/></span>
        <div className="member-name">{state.configured
          ? <><strong>Token saved</strong><span className="subtle">User {state.username} · set by {state.updated_by} · {date(state.updated_at!)}</span></>
          : <><strong>Public repository</strong><span className="subtle">Builds clone without credentials.</span></>}</div>
        {state.configured && <span className="secret-mask" aria-label="Token hidden">••••••••</span>}
        {developer && !open && (confirming
          ? <span className="confirm-inline"><span>Remove the token? Builds of a private repository will fail.</span>
              <button type="button" className="button danger small" disabled={busy} onClick={() => void remove()}>Remove</button>
              <button type="button" className="button secondary small" disabled={busy} onClick={() => setConfirming(false)}>Keep</button></span>
          : <><button type="button" className="button secondary small" disabled={busy} onClick={() => { setOpen(true); setFieldError(''); }}>{state.configured ? 'Replace' : 'Add token'}</button>
              {state.configured && <button type="button" className="icon-button" disabled={busy} aria-label="Remove repository token" title="Remove token" onClick={() => setConfirming(true)}><Icon name="close"/></button>}</>)}
      </li></ul>}
    {developer && open && <form className="secret-form" onSubmit={save} noValidate>
      <h3>{state?.configured ? 'Replace the repository token' : 'Add a repository token'}</h3>
      <div className="form-grid">
        <div className={`field ${fieldError ? 'has-error' : ''}`}><label htmlFor="repo-token">Access token</label>
          <input id="repo-token" type="password" value={token} onChange={event => setToken(event.target.value)} autoComplete="new-password" spellCheck={false}
            aria-invalid={Boolean(fieldError)} aria-describedby={fieldError ? 'repo-token-error' : 'repo-token-help'}/>
          {fieldError ? <span className="field-error" id="repo-token-error" role="alert">{fieldError}</span>
            : <span className="field-help" id="repo-token-help">On GitHub: a fine-grained token with read-only "Contents" access to this repository. Stored encrypted; you will not see it again.</span>}</div>
        <Field id="repo-username" label="Username (optional)" help="Leave empty for GitHub. GitLab: oauth2. Bitbucket: your username.">
          <input id="repo-username" value={username} onChange={event => setUsername(event.target.value)} placeholder="x-access-token" autoComplete="off" spellCheck={false} maxLength={100}/></Field>
      </div>
      <div className="form-actions"><button type="button" className="button secondary" onClick={() => { setOpen(false); setToken(''); setUsername(''); setFieldError(''); }}>Cancel</button>
        <button className="button primary" disabled={busy}><Icon name="lock"/>{busy ? 'Saving…' : 'Save token'}</button></div>
      <p className="subtle">The next build uses it. Builds already requested keep the token they started with.</p>
    </form>}
  </section>;
}

// Secrets are write-only: the API never returns a value, so this panel only lists names and who changed them.
function SecretsPanel({ session, project, onExpired, onToast, onChanged }: { session: Session; project: Project; onExpired: (message: string) => void; onToast: (message: string) => void; onChanged?: () => void }) {
  const [secrets, setSecrets] = useState<ProjectSecret[] | null>(null); const [error, setError] = useState('');
  const [name, setName] = useState(''); const [value, setValue] = useState(''); const [multiline, setMultiline] = useState(false);
  const [replacing, setReplacing] = useState(false); const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false); const [removing, setRemoving] = useState(''); const [pending, setPending] = useState(false);
  const [liveBuild, setLiveBuild] = useState<number | null>(null);
  const developer = Boolean(project.access?.can_develop) && project.state === 'active';
  const slug = encodeURIComponent(project.slug); const base = `/projects/${slug}/secrets`;
  const valueBox = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const load = useCallback(async () => {
    try {
      const [list, deployments] = await Promise.all([api<ProjectSecret[]>(base), api<ProjectDeployment[]>(`/projects/${slug}/deployments`)]);
      setSecrets(list); setLiveBuild(deployments.find(item => item.state === 'live')?.build_number ?? null);
    } catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError((failure as Error).message); }
  }, [base, slug, onExpired]);
  useEffect(() => { void load(); }, [load]);
  function failed(failure: unknown) {
    if (failure instanceof ApiError && failure.status === 401) { onExpired(failure.message); return; }
    if (failure instanceof ApiError && failure.status === 503) { setError('Secrets are not enabled on this platform. The operator must configure an encryption key.'); return; }
    if (failure instanceof ApiError && failure.status === 422 && Array.isArray(failure.detail)) {
      const fields: Record<string, string> = {};
      for (const item of failure.detail as { field?: string; message: string }[]) fields[String(item.field || '').includes('name') ? 'name' : 'value'] = item.message;
      setErrors(fields); return;
    }
    setError((failure as Error).message);
  }
  function startReplace(secret: string) {
    setName(secret); setValue(''); setReplacing(true); setErrors({}); setError('');
    window.setTimeout(() => valueBox.current?.focus(), 0);
  }
  function reset() { setName(''); setValue(''); setReplacing(false); setErrors({}); setMultiline(false); }
  async function save(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    const clean = name.trim();
    const found = secretErrors(clean, value, { existing: (secrets || []).map(s => s.name), replacing, env: project.env });
    setErrors(found); setError('');
    if (Object.keys(found).length) return;
    setBusy(true);
    try {
      const saved = await api<{ name: string; replaced: boolean }>(`${base}/${encodeURIComponent(clean)}`,
        { method: 'PUT', headers: writeHeaders(session), body: JSON.stringify({ value }) });
      onToast(saved.replaced ? `${clean} replaced` : `${clean} added`); reset(); setPending(true); await load(); onChanged?.();
    } catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  async function remove(secret: string) {
    setBusy(true); setError('');
    try { await api(`${base}/${encodeURIComponent(secret)}/remove`, { method: 'POST', headers: writeHeaders(session) }); onToast(`${secret} removed`); setRemoving(''); setPending(true); await load(); onChanged?.(); }
    catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  async function redeploy() {
    if (liveBuild === null) return;
    setBusy(true); setError('');
    try { const deployment = await startDeployment(session, project.slug, liveBuild); onToast(`Deployment #${deployment.number} queued`); window.location.hash = `/projects/${project.slug}/deployments/${deployment.number}`; }
    catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  const valueProps = { id: 'secret-value', ref: valueBox, value, autoComplete: 'new-password', spellCheck: false,
    'aria-invalid': Boolean(errors.value), 'aria-describedby': errors.value ? 'secret-value-error' : 'secret-value-help',
    onChange: (event: { target: { value: string } }) => setValue(event.target.value) };
  return <section className="section-panel" aria-labelledby="secrets-heading">
    <div className="section-heading"><div><h2 id="secrets-heading">Secrets</h2><p>Encrypted values passed to the app as environment variables. Nobody can read a value back, here or through the API.</p></div><Icon name="lock"/></div>
    {error && <div className="form-error inset" role="alert"><Icon name="info"/><span>{error}</span></div>}
    {pending && <div className="notice inset"><Icon name="info"/><div><strong>Applies on the next deployment</strong>
      <p>The running version keeps the values it started with.{liveBuild !== null && developer ? ' Redeploy the live build to use the new values now.' : ''}</p>
      {liveBuild !== null && developer && <button type="button" className="button secondary" disabled={busy} onClick={() => void redeploy()}><Icon name="arrow"/>Redeploy build #{liveBuild}</button>}</div></div>}
    {!secrets ? <div className="skeleton" aria-label="Loading secrets"><span/></div> : secrets.length ? <ul className="member-list secret-list">{secrets.map(secret =>
      <li key={secret.name}><span className="member-avatar placeholder" aria-hidden="true"><Icon name="lock"/></span>
        <div className="member-name"><strong><code>{secret.name}</code></strong><span className="subtle">Set by {secret.updated_by} · {date(secret.updated_at)}</span></div>
        <span className="secret-mask" aria-label="Value hidden">••••••••</span>
        {developer && (removing === secret.name
          ? <span className="confirm-inline"><span>Remove {secret.name}?</span>
              <button type="button" className="button danger small" disabled={busy} onClick={() => void remove(secret.name)}>Remove</button>
              <button type="button" className="button secondary small" disabled={busy} onClick={() => setRemoving('')}>Keep</button></span>
          : <><button type="button" className="button secondary small" disabled={busy} onClick={() => startReplace(secret.name)}>Replace</button>
              <button type="button" className="icon-button" disabled={busy} aria-label={`Remove ${secret.name}`} title="Remove secret" onClick={() => setRemoving(secret.name)}><Icon name="close"/></button></>)}
      </li>)}</ul> : <Empty title="No secrets">{developer ? 'Add a database URL, API token or signing key below.' : 'This project has no secrets.'}</Empty>}
    {developer && <form className="secret-form" onSubmit={save} noValidate>
      <h3>{replacing ? <>Replace <code>{name}</code></> : 'Add a secret'}</h3>
      <div className="form-grid">
        <Field id="secret-name" label="Name" help="UPPER_SNAKE_CASE, for example DATABASE_URL" error={errors.name}>
          <input id="secret-name" value={name} disabled={replacing} onChange={event => setName(event.target.value.toUpperCase())} placeholder="DATABASE_URL"
            autoComplete="off" spellCheck={false} maxLength={64} aria-invalid={Boolean(errors.name)} aria-describedby={errors.name ? 'secret-name-error' : undefined}/></Field>
        <div className={`field ${errors.value ? 'has-error' : ''}`}><label htmlFor="secret-value">Value</label>
          {multiline ? <textarea {...valueProps} rows={5} className="secret-textarea"/> : <input {...valueProps} type="password"/>}
          {errors.value ? <span className="field-error" id="secret-value-error" role="alert">{errors.value}</span>
            : <span className="field-help" id="secret-value-help">Up to 16 KiB. Stored encrypted; you will not see it again.</span>}
          <label className="toggle"><input type="checkbox" checked={multiline} onChange={event => setMultiline(event.target.checked)}/>Multi-line value (for example a PEM key)</label></div>
      </div>
      <div className="form-actions">{replacing && <button type="button" className="button secondary" onClick={reset}>Cancel</button>}
        <button className="button primary" disabled={busy}><Icon name={replacing ? 'edit' : 'plus'}/>{busy ? 'Saving…' : replacing ? 'Replace value' : 'Add secret'}</button></div>
    </form>}
  </section>;
}

function ProjectsView({ session, route, onExpired, onToast }: { session: Session; route: string; onExpired: (message: string) => void; onToast: (message: string) => void }) {
  const rest = route.slice('/projects'.length).replace(/^\//, '');
  if (rest === 'new') {
    if (!canCreate(session)) return <section className="section-panel"><div className="permission-empty"><Icon name="lock"/><h2>Developer access required</h2><p>Your role can view projects. Creating one requires a developer or admin session.</p><a className="text-link" href="#/projects">Back to projects <Icon name="arrow"/></a></div></section>;
    return <><a href="#/projects" className="back-link"><Icon name="back"/>All projects</a>
      <div className="page-heading"><div><span className="eyebrow">ONBOARDING</span><h1>New project</h1><p>Register an application. Defaults suit a small web service.</p></div></div>
      <section className="section-panel"><ProjectEditor session={session} onExpired={onExpired} onCancel={() => { window.location.hash = '/projects'; }}
        onSaved={saved => { onToast('Project created'); window.location.hash = `/projects/${saved.slug}`; }}/></section></>;
  }
  const deployRoute = rest.match(/^([a-z0-9-]+)\/deployments\/(\d+)$/);
  if (deployRoute) return <DeploymentDetail key={rest} session={session} slug={deployRoute[1]} number={Number(deployRoute[2])} onExpired={onExpired}/>;
  const buildRoute = rest.match(/^([a-z0-9-]+)\/builds\/(\d+)$/);
  if (buildRoute) return <BuildDetail key={rest} session={session} slug={buildRoute[1]} number={Number(buildRoute[2])} onExpired={onExpired} onToast={onToast}/>;
  if (rest) return <ProjectDetail key={rest} session={session} slug={decodeURIComponent(rest)} onExpired={onExpired} onToast={onToast}/>;
  return <ProjectList session={session} onExpired={onExpired}/>;
}

function App() {
  const [session, setSession] = useState<Session | null>(); const [notice, setNotice] = useState('');
  const [data, setData] = useState<Data | null>(null); const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState(''); const [logoutError, setLogoutError] = useState('');
  const controller = useRef<AbortController | null>(null); const generation = useRef(0); const route = useRoute();
  function expired(message: string) { generation.current++; controller.current?.abort(); setSession(null); setData(null); setError(''); setNotice(message); window.location.hash = '/'; }
  const refresh = useCallback(async () => {
    const requestId = ++generation.current; controller.current?.abort(); const active = new AbortController(); controller.current = active;
    setBusy(true);
    try {
      const identity = await api<Session>('/auth/session', { signal: active.signal });
      const [environment, releases, builds, recoveries, monitoring, audit] = await Promise.all([
        api<Environment>('/environment', { signal: active.signal }), api<Release[]>('/releases?limit=100', { signal: active.signal }),
        api<Build[]>('/builds?limit=100', { signal: active.signal }), api<Recovery[]>('/recoveries?limit=50', { signal: active.signal }), api<Monitoring>('/monitoring', { signal: active.signal }), identity.role === 'admin' ? api<Audit[]>('/audit?limit=100', { signal: active.signal }).catch(failure => { if (failure instanceof ApiError && failure.status === 403) return null; throw failure; }) : Promise.resolve(null),
      ]);
      if (requestId !== generation.current) return;
      setSession(identity); setData({ environment, releases, builds, recoveries, monitoring, audit: audit || [], auditAllowed: audit !== null, loadedAt: new Date().toISOString() }); setError('');
    } catch (failure) {
      if (requestId !== generation.current || (failure as Error).name === 'AbortError') return;
      if (failure instanceof ApiError && failure.status === 401) expired(failure.message);
      else setError((failure as Error).message);
    } finally { if (requestId === generation.current) setBusy(false); }
  }, []);
  // Stable identities: child pages use these in effect dependencies and must not refetch on every render.
  const onExpired = useCallback((message: string) => expired(message), []); // eslint-disable-line react-hooks/exhaustive-deps
  const onToast = useCallback((message: string) => setToast(message), []);
  useEffect(() => { api<Session>('/auth/session').then(setSession).catch(failure => { setSession(null); if (!(failure instanceof ApiError) || failure.status !== 401) setNotice('The API is unavailable. Start the service and try again.'); }); }, []);
  const signedIn = Boolean(session);
  useEffect(() => {
    if (!signedIn) return;
    void refresh();
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, 15000);
    const focus = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', focus);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', focus); generation.current++; controller.current?.abort(); };
  }, [signedIn, refresh]);
  useEffect(() => { if (toast) { const timer = setTimeout(() => setToast(''), 2500); return () => clearTimeout(timer); } }, [toast]);
  async function copy(value: string) { try { await navigator.clipboard.writeText(value); setToast('Copied to clipboard'); } catch { setToast('Copy is unavailable in this browser'); } }
  async function signOut() {
    if (!session) return;
    try { await api('/auth/session', { method: 'DELETE', headers: { 'X-CSRF-Token': session.csrf_token } }); expired(''); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) expired(''); else setLogoutError('Sign-out failed. Try again.'); }
  }
  if (session === undefined) return <main className="boot"><Brand/><p>Connecting to your release lab…</p></main>;
  if (!session) return <SignIn notice={notice} onSession={identity => { setNotice(''); setLogoutError(''); setSession(identity); setData(null); window.location.hash = '/'; }}/>;
  const view = route.startsWith('/projects') ? 'projects' : route.startsWith('/releases') ? 'releases' : route.startsWith('/builds') ? 'builds' : route.startsWith('/recoveries') ? 'recoveries' : route.startsWith('/monitoring') ? 'monitoring' : route.startsWith('/audit') ? 'audit' : 'overview';
  const detailId = route.startsWith('/releases/') ? route.slice('/releases/'.length) : undefined;
  const selected = detailId ? data?.releases.find(r => r.id === detailId) : null;
  const navigation = [['overview', 'Environment', 'grid', '/'], ['projects', 'Projects', 'folder', '/projects'], ['releases', 'Releases', 'releases', '/releases'], ['builds', 'Builds & artifacts', 'build', '/builds'], ['recoveries', 'Recovery history', 'shield', '/recoveries'], ['monitoring', 'Monitoring', 'grid', '/monitoring'], ['audit', 'Audit trail', 'audit', '/audit']];
  return <div className="app-shell"><a className="skip-link" href="#main-content" onClick={event => { event.preventDefault(); document.getElementById("main-content")?.focus(); }}>Skip to content</a><aside className="sidebar"><a href="#/" className="brand-link" aria-label="Release Lab overview"><Brand/></a><div className="workspace"><span className="workspace-icon">RL</span><div><strong>Release workspace</strong><span>Local environment</span></div><span className="workspace-square"/></div><span className="nav-label">WORKSPACE</span><nav aria-label="Workspace navigation">{navigation.map(([key, title, icon, path]) => <a key={key} href={'#' + path} className={view === key ? 'active' : ''} aria-label={title} aria-current={view === key ? 'page' : undefined}><Icon name={icon}/><span>{title}</span>{key === 'audit' && session.role !== 'admin' && <Icon name="lock" className="nav-lock"/>}</a>)}</nav><div className="sidebar-bottom"><span className="sidebar-info"><Icon name="shield"/><span>Evidence-led delivery<br/><small>Observe. Inspect. Understand.</small></span></span><div className="sidebar-version"><span className="dot"/>LOCAL RELEASE LAB</div></div></aside>
    <div className="main-shell"><header className="topbar"><div className="breadcrumb">Workspace<Icon name="chevron"/><strong>{data?.environment.project || 'Environment'}</strong></div><div className="topbar-actions"><span className="role-label"><Icon name="lock"/>{session.user ? (session.user.admin ? 'Platform admin' : 'Member') : session.role === 'read' ? 'Read access' : session.role === 'admin' ? 'Admin access' : 'Developer access'}</span>{session.user ? <span className="person" title={session.user.name || session.user.login}>{session.user.avatar_url ? <img className="avatar-img" src={sized(session.user.avatar_url)} alt=""/> : <span className="avatar">{session.user.login.slice(0, 2).toUpperCase()}</span>}<span className="person-login">@{session.user.login}</span></span> : <span className="avatar">{session.role.slice(0, 2).toUpperCase()}</span>}<button className="icon-button sign-out" title="Sign out" aria-label="Sign out" onClick={signOut}><Icon name="logout"/></button></div></header><main id="main-content" className="main-content" tabIndex={-1}><div className="utility-row"><span><span className={`dot ${error ? 'offline-dot' : ''}`}/>{error ? 'Refresh unavailable' : busy ? 'Refreshing records…' : data ? `Loaded ${relative(data.loadedAt)}` : 'Loading records…'}</span><button className="button refresh-button" disabled={busy} onClick={() => void refresh()}><Icon name="refresh" className={busy ? 'spinning' : ''}/>{busy ? 'Refreshing' : 'Refresh'}</button></div>{logoutError && <div className="notice error-notice" role="alert">{logoutError}</div>}{error && <div className="notice error-notice" role="alert"><Icon name="info"/><div><strong>Unable to refresh records</strong><p>{error}{data ? ` Last loaded ${date(data.loadedAt)}.` : ''}</p></div></div>}{view === 'projects' ? <ProjectsView session={session} route={route} onExpired={onExpired} onToast={onToast}/> : !data ? (error ? <Empty title="Records are unavailable">Check the API service, then use Refresh to retry.</Empty> : <div className="skeleton" aria-label="Loading environment"><span/><span/><span/></div>) : detailId ? selected ? <Details release={selected} onCopy={copy}/> : <Empty title="Release not in this view"><a className="text-link" href="#/releases">Back to the latest releases</a></Empty> : view === 'releases' ? <Releases releases={data.releases}/> : view === 'builds' ? <BuildHistory builds={data.builds} releases={data.releases}/> : view === 'recoveries' ? <Recoveries entries={data.recoveries} onCopy={copy}/> : view === 'monitoring' ? <MonitoringView data={data}/> : view === 'audit' ? <AuditTrail entries={data.audit} allowed={data.auditAllowed}/> : <Overview data={data} disconnected={Boolean(error)} onCopy={copy}/>}</main><footer className="app-footer"><span>Release Lab</span><span>Recorded evidence · Controller-owned delivery</span></footer></div>{toast && <div className="toast" role="status"><Icon name="check"/>{toast}</div>}</div>;
}

createRoot(document.getElementById('root')!).render(<App/>);
