# User accounts: GitHub sign-in and project roles

Phase 2, step 1. People sign in with their GitHub account. Each project has its own
members, and each member has a role. Access keys keep working for services, automation
and break-glass admin access.

## Sign-in
- **Sign in with GitHub** uses the OAuth web flow with a one-time `state` (signed, HttpOnly,
  10-minute cookie) and **PKCE (S256)**. The only scope requested is `read:user`.
- GitHub's access token is used once to read the public profile (`id`, `login`, `name`,
  avatar) and is **never stored**. The person is identified by GitHub's numeric id, so a
  renamed login keeps its history. If a login is later reused by another account, the stale
  record is renamed `renamed-<id>`.
- **Only logins on the allowlist may sign in.** Everyone else sees "not allowed" and nothing
  is stored. Platform admins are listed in the configuration.
- The portal session is the existing one: an HttpOnly, SameSite=Strict cookie with a CSRF
  token for every change, 1 hour lifetime and 15 minutes idle. Each request re-checks that the
  account exists and is still allowlisted, so removing a login cuts access immediately.

## Roles

| Who | Can |
|---|---|
| **Platform admin** (config `admins`) | Everything on every project, plus the admin-only pages (audit trail, users) |
| Project **owner** | View, edit, build, deploy, manage members, archive, read the project's change history |
| Project **developer** | View, edit settings, build, deploy, cancel builds |
| Project **viewer** | View the project, builds, deployments and logs |
| Signed-in person without membership | Sees only the shared overview pages. **Projects they don't belong to return 404**, so their existence isn't revealed |

Whoever creates a project becomes its **owner**. A project always keeps at least one owner.
Members are added by GitHub login, after that person has signed in once. Removing a member
keeps their history (soft removal); re-adding them works. Every member change is in the
project's change history.

Access keys keep their previous meaning on projects: `read` views, `developer` edits, builds
and deploys, and `admin` does everything. The `builder`, `deployer`, `recovery` and `notifier`
service keys cannot sign in to the portal.

## Endpoints

| Method and path | Who |
|---|---|
| `GET /auth/providers` | anyone (tells the portal whether GitHub sign-in is on) |
| `GET /auth/github/start`, `GET /auth/github/callback` | anyone (sign-in flow) |
| `GET /projects/{slug}/members` | viewer and above |
| `POST /projects/{slug}/members` `{login, role}` | owner |
| `PATCH /projects/{slug}/members/{login}` `{role}` | owner |
| `POST /projects/{slug}/members/{login}/remove` | owner |
| `GET /users` | platform admin |
| `GET /projects/{slug}` | now includes `access: {role, can_develop, can_own}` for the caller |

## Setting it up
1. In GitHub, go to **Settings → Developer settings → OAuth Apps → New OAuth App**.
   - Homepage URL: your portal address, for example `http://127.0.0.1:8090`.
   - Authorization callback URL: `<portal>/auth/github/callback`.
   - Copy the **Client ID** and generate a **Client secret**.
2. Add a `github` section to the protected API configuration file (never commit it):
   ```json
   "github": {"client_id": "<client id>", "client_secret": "<client secret>",
              "redirect_uri": "http://127.0.0.1:8090/auth/github/callback",
              "allowed_logins": ["your-login", "teammate"], "admins": ["your-login"]}
   ```
3. Restart the API and apply migration `0008_users` first (`alembic upgrade head`, then
   `scripts.provision_backend_roles`).

Use `https` for the redirect URI everywhere except a local `127.0.0.1` portal. The
configuration is validated at start-up. Endpoint overrides (`authorize_url`, `token_url`,
`api_url`) exist only for local stand-ins and must be `https` or loopback.

## Not done yet
- Teams (groups added to projects together) and GitHub organization membership rules.
- Private repositories (needs a GitHub App or the `repo` scope; planned with secrets storage).
- Persistent sessions: sessions still live in the API process memory, so a restart signs
  everyone out.

Tests: `backend_tests/test_accounts.py` (12, PostgreSQL and a stand-in GitHub that enforces PKCE).
