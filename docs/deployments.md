# Project deployments

Phase 1, steps 4–5: a successful build can be deployed to Kubernetes in the project's own
namespace and given a **public address**. The new version must pass health checks and a
**metric-based release check** (error rate and p95 latency through the public address).
A failed update is rolled back to the live version automatically, with a plain-language diagnosis.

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
| Ingress `app` | Public host `<slug>.<base_domain>` routed by the cluster's ingress controller (Traefik on k3s/k3d), when the deployer has ingress settings |
| NetworkPolicy | Ingress only from the same namespace, namespaces labelled `release-lab/ingress=true`, and the ingress controller pods |

Rendering is deterministic. The manifest's SHA-256 is recorded, and a rollback re-renders the
previous deployment exactly, with its own image and settings.

## Verification and failure handling
1. `kubectl apply --server-side --field-manager=release-lab`. If that fails, the reason
   separates three cases: `kubectl` missing, cluster unreachable, or Kubernetes rejected the
   change (with its message).
2. `kubectl rollout status` (180 s): new pods must pass their probes before old ones stop.
   Probes send `Host: localhost` rather than the pod IP, so frameworks that check the Host header
   (Django `ALLOWED_HOSTS`, Rails host authorization) answer them.
3. A stability window (15 s): pods must stay ready with no new restarts.
4. If it fails, the diagnosis reads pod status and names the most fundamental cause first:
   image pull failure, container config error, out of memory, crashing (with the app's last
   30 log lines), no cluster capacity, failing readiness check (with path and port), or
   startup check not passing. For a container that is running but failing its checks, its current
   log lines are shown too (usually the app's error). A start command that exits with code 0 is
   reported as "finishes instead of keeping a web server running". A public address answering
   400 is explained as the app rejecting the public host name.
5. **Release check** (when ingress is configured): wait until the public route answers the
   readiness path, then send 40 requests to the project's **check path** through the ingress
   controller. Server errors (5xx), timeouts and connection failures count as errors; 4xx is
   the app answering, unless 90 % or more of the responses are 4xx: then the version is refusing
   nearly everyone (wrong check path, sign-in required, host name rejected) and the check fails. The error percentage and p95 latency must stay within the project's
   **max errors %** and **max p95 ms** (defaults: `/`, 5 %, 1000 ms). The measured numbers,
   status codes and verdict are stored with the deployment and shown in the portal.
6. If a previous version was live, it is **restored** (state `rolled_back`), with the exact
   [secret](secrets.md) values it ran with. On a first
   deployment, the failed version is scaled to zero so it stops restarting.

If the deploy worker stops reporting, the deployment is marked failed with a warning that the
cluster may be partly updated.

Limitation: the release check runs **after** the rollout completes, so a version that passes its
health checks but returns errors serves real traffic for the check window (about 10–20 s) before
it is rolled back. Pre-switch canary analysis (Argo Rollouts) is Phase 2.

## Running the deploy worker

```sh
# deployer.json (protected): api_url must be a local http origin
{"api_url": "http://127.0.0.1:8090", "api_key": "<deployer key>",
 "kubeconfig": "/path/to/deployer.kubeconfig", "context": "k3d-release-lab",
 "ingress": {"class_name": "traefik", "base_domain": "localtest.me",
             "controller_namespace": "kube-system", "controller_labels": {"app.kubernetes.io/name": "traefik"},
             "public_port": 8081, "probe_origin": "http://127.0.0.1:8081"}}
RELEASE_DEPLOYER_CONFIG_FILE=deployer.json python -m backend.deploy_worker
```

Give the API configuration the deployer key's SHA-256 with role `deployer`. The deployer's
kubeconfig should be limited to `rl-*` namespaces, Namespace creation, and the resource kinds
above. The builder must push to a registry that the cluster can pull from (for k3d:
`registry.localhost:5001`).

`probe_origin` must be a local address that reaches the ingress controller (for k3d:
`-p '8081:80@loadbalancer'`). `localtest.me` resolves to 127.0.0.1, so on the same machine
`http://<slug>.localtest.me:8081` opens the app in a browser. Without `ingress`, apps stay
cluster-internal and the release check is skipped with a warning.

## Not done yet
- **TLS** and real DNS for public addresses.
- **Pre-switch canary analysis** and real-user traffic metrics (Prometheus) instead of synthetic requests.
- **GitOps:** writing manifests to environment Git for Argo CD, instead of applying directly.
- Secrets, and egress network isolation.

Tests: `backend_tests/test_project_deployments.py` (7, PostgreSQL) and
`backend_tests/test_deploy_worker.py` (15, rendering, diagnosis, worker against a scripted
`kubectl`).
