# Project builds (source intake and build service)

Phase 1, steps 1–2: a registered project's Git branch can be fetched and built into a
container image, then scanned. **Deployment is not connected yet.** A successful build
ends with an image ready for the next step.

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

- A `Dockerfile` is required at the repository root (Phase 1). The worker warns if its
  `EXPOSE` does not match the project's port.
- `docker build --pull` with labels for project, build number and commit. The image is tagged
  `<registry or release-lab>/<slug>:<commit12>-b<n>`. With `registry` and `push: true`, the
  image is pushed and recorded by its immutable registry digest.
- Trivy scans for HIGH and CRITICAL vulnerabilities. Any finding fails the build, and the
  findings are recorded. `scan`: `required` (default; fails if Trivy is missing),
  `optional` or `off`.
- Timeouts: 15 min for the build, 10 min for the scan. Cancellation is honoured during a
  running command and between steps.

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

## Not done yet
Deploying built images (per-project Kubernetes templates), building without a Dockerfile,
private repositories, push webhooks and isolated build sandboxes.

Tests: `backend_tests/test_project_builds.py` (9, PostgreSQL) and
`backend_tests/test_build_worker.py` (17, with a real local Git repository and stand-ins for
Docker and Trivy).
