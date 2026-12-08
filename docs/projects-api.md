# Project onboarding API

First step towards multi-project delivery: a project's settings can be registered,
changed and archived through the API. **This stores configuration only.** It does not yet
fetch source, build or deploy. Those are the next steps (source intake, build service,
per-project templates). The existing lab project `release-demo` is unchanged: it is
reserved and does not appear in `/projects`.

Schema revision `0004_projects` adds `project_settings` (one versioned row per project) and
`project_audit` (append-only change log). The runtime role may insert and update only the
listed columns and cannot delete either table. Database `CHECK` constraints repeat the
API limits, so a bug in the API cannot store an invalid port, path or size.

## Endpoints

| Method and path | Role | Purpose |
|---|---|---|
| `GET /projects?include_archived=false` | read | List active (or all) projects |
| `GET /projects/{slug}` | read | One project's settings |
| `POST /projects` | developer, admin | Create; returns `201` with `version: 1` |
| `PATCH /projects/{slug}` | developer, admin | Change fields; requires `expected_version` |
| `POST /projects/{slug}/archive` | admin | Archive (hide and freeze); requires `expected_version` |
| `GET /projects/{slug}/audit` | admin | Who changed what, with before/after values |

Browser sessions use the existing cookie, `Origin` and `X-CSRF-Token` rules for writes.

## Fields and limits

| Field | Default | Rule |
|---|---|---|
| `slug` | required | 3–40 characters, `a-z`, `0-9`, `-`, starting with a letter. Becomes the Kubernetes name later, so it cannot be changed. Reserved: `release-demo`, `default`, `argocd`, `monitoring`, `jenkins`, `demo-dev`, `platform`, `system`, `kube-*` |
| `display_name` | required | 1–80 characters, no surrounding spaces |
| `repository_url`, `branch` | none | Set together. Plain `https://` URL with no credentials, query or fragment; valid Git branch name |
| `root_directory` | none (repository root) | **App folder**: the folder to build in a monorepo, such as `apps/web`. Always inside the repository: `./a/`, `/a` and `a` all mean `a`; no `..`, no segment starting with `.`; up to 200 characters. `null` or blank clears it |
| `start_command` | none (detected) | **Start command** for builds without a Dockerfile; wins over a Procfile `web:` line and the `start` script. One line, up to 1,000 characters, runs through `sh -c` with `$PORT` set. Ignored, with a warning in the build log, when the app has its own Dockerfile. `null` or blank clears it |
| `port` | `8080` | 1024–65535 (containers run as non-root) |
| `health_path`, `readiness_path` | `/healthz`, `/readyz` | Absolute URL path |
| `replicas` | `2` | 1–5 |
| `cpu_millicores` | `250` | 50–2000 |
| `memory_mib` | `256` | 64–2048 |
| `env` | `{}` | Up to 50 `UPPER_SNAKE_CASE` names, values up to 4096 characters |

`env` is stored in plain text. Names that look like secrets (`PASSWORD`, `SECRET`, `TOKEN`,
`API_KEY`, `PRIVATE_KEY`, `CREDENTIAL`) are rejected: store those as encrypted
[project secrets](secrets.md) instead. Platform names (`APP_REVISION`, `DEMO_MODE`, `KUBERNETES_*`)
are reserved, and a name cannot be both a plain variable and a secret.

## Behaviour

- **Optimistic versioning:** every change must send the `expected_version` it read. A stale
  version gets `409`, and you should re-read and retry. Concurrent writers cannot overwrite each other.
- **No-op updates** that change nothing keep the same version and add no audit entry.
- **Archived** projects are hidden from the default list and reject changes. Their names
  stay taken, so old audit history stays unambiguous.
- **Validation errors** return `422` with `[{"field", "message"}]` for every invalid field.
  Submitted values are never echoed back.

## Example

```sh
KEY=...   # developer or admin key from the protected local credential store
curl -s -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"slug":"shop-api","display_name":"Shop API","repository_url":"https://github.com/acme/shop-api.git","branch":"main","port":3000}' \
  http://127.0.0.1:8090/projects
curl -s -X PATCH -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"expected_version":1,"replicas":3}' http://127.0.0.1:8090/projects/shop-api
```

## Upgrading an existing lab database

Take a backup first, then run the normal migration and grant steps from
[backend hardening](backend-hardening.md): `alembic upgrade head` with the migration
config, then `scripts.provision_backend_roles` (or `configure_database`) so the runtime
role receives the new column grants. The API refuses to start until the database is at
`0004_projects`.

Tests: `backend_tests/test_projects.py` (12 tests against real PostgreSQL).
