# Project builds (source intake and build service)

Phase 1, steps 2–3: a registered project's Git branch can be fetched and built into a
container image, then scanned. A successful build pushed to a registry can then be
deployed: see [deployments](deployments.md).

```
Build now ─► queued ─► fetching ─► building ─► scanning ─► succeeded
                 │          │           │           │
                 └──────────┴───────────┴───────────┴──► failed (stage + reason) / cancelled
```

## Who does what

| Actor | Can |
|---|---|
| read | List builds, open a build, read its live log |
| developer, admin | Start a build (**Build now**), cancel a running build |
| `builder` service role | Claim queued builds, report stages, logs and the result. It cannot sign in to the portal |

Only one build per project can be active at a time; the database enforces this with a unique
index. Each build records the repository, branch and settings version **at request time**, so
editing a project during a build does not change what is built.

## Endpoints

| Method and path | Role |
|---|---|
| `POST /projects/{slug}/builds` | developer, admin |
| `GET /projects/{slug}/builds`, `GET /projects/{slug}/builds/{n}` | read |
| `GET /projects/{slug}/builds/{n}/logs?after=<seq>` | read (incremental, for live logs) |
| `POST /projects/{slug}/builds/{n}/cancel` | developer, admin |
| `POST /builder/claim`, `POST /builder/builds/{id}/events` | builder |

The server enforces the stage order: a build cannot record "building" before a source commit,
or "succeeded" without commit, image and digest. Reports need the current lease, and every
report renews it (120 s). If the worker stops reporting, the build is marked **failed**
("the build worker stopped responding") the next time any worker claims work. It is never
retried silently. Logs are capped at 5,000 lines per build.

## Source intake rules

- `https://` only, with no credentials in the URL. The repository host must resolve to public
  addresses only: loopback, private, link-local and metadata addresses are refused.
- Git runs with no user or system configuration, no credential helpers and no prompts. The
  clone is shallow, single-branch, with no tags, no submodules, no symlinks and no LFS
  downloads. The worker resolves the branch to an exact commit and records it.
- Limits: 200 MB and 20,000 files of source, a 180 s clone timeout, and a 30 s branch lookup.
- `.git` is removed before building, so repository metadata never enters the image.
- Host paths are masked as `<workspace>` in logs.

## Build and scan

- With a `Dockerfile` at the repository root, that Dockerfile is used. The worker warns if its
  `EXPOSE` does not match the project's port.
