# User accounts: passwords, Google and GitHub sign-in, and project roles

People sign in with a **username (or email) and password**, or with **Google** or **GitHub**. One person is one
account with a platform username; an account can have any mix of a password, a connected Google account and a
connected GitHub account (at least one). Access keys remain for services, automation and break-glass operator access
(the portal shows them only under "Operator access key").

## Passwords
- Sign-up: `POST /auth/signup {username, email, password}`; sign-in: `POST /auth/login {login, password}` where login
  is the username or the email. Both are same-origin JSON and share the sign-in throttle (10 a minute per address).
- Usernames: 3-39 letters, digits or single hyphens, case-insensitive. Emails are unique.
- Passwords: 10-128 characters, not containing the username or email name. Stored only as salted **scrypt**
  hashes (standard library, n=2^15). A wrong username takes as long as a wrong password, and both get the same answer.
- `POST /account/password` changes the password (the current one is required when a password is set).

## Google and GitHub
- OAuth 2.0 authorization code flow with a one-time signed `state` cookie and **PKCE (S256)**. Scopes: Google
  `openid email profile`, GitHub `read:user`. The provider's token is used once to read the profile and never stored.
- A provider account is identified by the provider's stable id (Google `sub`, GitHub numeric id), **never by email**.
  Signing in with Google as `you@example.com` does not take over an existing password account with that email; the
  person signs in with the password and connects Google from the **Account** page (`/auth/{google|github}/start?link=true`).
- Google accounts must have a verified email. New SSO accounts get a username from the GitHub login or the email
  name (`-2`, `-3`, ... when taken).
- `POST /account/{google|github}/unlink` refuses to remove the last sign-in method.

## Admins and sign-up
- `accounts.admins` lists platform-admin usernames. These names are **reserved**: sign-up and Google/GitHub account
  creation can never take them. Create the admin account with the operator command:
  `RELEASE_CONFIG_FILE=<runtime.json> python -m backend.create_user --username admin --email you@example.com`
  (the password is prompted for, or read from `RELEASE_NEW_PASSWORD`). A GitHub login listed in `github.admins` may
  also claim its own name, because GitHub vouches for it.
- `accounts.signup` (default `true`): when `false`, nobody can create an account by sign-up or SSO; the operator
  creates accounts with `backend.create_user`.
- Optional limits: `github.allowed_logins` (only these GitHub logins may use GitHub sign-in) and
  `google.allowed_domains` (only these email domains).
- Admins can disable and enable accounts (`POST /users/{login}/disable|enable`, Account page → People). A disabled
  account loses access on its next request.
- Every sign-up, sign-in, failed sign-in, password and sign-in-method change is recorded in `account_events`
  (Audit trail page, admins only).

## Roles

| Who | Can |
|---|---|
| **Platform admin** (config `admins`) | Everything on every project, plus the admin-only pages (audit trail, users) |
| Project **owner** | View, edit, build, deploy, manage members, archive, read the project's change history |
| Project **developer** | View, edit settings, build, deploy, cancel builds |
| Project **viewer** | View the project, builds, deployments and logs |
| Signed-in person without membership | Sees only the shared overview pages. **Projects they don't belong to return 404**, so their existence isn't revealed |

Whoever creates a project becomes its **owner**. A project always keeps at least one owner.
Members are added by username, after that person has an account. Removing a member
keeps their history (soft removal); re-adding them works. Every member change is in the
project's change history.

Access keys keep their previous meaning on projects: `read` views, `developer` edits, builds
and deploys, and `admin` does everything. The `builder`, `deployer`, `recovery` and `notifier`
service keys cannot sign in to the portal.

## Endpoints

| Method and path | Who |
|---|---|
| `GET /auth/providers` | anyone (which sign-in methods are on, and whether sign-up is open) |
| `POST /auth/signup`, `POST /auth/login` | anyone, same-origin |
| `GET /auth/{google,github}/start[?link=true]`, `GET /auth/{google,github}/callback` | anyone (link: signed in) |
| `GET /account`, `POST /account/password`, `POST /account/{google,github}/unlink` | signed-in person |
| `POST /users/{login}/disable`, `POST /users/{login}/enable` | platform admin |
| `GET /platform/overview, /builds, /deployments, /recoveries, /health` | anyone signed in (their projects only) |
| `GET /platform/audit` | project owners (their projects), platform admins (everything + account events) |
| `GET /projects/{slug}/members` | viewer and above |
| `POST /projects/{slug}/members` `{login, role}` | owner |
| `PATCH /projects/{slug}/members/{login}` `{role}` | owner |
| `POST /projects/{slug}/members/{login}/remove` | owner |
| `GET /users` | platform admin |
| `GET /projects/{slug}` | now includes `access: {role, can_develop, can_own}` for the caller |

## Setting it up
Add these blocks to the protected API configuration file (never commit it), then restart the API. Migration
`0013_password_and_google` must be applied (`alembic upgrade head`, then `scripts.provision_backend_roles`).

```json
"accounts": {"signup": true, "admins": ["admin"]},
"google": {"client_id": "<id>.apps.googleusercontent.com", "client_secret": "<secret>",
           "redirect_uri": "http://127.0.0.1:8090/auth/google/callback"},
"github": {"client_id": "<client id>", "client_secret": "<client secret>",
           "redirect_uri": "http://127.0.0.1:8090/auth/github/callback"}
```

**Google:** Google Cloud Console → APIs & Services → OAuth consent screen (External; add yourself as a test user
while in Testing) → Credentials → Create credentials → OAuth client ID → Web application. Authorized JavaScript
origin `http://127.0.0.1:8090`, authorized redirect URI `http://127.0.0.1:8090/auth/google/callback`.

**GitHub:** Settings → Developer settings → OAuth Apps → New OAuth App. Homepage URL `http://127.0.0.1:8090`,
Authorization callback URL `http://127.0.0.1:8090/auth/github/callback`. Copy the Client ID, generate a client secret.

Use `https` redirect URIs everywhere except a local `127.0.0.1` portal. The configuration is validated at start-up.
Endpoint overrides (`authorize_url`, `token_url`, `api_url`) exist only for local stand-ins.

## Not done yet
- Teams (groups added to projects together) and GitHub organization membership rules.
- Private repositories (needs a GitHub App or the `repo` scope; planned with secrets storage).
- Persistent sessions: sessions still live in the API process memory, so a restart signs
  everyone out.

Tests: `backend_tests/test_accounts.py` and `backend_tests/test_password_accounts.py` (PostgreSQL, stand-in GitHub
and Google that enforce PKCE).
