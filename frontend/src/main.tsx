import { useCallback, useEffect, useRef, useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { api, ApiError } from './api';
import { label, tone, short, relative, buildSteps, duration, ACTIVE_BUILD, deploySteps, ACTIVE_DEPLOY, auditTitle, accountEventTitle, seconds } from './presentation.mjs';
import type { Account, AccountRow, PlatformAudit, PlatformBuild, PlatformDeployment, PlatformHealth, PlatformOverview, Providers, Project, ProjectAudit, ProjectBuild, BuildLog, ProjectDeployment, ReleaseChecks, ProjectMember, ProjectSecret, RepoToken, AutoDeploy, Session } from './types';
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
  user: <><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></>,
  activity: <path d="M3 12h4l3-8 4 16 3-8h4"/>,
  eye: <><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></>,
  eyeOff: <><path d="M10.6 5.1A10.4 10.4 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6A17.4 17.4 0 0 0 2 12s3.6 7 10 7a9.8 9.8 0 0 0 5.4-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/><path d="m3 3 18 18"/></>,
};
function Icon({ name, className = '' }: { name: string; className?: string }) {
  return <svg className={`icon ${className}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{iconPaths[name] || iconPaths.info}</svg>;
}
/* A password box with an eye button that shows or hides what was typed. */
function PasswordInput(props: InputHTMLAttributes<HTMLInputElement>) {
  const [shown, setShown] = useState(false);
  return <span className="password-field">
    <input {...props} type={shown ? 'text' : 'password'} spellCheck={false} autoCapitalize="off" autoCorrect="off"/>
    <button type="button" className="reveal" onClick={() => setShown(v => !v)} aria-label={shown ? 'Hide password' : 'Show password'} aria-pressed={shown} title={shown ? 'Hide password' : 'Show password'}><Icon name={shown ? 'eyeOff' : 'eye'}/></button>
  </span>;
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

const googleMark = <svg className="icon brand-icon" viewBox="0 0 24 24" aria-hidden="true"><path fill="#4285F4" d="M22.6 12.2c0-.8-.1-1.5-.2-2.2H12v4.2h5.9a5 5 0 0 1-2.2 3.3v2.7h3.6c2.1-1.9 3.3-4.8 3.3-8Z"/><path fill="#34A853" d="M12 23c3 0 5.5-1 7.3-2.7l-3.6-2.7c-1 .7-2.2 1-3.7 1-2.9 0-5.3-1.9-6.2-4.5H2.1v2.8A11 11 0 0 0 12 23Z"/><path fill="#FBBC05" d="M5.8 14.1a6.6 6.6 0 0 1 0-4.2V7.1H2.1a11 11 0 0 0 0 9.8l3.7-2.8Z"/><path fill="#EA4335" d="M12 5.4c1.6 0 3.1.6 4.2 1.6l3.2-3.2A11 11 0 0 0 2.1 7.1l3.7 2.8C6.7 7.3 9.1 5.4 12 5.4Z"/></svg>;
const githubMark = <svg className="icon brand-icon" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 1.5a10.5 10.5 0 0 0-3.3 20.5c.5.1.7-.2.7-.5v-1.8c-2.9.6-3.5-1.4-3.5-1.4-.5-1.2-1.2-1.5-1.2-1.5-1-.7.1-.7.1-.7 1 .1 1.6 1.1 1.6 1.1.9 1.6 2.5 1.1 3.1.9.1-.7.4-1.1.7-1.4-2.3-.3-4.8-1.2-4.8-5.2 0-1.1.4-2.1 1.1-2.8-.1-.3-.5-1.4.1-2.8 0 0 .9-.3 2.9 1.1a10 10 0 0 1 5.3 0c2-1.4 2.9-1.1 2.9-1.1.6 1.4.2 2.5.1 2.8.7.7 1.1 1.7 1.1 2.8 0 4-2.5 4.9-4.8 5.2.4.3.7 1 .7 2v2.9c0 .3.2.6.7.5A10.5 10.5 0 0 0 12 1.5Z"/></svg>;

function fieldErrors(failure: unknown): Record<string, string> {
  const detail = failure instanceof ApiError ? failure.detail : null;
  if (!Array.isArray(detail)) return {};
  return Object.fromEntries(detail.map((item: { field: string; message: string }) => [item.field, item.message]));
}
function problem(failure: unknown) {
  if (failure instanceof ApiError && typeof failure.detail === 'string') return failure.detail;
  return (failure as Error).message;
}

function SignIn({ onSession, notice }: { onSession: (session: Session) => void; notice: string }) {
  const [mode, setMode] = useState<'signin' | 'signup'>('signin');
  const [providers, setProviders] = useState<Providers | null>(null);
  const [login, setLogin] = useState(''); const [password, setPassword] = useState('');
  const [username, setUsername] = useState(''); const [email, setEmail] = useState(''); const [confirm, setConfirm] = useState('');
  const [key, setKey] = useState('');
  const [error, setError] = useState(notice); const [errors, setErrors] = useState<Record<string, string>>({}); const [busy, setBusy] = useState(false);
  useEffect(() => { api<Providers>('/auth/providers').then(setProviders).catch(() => setProviders({ password: true, signup: false, github: false, google: false })); }, []);
  function switchTo(next: 'signin' | 'signup') { setMode(next); setError(''); setErrors({}); setPassword(''); setConfirm(''); }
  async function post(path: string, body: unknown) {
    setBusy(true); setError(''); setErrors({});
    try { onSession(await api<Session>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })); }
    catch (failure) { const fields = fieldErrors(failure); setErrors(fields); setError(Object.keys(fields).length ? 'Check the highlighted fields.' : problem(failure)); setPassword(''); setConfirm(''); }
    finally { setBusy(false); }
  }
  function signIn(event: FormEvent) { event.preventDefault(); if (!busy && login.trim() && password) void post('/auth/login', { login: login.trim(), password }); }
  function signUp(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    if (password !== confirm) { setErrors({ confirm: 'The passwords do not match.' }); setError('Check the highlighted fields.'); return; }
    void post('/auth/signup', { username: username.trim(), email: email.trim(), password });
  }
  function keySignIn(event: FormEvent) { event.preventDefault(); const supplied = key.trim(); setKey(''); if (supplied && !busy) void post('/auth/session', { key: supplied }); }
  const sso = providers && (providers.google || providers.github);
  return <main className="login"><section className="login-story"><Brand/><div className="login-heading"><span className="eyebrow">THE DELIVERY CONSOLE</span><h1>Bring your code.<br/><em>We ship it safely.</em></h1><p>Connect a repository, and Release Lab builds it, scans it, deploys it, checks it and rolls it back if the new version misbehaves.</p><div className="story-flow"><span><Icon name="git"/>Source</span><Icon name="arrow"/><span><Icon name="build"/>Build</span><Icon name="arrow"/><span><Icon name="shield"/>Verify</span></div></div><footer>Release visibility, grounded in evidence.<a className="site-link" href="/site/">About Release Lab</a></footer></section>
    <section className="login-form-panel"><div className="mobile-brand"><Brand/></div><div className="login-form">
      <span className="login-lock"><Icon name={mode === 'signin' ? 'key' : 'user'}/></span>
      <h2>{mode === 'signin' ? 'Sign in to Release Lab' : 'Create your account'}</h2>
      <p>{mode === 'signin' ? 'Use your username or email and password, or continue with Google or GitHub.' : 'Pick a username and password. You can connect Google or GitHub later.'}</p>
      {sso && <div className="sso-buttons">
        {providers.google && <a className="button sso google" href="/auth/google/start">{googleMark}Continue with Google</a>}
        {providers.github && <a className="button sso github" href="/auth/github/start">{githubMark}Continue with GitHub</a>}
        <div className="divider"><span>or</span></div></div>}
      {mode === 'signin' ? <form onSubmit={signIn} noValidate>
        <label htmlFor="login">Username or email</label>
        <input id="login" name="username" autoComplete="username" value={login} onChange={e => setLogin(e.target.value)} required autoFocus/>
        <label htmlFor="password" className="spaced">Password</label>
        <PasswordInput id="password" name="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required/>
        {error && <div className="form-error" role="alert"><Icon name="info"/>{error}</div>}
        <button className="button primary sign-in" disabled={busy || !login.trim() || !password}>{busy ? 'Signing in…' : 'Sign in'}<Icon name="arrow"/></button>
        {providers?.signup && <p className="auth-switch">New here? <button type="button" className="link-button" onClick={() => switchTo('signup')}>Create an account</button></p>}
      </form> : <form onSubmit={signUp} noValidate>
        <label htmlFor="username">Username</label>
        <input id="username" name="username" autoComplete="username" value={username} onChange={e => setUsername(e.target.value)} aria-invalid={Boolean(errors.username)} aria-describedby="username-help" required autoFocus/>
        <p id="username-help" className={errors.username ? 'field-error' : 'input-help'}>{errors.username || '3–39 letters, digits or hyphens. Teammates add you to projects by this name.'}</p>
        <label htmlFor="email" className="spaced">Email</label>
        <input id="email" type="email" name="email" autoComplete="email" value={email} onChange={e => setEmail(e.target.value)} aria-invalid={Boolean(errors.email)} required/>
        {errors.email && <p className="field-error">{errors.email}</p>}
        <label htmlFor="new-password" className="spaced">Password</label>
        <PasswordInput id="new-password" name="new-password" autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} aria-invalid={Boolean(errors.password)} aria-describedby="password-help" required/>
        <p id="password-help" className={errors.password ? 'field-error' : 'input-help'}>{errors.password || 'At least 10 characters. A short phrase works well.'}</p>
        <label htmlFor="confirm" className="spaced">Confirm password</label>
        <PasswordInput id="confirm" name="confirm" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} aria-invalid={Boolean(errors.confirm)} required/>
        {errors.confirm && <p className="field-error">{errors.confirm}</p>}
        {error && <div className="form-error" role="alert"><Icon name="info"/>{error}</div>}
        <button className="button primary sign-in" disabled={busy || !username.trim() || !email.trim() || !password || !confirm}>{busy ? 'Creating account…' : 'Create account'}<Icon name="arrow"/></button>
        <p className="auth-switch">Already have an account? <button type="button" className="link-button" onClick={() => switchTo('signin')}>Sign in</button></p>
      </form>}
      <details className="key-sign-in"><summary>Operator access key</summary><form onSubmit={keySignIn}><label htmlFor="access-key">Access key</label><PasswordInput id="access-key" name="access-key" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} placeholder="For operators and automation" aria-describedby="key-help"/><p id="key-help" className="input-help">Access keys are for services and break-glass operator access. People should use an account.</p><button className="button secondary sign-in" disabled={busy || !key.trim()}>Use access key</button></form></details>
      <div className="login-foot"><Icon name="lock"/><span>Passwords are stored only as salted scrypt hashes.</span></div>
    </div><span className="login-version">RELEASE LAB / LOCAL WORKSPACE</span></section></main>;
}

// ---------------------------------------------------------------- Platform-wide pages (sidebar)

/** Load a path, again whenever tick changes, and every pollMs while the tab is visible. */
function useLoad<T>(path: string, tick: number, onExpired: (message: string) => void, pollMs = 0) {
  const [data, setData] = useState<T | null>(null); const [error, setError] = useState('');
  useEffect(() => {
    let stopped = false; let active = new AbortController();
    const load = () => {
      active.abort(); active = new AbortController();
      api<T>(path, { signal: active.signal }).then(value => { if (!stopped) { setData(value); setError(''); } }).catch(failure => {
        if (stopped || (failure as Error).name === 'AbortError') return;
        if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setError(problem(failure));
      });
    };
    load();
    const timer = pollMs ? setInterval(() => { if (!document.hidden) load(); }, pollMs) : undefined;
    return () => { stopped = true; active.abort(); if (timer) clearInterval(timer); };
  }, [path, tick, pollMs, onExpired]);
  return { data, error };
}
type PageProps = { tick: number; onExpired: (message: string) => void };
const projectLink = (slug: string, tail = '') => `#/projects/${encodeURIComponent(slug)}${tail}`;
function Loading({ label: text }: { label: string }) { return <div className="skeleton" aria-label={text}><span/><span/><span/></div>; }
function Failed({ title, error }: { title: string; error: string }) { return <section className="section-panel"><Empty title={title}>{error}</Empty></section>; }

function OverviewPage({ tick, onExpired, session }: PageProps & { session: Session }) {
  const { data, error } = useLoad<PlatformOverview>('/platform/overview', tick, onExpired, 15000);
  const heading = <div className="page-heading"><div><span className="eyebrow">WORKSPACE</span><h1>Overview</h1><p>Every application you can see: what is live, what is moving and what needs you.</p></div>
    {canCreate(session) && <a className="button primary" href="#/projects/new"><Icon name="plus"/>New project</a>}</div>;
  if (error && !data) return <>{heading}<Failed title="The overview is unavailable" error={error}/></>;
  if (!data) return <>{heading}<Loading label="Loading overview"/></>;
  const w = data.week;
  return <>{heading}
    <div className="summary-grid">
      <div className="summary-item"><span>Applications live</span><strong>{data.counts.live}<small> / {data.counts.projects}</small></strong><span>{data.counts.in_progress ? `${data.counts.in_progress} building or deploying` : 'Active projects'}</span></div>
      <div className="summary-item"><span>Need attention</span><strong className={data.counts.attention ? 'bad-text' : ''}>{data.counts.attention}</strong><span>Last release failed or was rolled back</span></div>
      <div className="summary-item"><span>Builds · 7 days</span><strong>{w.builds}</strong><span>{w.build_success_percent === null ? 'None finished yet' : `${w.build_success_percent}% succeeded`}</span></div>
      <div className="summary-item"><span>Change failure · 7 days</span><strong>{w.change_failure_percent === null ? '—' : `${w.change_failure_percent}%`}</strong><span>{w.deployments} releases · {w.rollbacks} rolled back · lead time {seconds(w.lead_time_seconds)}</span></div>
    </div>
    <section className="section-panel"><div className="section-heading"><div><h2>Applications</h2><p>Live address, latest build and latest release for each active project.</p></div><a className="text-link" href="#/projects">All projects <Icon name="arrow"/></a></div>
      {!data.projects.length ? <Empty title="No applications yet">{canCreate(session) ? <>Create a project from a Git repository and Release Lab will build and deploy it. <a className="text-link" href="#/projects/new">New project <Icon name="arrow"/></a></> : 'Ask a project owner to add you to a project.'}</Empty> :
      <div className="table-scroll"><table><thead><tr><th>Application</th><th>Status</th><th>Live version</th><th>Latest build</th><th>Latest release</th><th><span className="sr-only">Open</span></th></tr></thead>
        <tbody>{data.projects.map(p => <tr key={p.slug}>
          <td><a className="release-link" href={projectLink(p.slug)}><strong>{p.display_name}</strong><span>{p.slug}{p.auto_deploy ? ' · auto-deploy' : ''}</span></a></td>
          <td><Badge value={p.status}/></td>
          <td>{p.live ? <span className="stack"><a className="public-link" href={p.live.url || '#'} target="_blank" rel="noopener noreferrer">{p.live.url?.replace(/^https?:\/\//, '') || 'No address'} ↗</a><span className="subtle">release #{p.live.number} · since {relative(p.live.since)}</span></span> : <span className="not-recorded">Not serving</span>}</td>
          <td>{p.latest_build ? <a className="text-link" href={projectLink(p.slug, `/builds/${p.latest_build.number}`)}>#{p.latest_build.number} <Badge value={p.latest_build.state}/></a> : <span className="not-recorded">No builds</span>}</td>
          <td>{p.latest_deployment ? <a className="text-link" href={projectLink(p.slug, `/deployments/${p.latest_deployment.number}`)} title={p.latest_deployment.reason || undefined}>#{p.latest_deployment.number} <Badge value={p.latest_deployment.state}/></a> : <span className="not-recorded">Never released</span>}</td>
          <td><a className="row-link" href={projectLink(p.slug)} aria-label={`Open ${p.display_name}`}><Icon name="chevron"/></a></td>
        </tr>)}</tbody></table></div>}
    </section>
    <div className="principle"><Icon name="info"/><span>Every release is checked with real requests before it counts as live. A failing release is rolled back to the previous version automatically.</span></div></>;
}

function ReleasesPage({ tick, onExpired }: PageProps) {
  const { data, error } = useLoad<PlatformDeployment[]>('/platform/deployments?limit=200', tick, onExpired, 15000);
  const [search, setSearch] = useState(''); const [state, setState] = useState('all');
  const heading = <div className="page-heading"><div><span className="eyebrow">DELIVERY HISTORY</span><h1>Releases</h1><p>Every deployment across your projects, with its release check result.</p></div>{data && <span className="record-count">{data.length} records</span>}</div>;
  if (error && !data) return <>{heading}<Failed title="Releases are unavailable" error={error}/></>;
  if (!data) return <>{heading}<Loading label="Loading releases"/></>;
  const shown = data.filter(d => (state === 'all' || d.state === state) && `${d.project} ${d.project_name} ${d.number} ${d.build_number} ${d.requested_by}`.toLowerCase().includes(search.toLowerCase()));
  return <>{heading}<section className="section-panel">
    <div className="table-toolbar"><label className="search-field"><Icon name="search"/><input aria-label="Search releases" placeholder="Search project, number or person…" value={search} onChange={e => setSearch(e.target.value)}/></label>
      <select aria-label="Filter by state" value={state} onChange={e => setState(e.target.value)}><option value="all">All states</option>{Array.from(new Set(data.map(d => d.state))).map(s => <option key={s} value={s}>{label(s)}</option>)}</select></div>
    {!shown.length ? <Empty title={data.length ? 'No matching releases' : 'No releases yet'}>{data.length ? 'Try another search or state.' : 'Deploy a successful build from a project page and it will appear here.'}</Empty> :
    <div className="table-scroll"><table><thead><tr><th>Release</th><th>State</th><th>Build</th><th>Release check</th><th>Outcome</th><th>Requested</th></tr></thead>
      <tbody>{shown.map(d => <tr key={`${d.project}-${d.number}`}>
        <td><a className="release-link" href={projectLink(d.project, `/deployments/${d.number}`)}><strong>{d.project_name} #{d.number}</strong><span>{d.project}</span></a></td>
        <td><Badge value={d.state}/></td>
        <td><a className="text-link" href={projectLink(d.project, `/builds/${d.build_number}`)}>#{d.build_number}</a></td>
        <td>{d.checks ? <span className={`scan-label ${d.checks.passed ? 'good' : 'bad'}`} title={d.checks.summary}><Icon name={d.checks.passed ? 'check' : 'info'}/>{d.checks.passed ? 'Passed' : 'Failed'} · {d.checks.error_percent}% errors{d.checks.p95_ms !== null ? ` · p95 ${d.checks.p95_ms} ms` : ''}</span> : <span className="not-recorded">Not run</span>}</td>
        <td className="outcome-cell">{d.failure_reason ? <span title={d.failure_reason}>{d.summary || d.failure_reason}</span> : d.state === 'live' ? 'Serving' : d.state === 'superseded' ? `Replaced ${relative(d.finished_at)}` : '—'}</td>
        <td><span className="stack"><time title={date(d.requested_at)}>{relative(d.requested_at)}</time><span className="subtle">{who(d.requested_by)}</span></span></td>
      </tr>)}</tbody></table></div>}
    <div className="table-footer">{shown.length} of {data.length} · latest 200 releases</div></section></>;
}

function BuildsPage({ tick, onExpired }: PageProps) {
  const { data, error } = useLoad<PlatformBuild[]>('/platform/builds?limit=200', tick, onExpired, 15000);
  const [search, setSearch] = useState(''); const [state, setState] = useState('all');
  const heading = <div className="page-heading"><div><span className="eyebrow">SUPPLY CHAIN</span><h1>Builds & artifacts</h1><p>Every image built from your repositories, with its source commit and vulnerability scan.</p></div>{data && <span className="record-count">{data.length} builds</span>}</div>;
  if (error && !data) return <>{heading}<Failed title="Builds are unavailable" error={error}/></>;
  if (!data) return <>{heading}<Loading label="Loading builds"/></>;
  const shown = data.filter(b => (state === 'all' || b.state === state) && `${b.project} ${b.project_name} ${b.number} ${b.source_commit || ''} ${b.branch}`.toLowerCase().includes(search.toLowerCase()));
  return <>{heading}<section className="section-panel">
    <div className="table-toolbar"><label className="search-field"><Icon name="search"/><input aria-label="Search builds" placeholder="Search project, commit or branch…" value={search} onChange={e => setSearch(e.target.value)}/></label>
      <select aria-label="Filter by state" value={state} onChange={e => setState(e.target.value)}><option value="all">All states</option>{Array.from(new Set(data.map(b => b.state))).map(s => <option key={s} value={s}>{label(s)}</option>)}</select></div>
    {!shown.length ? <Empty title={data.length ? 'No matching builds' : 'No builds yet'}>{data.length ? 'Try another search or state.' : 'Start a build from a project page, or turn on auto-deploy.'}</Empty> :
    <div className="table-scroll"><table><thead><tr><th>Build</th><th>State</th><th>Source</th><th>Scan</th><th>Image</th><th>Duration</th><th>Requested</th></tr></thead>
      <tbody>{shown.map(b => <tr key={`${b.project}-${b.number}`}>
        <td><a className="release-link" href={projectLink(b.project, `/builds/${b.number}`)}><strong>{b.project_name} #{b.number}</strong><span>{b.project}{b.trigger === 'auto' ? ' · auto' : ''}</span></a></td>
        <td><Badge value={b.state}/>{b.failure_reason && <span className="subtle block" title={b.failure_reason}>{b.failure_stage}</span>}</td>
        <td><span className="source-cell"><Icon name="git"/>{b.source_commit ? <code title={b.source_commit}>{short(b.source_commit, 8)}</code> : <span className="not-recorded">—</span>}<span className="subtle">{b.branch}</span></span></td>
        <td>{b.scan ? <span className={`scan-label ${b.scan.critical || b.scan.high ? 'bad' : 'good'}`}><Icon name="shield"/>{b.scan.critical} critical · {b.scan.high} high</span> : <span className="not-recorded">Not scanned</span>}</td>
        <td>{b.image_digest ? <code title={`${b.image}`}>{short(b.image_digest.replace('sha256:', ''), 12)}</code> : <span className="not-recorded">—</span>}</td>
        <td>{b.started_at ? duration(b.started_at, b.finished_at) : '—'}</td>
        <td><span className="stack"><time title={date(b.requested_at)}>{relative(b.requested_at)}</time><span className="subtle">{who(b.requested_by)}</span></span></td>
      </tr>)}</tbody></table></div>}
    <div className="table-footer">{shown.length} of {data.length} · latest 200 builds</div></section></>;
}

function RecoveriesPage({ tick, onExpired }: PageProps) {
  const { data, error } = useLoad<PlatformDeployment[]>('/platform/recoveries?limit=200', tick, onExpired, 15000);
  const heading = <div className="page-heading"><div><span className="eyebrow">AUTOMATIC ROLLBACK</span><h1>Recovery history</h1><p>Releases that failed their checks after reaching the cluster, and what the platform did about it.</p></div>{data && <span className="record-count">{data.length} incidents</span>}</div>;
  const note = <div className="notice"><Icon name="info"/><div><strong>How recovery works</strong><p>A new version must become ready and pass the release check (real requests against its health path). If it does not, the previous live version is restored and confirmed on the public address. The first release of a project has nothing to restore.</p></div></div>;
  if (error && !data) return <>{heading}{note}<Failed title="Recovery history is unavailable" error={error}/></>;
  if (!data) return <>{heading}{note}<Loading label="Loading recoveries"/></>;
  return <>{heading}{note}
    {!data.length ? <section className="section-panel"><Empty title="No failed releases">Every release so far went live cleanly, or nothing has been deployed yet.</Empty></section> :
    <section className="section-panel"><ol className="recovery-list">{data.map(d => <li key={`${d.project}-${d.number}`}>
      <div className="recovery-head"><a className="release-link" href={projectLink(d.project, `/deployments/${d.number}`)}><strong>{d.project_name} · release #{d.number}</strong><span>build #{d.build_number} · {date(d.requested_at)}</span></a><Badge value={d.outcome || d.state}/></div>
      <p className="recovery-reason">{d.summary || d.failure_reason}</p>
      <div className="recovery-meta"><span>Failed at: <strong>{d.failure_stage || '—'}</strong></span>
        {d.previous_number ? <span>{d.outcome === 'restored' ? 'Restored' : 'Tried to restore'} <a className="text-link" href={projectLink(d.project, `/deployments/${d.previous_number}`)}>release #{d.previous_number}</a></span> : <span>No earlier version to restore</span>}
        {d.checks && <span>Release check: {d.checks.error_percent}% errors over {d.checks.requests} requests</span>}
        <span>Requested by {who(d.requested_by)}</span></div>
    </li>)}</ol></section>}</>;
}

function MonitoringPage({ tick, onExpired }: PageProps) {
  const { data, error } = useLoad<PlatformHealth>('/platform/health', tick, onExpired, 30000);
  const heading = <div className="page-heading"><div><span className="eyebrow">LIVE SIGNALS</span><h1>Monitoring</h1><p>Each live application's health path, probed by the platform every 30 seconds while this page is open.</p></div>
    {data && <Badge value={data.unhealthy ? 'unhealthy' : 'healthy'}>{data.unhealthy ? `${data.unhealthy} not answering` : data.apps.length ? 'All answering' : 'Nothing live'}</Badge>}</div>;
  if (error && !data) return <>{heading}<Failed title="Monitoring is unavailable" error={error}/></>;
  if (!data) return <>{heading}<Loading label="Probing live applications"/></>;
  const latencies = data.apps.map(a => a.latency_ms).filter((v): v is number => v !== null);
  return <>{heading}
    <div className="summary-grid">
      <div className="summary-item"><span>Live applications</span><strong>{data.apps.length}</strong><span>Probed from the platform</span></div>
      <div className="summary-item"><span>Healthy</span><strong>{data.healthy}</strong><span>Answered below HTTP 400</span></div>
      <div className="summary-item"><span>Not answering</span><strong className={data.unhealthy ? 'bad-text' : ''}>{data.unhealthy}</strong><span>Error status, timeout or refused</span></div>
      <div className="summary-item"><span>Slowest answer</span><strong>{latencies.length ? `${Math.max(...latencies)} ms` : '—'}</strong><span>Checked {relative(data.checked_at)}</span></div>
    </div>
    <section className="section-panel"><div className="section-heading"><div><h2>Health checks</h2><p>One request to each live version's health path. The release check columns are from when it was deployed.</p></div></div>
      {!data.apps.length ? <Empty title="Nothing is live yet">Deploy a project and its health will appear here.</Empty> :
      <div className="table-scroll"><table><thead><tr><th>Application</th><th>Health now</th><th>Answer</th><th>Address</th><th>Release check</th><th>Live since</th></tr></thead>
        <tbody>{data.apps.map(a => <tr key={a.project}>
          <td><a className="release-link" href={projectLink(a.project, `/deployments/${a.deployment}`)}><strong>{a.project_name}</strong><span>release #{a.deployment}</span></a></td>
          <td><Badge value={a.healthy === null ? 'muted' : a.healthy ? 'healthy' : 'unhealthy'}/></td>
          <td>{a.status !== null ? <span>HTTP {a.status} · {a.latency_ms} ms</span> : <span className="bad-text" title={a.error || undefined}>{a.error}</span>}</td>
          <td>{a.url ? <a className="public-link" href={a.url + a.path} target="_blank" rel="noopener noreferrer">{(a.url + a.path).replace(/^https?:\/\//, '')} ↗</a> : '—'}</td>
          <td>{a.release_check ? <span className={`scan-label ${a.release_check.passed ? 'good' : 'bad'}`}>{a.release_check.error_percent}% errors{a.release_check.p95_ms !== null ? ` · p95 ${a.release_check.p95_ms} ms` : ''}</span> : <span className="not-recorded">—</span>}</td>
          <td><time title={date(a.live_since)}>{relative(a.live_since)}</time></td>
        </tr>)}</tbody></table></div>}
    </section></>;
}

function AuditPage({ tick, onExpired, session }: PageProps & { session: Session }) {
  const allowed = Boolean(session.user) || session.role === 'admin';
  const { data, error } = useLoad<PlatformAudit>(allowed ? '/platform/audit?limit=200' : '/auth/session', tick, onExpired);
  const heading = <div className="page-heading"><div><span className="eyebrow">ACCOUNTABILITY</span><h1>Audit trail</h1><p>{session.role === 'admin' ? 'Every project change and account event on this platform.' : 'Changes to the projects you own.'}</p></div></div>;
  if (!allowed) return <>{heading}<section className="section-panel"><div className="permission-empty"><Icon name="lock"/><h2>Sign in with an account</h2><p>The audit trail is for project owners and platform admins. Read and developer access keys cannot open it.</p></div></section></>;
  if (error && !data) return <>{heading}<Failed title="The audit trail is unavailable" error={error}/></>;
  if (!data || !('projects' in data)) return <>{heading}<Loading label="Loading audit trail"/></>;
  return <>{heading}
    <section className="section-panel"><div className="section-heading"><div><h2>Project changes</h2><p>Settings, builds, releases, members, secrets and tokens. Secret values are never recorded.</p></div><span className="record-count">{data.projects.length}</span></div>
      {!data.projects.length ? <Empty title="No project changes yet"/> : <div className="audit-list">{data.projects.map(entry => <article key={entry.id} className="audit-entry"><div className="audit-icon muted"><Icon name="audit"/></div>
        <div className="audit-content"><div><h3>{auditTitle(entry)}</h3><span className="subtle-tag">v{entry.version}</span></div><p><a className="text-link" href={projectLink(entry.project)}>{entry.project_name}</a><span>·</span><code>{who(entry.actor)}</code></p></div>
        <time>{date(entry.created_at)}</time></article>)}</div>}</section>
    {session.role === 'admin' && <section className="section-panel"><div className="section-heading"><div><h2>Account events</h2><p>Sign-ups, sign-ins (including failures), password and sign-in method changes.</p></div><span className="record-count">{data.accounts.length}</span></div>
      {!data.accounts.length ? <Empty title="No account events yet"/> : <div className="table-scroll"><table><thead><tr><th>Event</th><th>Account</th><th>By</th><th>From</th><th>When</th></tr></thead>
        <tbody>{data.accounts.map(e => <tr key={e.id}><td><span className={e.action === 'sign_in_failed' || e.action === 'account_disabled' ? 'bad-text' : ''}>{accountEventTitle(e)}</span></td><td>{e.login || '—'}</td><td>{e.actor ? who(e.actor) : 'Themselves'}</td><td><code>{e.address || '—'}</code></td><td><time title={date(e.created_at)}>{relative(e.created_at)}</time></td></tr>)}</tbody></table></div>}</section>}</>;
}

/** user:alice → alice; api:admin:ab12 → admin key; anything else as recorded. */
function who(actor: string) {
  if (actor.startsWith('user:')) return actor.slice(5);
  const key = actor.match(/^(?:api|browser):([a-z]+):/);
  if (key) return `${key[1]} key`;
  if (actor.startsWith('auto-deploy')) return 'auto-deploy';
  return actor;
}

// ---------------------------------------------------------------- Account

function AccountPage({ session, tick, onExpired, onToast }: PageProps & { session: Session; onToast: (message: string) => void }) {
  const [reload, setReload] = useState(0);
  const { data, error } = useLoad<Account>(session.user ? '/account' : '/auth/session', tick + reload, onExpired);
  const [current, setCurrent] = useState(''); const [next, setNext] = useState(''); const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({}); const [busy, setBusy] = useState(false); const [message, setMessage] = useState('');
  const heading = <div className="page-heading"><div><span className="eyebrow">YOUR ACCOUNT</span><h1>Account</h1><p>Your profile and the ways you can sign in.</p></div></div>;
  if (!session.user) return <>{heading}<section className="section-panel"><div className="permission-empty"><Icon name="key"/><h2>Signed in with an access key</h2><p>Access keys have no personal account. Sign out and create an account to manage a profile and sign-in methods.</p></div></section></>;
  if (error && !data) return <>{heading}<Failed title="Your account is unavailable" error={error}/></>;
  if (!data || !('methods' in data)) return <>{heading}<Loading label="Loading account"/></>;
  const account = data;
  const methodCount = [account.methods.password, account.methods.github, account.methods.google].filter(Boolean).length;
  async function changePassword(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    if (next !== confirm) { setErrors({ confirm: 'The passwords do not match.' }); return; }
    setBusy(true); setErrors({}); setMessage('');
    try {
      await api('/account/password', { method: 'POST', headers: writeHeaders(session), body: JSON.stringify(account.methods.password ? { current_password: current, new_password: next } : { new_password: next }) });
      setCurrent(''); setNext(''); setConfirm(''); onToast(account.methods.password ? 'Password changed' : 'Password set'); setReload(r => r + 1);
    } catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else { setErrors(fieldErrors(failure)); setMessage(Object.keys(fieldErrors(failure)).length ? '' : problem(failure)); } }
    finally { setBusy(false); }
  }
  async function unlink(provider: 'github' | 'google') {
    setMessage('');
    try { await api(`/account/${provider}/unlink`, { method: 'POST', headers: writeHeaders(session) }); onToast(`${provider === 'github' ? 'GitHub' : 'Google'} disconnected`); setReload(r => r + 1); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setMessage(problem(failure)); }
  }
  const provider = (key: 'github' | 'google', name: string, mark: ReactNode) => {
    const connected = account.methods[key];
    if (!connected && !account.providers[key]) return null;
    return <li className="method-row"><span className="method-mark">{mark}</span><div className="member-name"><strong>{name}</strong><span className="subtle">{connected ? `Connected as ${connected}` : 'Not connected'}</span></div>
      {connected ? <button className="button secondary small" disabled={methodCount < 2} title={methodCount < 2 ? 'This is your only way to sign in' : undefined} onClick={() => void unlink(key)}>Disconnect</button>
        : account.providers[key] ? <a className="button secondary small" href={`/auth/${key}/start?link=true`}>Connect</a> : null}</li>;
  };
  return <>{heading}
    <div className="detail-grid">
      <section className="section-panel"><div className="section-heading"><h2>Profile</h2><Icon name="user"/></div>
        <div className="profile-card">{account.avatar_url ? <img className="profile-avatar" src={sized(account.avatar_url)} alt=""/> : <span className="profile-avatar placeholder">{account.login.slice(0, 2).toUpperCase()}</span>}
          <div><strong>{account.name || account.login}</strong><span>@{account.login}{account.admin ? ' · platform admin' : ''}</span></div></div>
        <dl className="identity-list"><div><dt>Username</dt><dd>{account.login}</dd></div><div><dt>Email</dt><dd>{account.email || <span className="not-recorded">Not set</span>}</dd></div>
          <div><dt>Member since</dt><dd>{date(account.created_at)}</dd></div><div><dt>Last sign-in</dt><dd>{date(account.last_login_at)}</dd></div></dl></section>
      <section className="section-panel"><div className="section-heading"><div><h2>Sign-in methods</h2><p>Keep at least one. Connected accounts sign in to this account.</p></div><Icon name="key"/></div>
        {message && <div className="form-error inset" role="alert"><Icon name="info"/><span>{message}</span></div>}
        <ul className="member-list">
          <li className="method-row"><span className="method-mark"><Icon name="key"/></span><div className="member-name"><strong>Password</strong><span className="subtle">{account.methods.password ? 'Set' : 'Not set: set one below to sign in with your username'}</span></div></li>
          {provider('google', 'Google', googleMark)}
          {provider('github', 'GitHub', githubMark)}
        </ul>
        <form className="password-form" onSubmit={changePassword} noValidate>
          <h3>{account.methods.password ? 'Change password' : 'Set a password'}</h3>
          {account.methods.password && <><label htmlFor="current-password">Current password</label><PasswordInput id="current-password" autoComplete="current-password" value={current} onChange={e => setCurrent(e.target.value)} aria-invalid={Boolean(errors.current_password)}/>{errors.current_password && <p className="field-error">{errors.current_password}</p>}</>}
          <label htmlFor="next-password">New password</label><PasswordInput id="next-password" autoComplete="new-password" value={next} onChange={e => setNext(e.target.value)} aria-invalid={Boolean(errors.new_password)}/>
          <p className={errors.new_password ? 'field-error' : 'input-help'}>{errors.new_password || 'At least 10 characters, not containing your username.'}</p>
          <label htmlFor="confirm-password">Confirm new password</label><PasswordInput id="confirm-password" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} aria-invalid={Boolean(errors.confirm)}/>
          {errors.confirm && <p className="field-error">{errors.confirm}</p>}
          <button className="button primary" disabled={busy || !next || !confirm || (account.methods.password && !current)}>{busy ? 'Saving…' : account.methods.password ? 'Change password' : 'Set password'}</button>
        </form></section>
    </div>
    {account.admin && <PeoplePanel session={session} tick={tick} onExpired={onExpired} onToast={onToast}/>}</>;
}

function PeoplePanel({ session, tick, onExpired, onToast }: PageProps & { session: Session; onToast: (message: string) => void }) {
  const [reload, setReload] = useState(0); const [message, setMessage] = useState('');
  const { data, error } = useLoad<AccountRow[]>('/users', tick + reload, onExpired);
  async function toggle(row: AccountRow) {
    const action = row.disabled_at ? 'enable' : 'disable';
    try { await api(`/users/${encodeURIComponent(row.login)}/${action}`, { method: 'POST', headers: writeHeaders(session) }); onToast(`${row.login} ${action}d`); setReload(r => r + 1); setMessage(''); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) onExpired(failure.message); else setMessage(problem(failure)); }
  }
  return <section className="section-panel"><div className="section-heading"><div><h2>People</h2><p>Platform admin only. A disabled account is signed out at once and cannot sign in again until enabled.</p></div>{data && <span className="record-count">{data.length} accounts</span>}</div>
    {(message || error) && <div className="form-error inset" role="alert"><Icon name="info"/><span>{message || error}</span></div>}
    {!data ? <Loading label="Loading people"/> : <div className="table-scroll"><table><thead><tr><th>Person</th><th>Sign-in methods</th><th>Last sign-in</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{data.map(row => <tr key={row.login}>
        <td><span className="stack"><strong>{row.name || row.login}</strong><span className="subtle">@{row.login}{row.email ? ` · ${row.email}` : ''}{row.admin ? ' · admin' : ''}</span></span></td>
        <td>{[row.methods.password && 'Password', row.methods.google && 'Google', row.methods.github && 'GitHub'].filter(Boolean).join(' · ')}</td>
        <td><time title={date(row.last_login_at)}>{relative(row.last_login_at)}</time></td>
        <td><Badge value={row.disabled_at ? 'disabled' : 'active'}/></td>
        <td>{session.user?.login.toLowerCase() !== row.login.toLowerCase() && <button className={`button small ${row.disabled_at ? 'secondary' : 'danger'}`} onClick={() => void toggle(row)}>{row.disabled_at ? 'Enable' : 'Disable'}</button>}</td>
      </tr>)}</tbody></table></div>}
  </section>;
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
  const [tick, setTick] = useState(0); const [loadedAt, setLoadedAt] = useState(() => new Date().toISOString());
  const [toast, setToast] = useState(''); const [logoutError, setLogoutError] = useState('');
  const route = useRoute();
  function expired(message: string) { setSession(null); setNotice(message); window.location.hash = '/'; }
  const onExpired = useCallback((message: string) => expired(message), []); // eslint-disable-line react-hooks/exhaustive-deps
  const onToast = useCallback((message: string) => setToast(message), []);
  useEffect(() => { api<Session>('/auth/session').then(setSession).catch(failure => { setSession(null); if (!(failure instanceof ApiError) || failure.status !== 401) setNotice('The API is unavailable. Start the service and try again.'); }); }, []);
  useEffect(() => { if (toast) { const timer = setTimeout(() => setToast(''), 2500); return () => clearTimeout(timer); } }, [toast]);
  function refresh() { setTick(t => t + 1); setLoadedAt(new Date().toISOString()); }
  async function signOut() {
    if (!session) return;
    try { await api('/auth/session', { method: 'DELETE', headers: { 'X-CSRF-Token': session.csrf_token } }); expired(''); }
    catch (failure) { if (failure instanceof ApiError && failure.status === 401) expired(''); else setLogoutError('Sign-out failed. Try again.'); }
  }
  if (session === undefined) return <main className="boot"><Brand/><p>Connecting to your release lab…</p></main>;
  if (!session) return <SignIn notice={notice} onSession={identity => { setNotice(''); setLogoutError(''); setSession(identity); window.location.hash = '/'; }}/>;
  const navigation: [string, string, string, string][] = [['overview', 'Overview', 'grid', '/'], ['projects', 'Projects', 'folder', '/projects'], ['releases', 'Releases', 'releases', '/releases'], ['builds', 'Builds & artifacts', 'build', '/builds'], ['recoveries', 'Recovery history', 'shield', '/recoveries'], ['monitoring', 'Monitoring', 'activity', '/monitoring'], ['audit', 'Audit trail', 'audit', '/audit']];
  const view = navigation.slice(1).find(([, , , path]) => route.startsWith(path))?.[0] || (route.startsWith('/account') ? 'account' : 'overview');
  const title = view === 'account' ? 'Account' : navigation.find(([key]) => key === view)?.[1];
  const auditLocked = !session.user && session.role !== 'admin';
  const props = { tick, onExpired };
  return <div className="app-shell"><a className="skip-link" href="#main-content" onClick={event => { event.preventDefault(); document.getElementById("main-content")?.focus(); }}>Skip to content</a>
    <aside className="sidebar"><a href="#/" className="brand-link" aria-label="Release Lab overview"><Brand/></a>
      <div className="workspace"><span className="workspace-icon">RL</span><div><strong>Release workspace</strong><span>{session.user ? `@${session.user.login}` : 'Local environment'}</span></div><span className="workspace-square"/></div>
      <span className="nav-label">WORKSPACE</span>
      <nav aria-label="Workspace navigation">{navigation.map(([key, name, icon, path]) => <a key={key} href={'#' + path} className={view === key ? 'active' : ''} aria-label={name} aria-current={view === key ? 'page' : undefined}><Icon name={icon}/><span>{name}</span>{key === 'audit' && auditLocked && <Icon name="lock" className="nav-lock"/>}</a>)}</nav>
      <span className="nav-label">YOU</span>
      <nav aria-label="Account navigation"><a href="#/account" className={view === 'account' ? 'active' : ''} aria-label="Account" aria-current={view === 'account' ? 'page' : undefined}><Icon name="user"/><span>Account</span></a></nav>
      <div className="sidebar-bottom"><span className="sidebar-info"><Icon name="shield"/><span>Evidence-led delivery<br/><small>Build. Verify. Recover.</small></span></span><div className="sidebar-version"><span className="dot"/>LOCAL RELEASE LAB</div></div></aside>
    <div className="main-shell"><header className="topbar"><div className="breadcrumb">Workspace<Icon name="chevron"/><strong>{title}</strong></div>
      <div className="topbar-actions"><span className="role-label"><Icon name="lock"/>{session.user ? (session.user.admin ? 'Platform admin' : 'Member') : session.role === 'read' ? 'Read key' : session.role === 'admin' ? 'Admin key' : 'Developer key'}</span>
        {session.user ? <a className="person" href="#/account" title={`${session.user.name || session.user.login} · account`}>{session.user.avatar_url ? <img className="avatar-img" src={sized(session.user.avatar_url)} alt=""/> : <span className="avatar">{session.user.login.slice(0, 2).toUpperCase()}</span>}<span className="person-login">@{session.user.login}</span></a> : <span className="avatar">{session.role.slice(0, 2).toUpperCase()}</span>}
        <button className="icon-button sign-out" title="Sign out" aria-label="Sign out" onClick={signOut}><Icon name="logout"/></button></div></header>
      <main id="main-content" className="main-content" tabIndex={-1}>
        {view !== 'projects' && view !== 'account' && <div className="utility-row"><span><span className="dot"/>Updates every 15 s · refreshed {relative(loadedAt)}</span><button className="button refresh-button" onClick={refresh}><Icon name="refresh"/>Refresh</button></div>}
        {logoutError && <div className="notice error-notice" role="alert">{logoutError}</div>}
        {view === 'projects' ? <ProjectsView session={session} route={route} onExpired={onExpired} onToast={onToast}/>
          : view === 'releases' ? <ReleasesPage {...props}/>
          : view === 'builds' ? <BuildsPage {...props}/>
          : view === 'recoveries' ? <RecoveriesPage {...props}/>
          : view === 'monitoring' ? <MonitoringPage {...props}/>
          : view === 'audit' ? <AuditPage {...props} session={session}/>
          : view === 'account' ? <AccountPage {...props} session={session} onToast={onToast}/>
          : <OverviewPage {...props} session={session}/>}
      </main><footer className="app-footer"><span>Release Lab</span><span>Build · scan · deploy · verify · roll back</span></footer></div>
    {toast && <div className="toast" role="status"><Icon name="check"/>{toast}</div>}</div>;
}

createRoot(document.getElementById('root')!).render(<App/>);