- Without one, the worker detects the stack and builds with a **generated Dockerfile** (Phase 2,
  step 2). See [building without a Dockerfile](#building-without-a-dockerfile).
- `docker build --pull` with labels for project, build number and commit. The image is tagged
  `<registry or release-lab>/<slug>:<commit12>-b<n>`. With `registry` and `push: true`, the
  image is pushed and recorded by its immutable registry digest.
- Trivy scans for HIGH and CRITICAL vulnerabilities. Any finding fails the build, and the
  findings are recorded. `scan`: `required` (default; fails if Trivy is missing),
  `optional` or `off`.
- Timeouts: 15 min for the build, 10 min for the scan. Cancellation is honoured during a
  running command and between steps.
- **Network failures are named as such.** When reading or cloning the repository, building,
  pushing or scanning fails and the output shows a DNS, connection, TLS or reset error (for
  example `no such host`, `Could not resolve host`, `getaddrinfo EAI_AGAIN`), or a registry rate
  limit (`toomanyrequests`), the failure reason says the build host could not reach the network
  (or was rate limited), that this is not a problem with the project, and to start the build
  again. It does not point at the Dockerfile or the repository URL. If the repository host
  cannot be looked up at all, the reason names both causes (a wrong URL, or the build host
  lost its network), because the two look the same to the resolver.

## Running the worker

```sh
# builder.json (protected file): api_url must be a local http origin
{"api_url": "http://127.0.0.1:8090", "api_key": "<builder key>", "scan": "required",
 "registry": "localhost:5001", "push": true}
RELEASE_BUILDER_CONFIG_FILE=builder.json python -m backend.build_worker
```

Add the builder key's SHA-256 to the API configuration with role `builder`. The worker needs
`git`, `docker` and (for required scans) `trivy` on its `PATH`.

> **Security:** builds execute untrusted Dockerfiles through the container runtime. Run the
> worker on a **dedicated, isolated build host or VM** with no access to production secrets,
> never on the API or cluster host. Stronger isolation (rootless BuildKit, network egress
> rules) is Phase 2 work.

## Building without a Dockerfile

Phase 2, step 2. Most people bring code, not a Dockerfile. When the repository root has no
`Dockerfile`, the worker reads a few well-known files (it never runs repository code to decide)
and writes a platform-owned Dockerfile in the build's work folder, **outside the build context**.
The generated Dockerfile is printed in the build log, and the image is labelled
`release-lab.dockerfile=node|python|static` (or `dockerfile` for the repository's own).

| Detected by (first match) | Stack | Base image | Start command |
|---|---|---|---|
| `package.json` | Node.js 20, 22 or 24 (from `engines.node`, default 22) | `node:<v>-alpine` | Procfile `web:`, else the `start` script (with `prestart`, run directly as `npm start` would), else `node` + `main` / `server.js` / `index.js` / `app.js` |
| `requirements.txt`, `pyproject.toml`, `app.py` or `main.py` | Python 3.11–3.14 (from `.python-version` or `runtime.txt`, default 3.13) | `python:<v>-alpine` | Procfile `web:`, else Django + gunicorn, FastAPI/Starlette + uvicorn (also via `fastapi[standard]`/`[all]`), Flask + gunicorn, else `python main.py` / `app.py` / `server.py` |
| `index.html` in the root, `public/`, `dist/` or `build/` | Static site | `nginxinc/nginx-unprivileged:mainline-alpine` | nginx on the project port; unknown paths serve `index.html` |

- **Node.js:** installs with the lockfile's tool: `npm ci`, `yarn install --frozen-lockfile` /
  `--immutable` (Yarn 2+), or `pnpm install --frozen-lockfile` (Yarn and pnpm through corepack).
  Without a lockfile it uses `npm install` and warns. A `build` script runs after installing;
  then development dependencies are removed (`npm prune --omit=dev`, `pnpm prune --prod`,
  `yarn install --production`; Yarn 2+ keeps them) and `NODE_ENV=production` is set.
  `node_modules/.bin` is on `PATH`, so the start script runs without npm.
- **Python:** `pip install -r requirements.txt`, or `pip install .` for `pyproject.toml`.
  Django projects run `manage.py collectstatic --noinput` at build time (a failure only warns).
  A FastAPI/Starlette app with no server to run it fails the build with a clear reason.
  `Pipfile`-only projects are asked to export a `requirements.txt`. Packages that must be compiled
  may fail on Alpine; the log says to add a `python:<v>-slim` Dockerfile in that case.
- **Every generated image** runs as a non-root user, receives `PORT=<project port>`, exposes that
  port and applies Alpine security updates (`apk upgrade`), so the required scan has a
  realistic chance of passing. A Procfile `web:` command always wins and runs through `sh -c`
  so `$PORT` expands.
- **No package managers at run time.** After installing, the image removes npm, npx, yarn,
  pnpm and corepack (Node) or pip, and setuptools/wheel unless the project lists them (Python).
  Their bundled libraries otherwise fail the HIGH/CRITICAL scan for every app, whatever its own
  code. If the start command itself calls one (for example `web: npm run serve`), it is kept
  and the build log says why.
- **Build context:** a generated `.dockerignore` keeps `.git`, `.env` / `.env.*` (except
  `.env.example`), `node_modules`, virtual environments and Python caches out of the image. The
  repository's own `.dockerignore` rules are appended after these, so they still apply.
- Anything else (Go, Java, Ruby, a Procfile with only static files, ...) fails at the
  **building** stage, with a reason that lists the supported stacks and asks for a Dockerfile.

Tests: `backend_tests/test_buildpacks.py` and the generated-Dockerfile cases in
`backend_tests/test_build_worker.py`.

## App folder and start command

Two project settings cover repositories that are not "one app at the root" (Phase 2,
gap-closing step 1). Each build records both **at request time**, like the branch.

- **App folder** (`root_directory`): only this folder is the build context. The worker looks for
  a `Dockerfile`, `package.json`, `requirements.txt`, `.dockerignore` and so on inside it, and
  logs `Building the app in <folder>/`. A folder that does not exist at the fetched commit (or
  is a symlink) fails the build at **building** and names the setting. A monorepo that needs
  files from outside the folder (shared workspace packages, a root lockfile) needs its own
  Dockerfile in the folder for now.
- **Start command** (`start_command`): replaces the detected start command in the generated
  Dockerfile, ahead of a Procfile `web:` line; the build log says which one was used. It runs
  through `sh -c`, so `$PORT` expands and compound commands work, for example
  `flask --app flaskr init-db && flask --app flaskr run --host 0.0.0.0 --port $PORT`. A static
  site has no start command, so setting one fails with a reason; an app with its own Dockerfile
  keeps its `CMD` and the log warns that the setting was not used.
- Generated Python images make `/app` itself belong to the app user (Node already did), so an
  app can create files next to its code, such as SQLite databases or Flask's instance folder.

Verified on 2026-12-08 with `pallets/flask`, App folder `examples/tutorial` and the start command
above: built, scanned clean, deployed and served (register, log in, post).

## Private repositories

A project can hold one **repository token**: a read-only access token for its repository (on
GitHub, a fine-grained token with read-only "Contents" access to that one repository). Set it on
the project page under **Private repository**, or through the API:

| Method | Path | Role | Notes |
| --- | --- | --- | --- |
| GET | `/projects/{slug}/repository-token` | viewer | `{configured, username, updated_by, updated_at}`; never the token |
| PUT | `/projects/{slug}/repository-token` | developer | `{"token": "...", "username": "optional"}`; username defaults to `x-access-token` (GitHub). GitLab uses `oauth2` |
| POST | `/projects/{slug}/repository-token/remove` | developer | 404 when none is set |

How it is kept to the clone:

- It is stored like a secret: AES-256-GCM with the platform secrets key. The key is bound to a
  separate purpose, so an app-secret ciphertext copied into the token table will not decrypt.
  Changes go to the change history ("Repository token saved / removed"), never the value.
- A build records the token version when it is requested, as it does for the branch. Replacing
  the token later does not change a queued build. Build records show only `uses_repository_token`.
- Only the builder receives the token, in the response to `/builder/claim`. The worker passes it
  to `git ls-remote` and `git clone` as an `Authorization` header, through `GIT_CONFIG_*`
  environment variables scoped to the repository origin. It is never in argv, the URL,
  `.git/config` (which is deleted anyway) or the `docker build` environment. Redirects are
  refused while a token is in use, and any log line that contains it shows `[secret]`.
- If the stored token cannot be decrypted, the build fails at fetching with "Save the token again".
  If the host rejects it, the reason says to check that the token is valid and can read this
  repository.

Verified on 2026-12-08 in the local lab:
- A made-up token on `game-2048` was sent and rejected by GitHub. The build failed with the token
  wording, and the token appeared in no build, worker or API log.
- After removing the token, the next build cloned without credentials.

## Deploy automatically (polling)

A project with **Deploy automatically** on (setting `auto_deploy`, off by default) is built and
deployed when its branch gets a new commit. The platform stays local, so there are no webhooks.
Instead, the build worker polls between builds:

1. About every `watch_seconds` (builder config, default 60; `0` turns polling off), the worker
   calls `POST /builder/watch/claim`. The API returns the opted-in projects that are due. Each
   claim is an atomic upsert on `project_watch`, so two workers never poll the same project at
   once.
2. The worker reads the branch head with `git ls-remote`, using the same isolated git, public-host
   check and repository token as a build. It never clones. It reports
   `POST /builder/watch/{slug}` with `{commit}` or `{error}`. The error is the worker's own
   wording, never git output.
3. The API requests a build (`trigger: auto`, requested by `auto-deploy`) unless:
   - a build is running;
   - that commit already has a successful build;
   - or that commit was already tried. A failed commit is not retried until the branch moves.
4. When an auto build succeeds and is the project's newest build, the API requests a deployment
   through the normal path, with every existing rule applied. If it can't start (for example, a
   deployment is in progress), the reason is shown and the next poll tries again. A build that
   was ever deployed is never deployed again automatically, so a rollback stays rolled back.
   Manual builds are never deployed automatically.

Polling state lives in `project_watch` (last check, branch head, last triggered commit, waiting
reason), not in the settings, so polls don't add settings versions or history entries.
`GET /projects/{slug}/auto-deploy` returns it. The project page shows it while auto-deploy is on.

Verified on 2026-12-09 in the local lab with `render-examples/flask-hello-world`:
- I created the project with auto-deploy on and never pressed Build.
- The poller started build #1, which scanned clean, deployed automatically and served
  "Hello, World!".
- The next poll did nothing.

## Not done yet
More stacks (Go, Java, Ruby), webhooks (once the platform is publicly reachable), SSH deploy keys
and isolated build sandboxes.

Tests: `backend_tests/test_project_builds.py` (9, PostgreSQL), `backend_tests/test_auto_deploy.py` (6, PostgreSQL),
`backend_tests/test_repo_tokens.py` (7, PostgreSQL) and `backend_tests/test_build_worker.py`
(31, with a real local Git repository and stand-ins for Docker and Trivy).
