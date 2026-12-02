# Project deployments

Phase 1, step 4: a successful build can be deployed to Kubernetes in the project's own
namespace. The new version is checked before it serves traffic, and a failed update is
rolled back to the live version automatically, with a plain-language diagnosis.

```
Deploy this build ─► queued ─► applying ─► verifying ─► live   (previous live ► superseded)
                                   │            │
                                   │            ├─► rolled_back  (previous version restored and serving)
                                   └────────────┴─► failed       (stage + reason + diagnosis)
```

## Rules
- Only **succeeded** builds whose image was **pushed to a registry** (`repo@sha256:…`) can be
  deployed. Images are always referenced by immutable digest.
- One deployment in progress per project, and **exactly one live version**. Both are enforced
  by unique indexes in PostgreSQL.
- Project settings are **frozen when the deployment is requested**: port, paths, replicas,
  CPU, memory and environment variables. Redeploying the same build is allowed only when the
  settings changed.
- **Rollback:** open the project and press **Redeploy** on an older, superseded deployment.

## What gets created (namespace `rl-<slug>`)

| Resource | Purpose |
|---|---|
| Namespace | Pod Security `baseline` enforced, `restricted` warnings |
| ResourceQuota | Caps pods, CPU and memory for the project |
| ServiceAccount `app` | No API token mounted |
| Deployment `app` | Rolling update with `maxUnavailable: 0`, so serving capacity never drops. Startup, readiness and liveness probes come from the project's paths. CPU/memory limits; seccomp `RuntimeDefault`; no privilege escalation; all capabilities dropped. `PORT` is set to the configured port unless the project sets it |
| Service `app` | Port 80 → container port; reachable inside the cluster at `app.rl-<slug>` |
| NetworkPolicy | Ingress only from the same namespace or namespaces labelled `release-lab/ingress=true` |

Rendering is deterministic. The manifest's SHA-256 is recorded, and a rollback re-renders the
previous deployment exactly, with its own image and settings.

## Verification and failure handling
1. `kubectl apply --server-side --field-manager=release-lab`. If that fails, the reason
   separates three cases: `kubectl` missing, cluster unreachable, or Kubernetes rejected the
   change (with its message).
2. `kubectl rollout status` (180 s): new pods must pass their probes before old ones stop.
3. A stability window (15 s): pods must stay ready with no new restarts.
4. If it fails, the diagnosis reads pod status and names the most fundamental cause first:
   image pull failure, container config error, out of memory, crashing (with the app's last
   30 log lines), no cluster capacity, failing readiness check (with path and port), or
   startup check not passing.
5. If a previous version was live, it is **restored** (state `rolled_back`). On a first
   deployment, the failed version is scaled to zero so it stops restarting.

If the deploy worker stops reporting, the deployment is marked failed with a warning that the
cluster may be partly updated.

## Running the deploy worker

```sh
# deployer.json (protected): api_url must be a local http origin
{"api_url": "http://127.0.0.1:8090", "api_key": "<deployer key>",
 "kubeconfig": "/path/to/deployer.kubeconfig", "context": "k3d-release-lab"}
RELEASE_DEPLOYER_CONFIG_FILE=deployer.json python -m backend.deploy_worker
```

Give the API configuration the deployer key's SHA-256 with role `deployer`. The deployer's
kubeconfig should be limited to `rl-*` namespaces, Namespace creation, and the resource kinds
above. The builder must push to a registry that the cluster can pull from (for k3d:
`registry.localhost:5001`).

## Not done yet
- **Release checks for any app:** error-rate and latency analysis per project; today readiness
  and stability checks gate the release.
- **Exposing apps outside the cluster** (Ingress/URL per project).
- **GitOps:** writing manifests to environment Git for Argo CD, instead of applying directly.
- Secrets, and egress network isolation.

Tests: `backend_tests/test_project_deployments.py` (7, PostgreSQL) and
`backend_tests/test_deploy_worker.py` (15, rendering, diagnosis, worker against a scripted
`kubectl`).
