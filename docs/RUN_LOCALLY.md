# Run the platform on any computer

This guide sets up the whole platform on one laptop or desktop (Windows, macOS or Linux) from a fresh
`git clone`. When you finish you will have:

- the **web portal and API** at http://127.0.0.1:8090/
- a **build worker** that clones a Git repository, builds an image, scans it with Trivy and pushes it
- a **deploy worker** that runs the image on a local Kubernetes cluster
- deployed apps live at `http://<project>.localtest.me:8081`

One script, `scripts/local_dev.py`, does the setup. Everything it creates lives in `.local/` (ignored by Git)
and in Docker. It generates new keys and passwords on each computer, so nothing secret is in the repository.

---

## 0. What the computer needs

| | Minimum | Recommended |
|---|---|---|
| RAM | 8 GB | 16 GB |
| Free disk | 15 GB | 30 GB |
| CPU | 4 cores, virtualization enabled in BIOS | 8 cores |
| OS | Windows 10/11 (64-bit), macOS 13+, Ubuntu 22.04+ | |

You also need an internet connection for the first run, which downloads images and packages.

---

## 1. Install the tools (once per computer)

You need: **Docker**, **k3d**, **kubectl**, **Git**, **Python 3.12+**, **Node.js 20+**, and optionally **Trivy**
(without Trivy, builds still work but skip the vulnerability scan).

### Windows 10/11

Open **PowerShell** and run:

```powershell
wsl --install            # restart Windows if it asks
winget install -e --id Docker.DockerDesktop
winget install -e --id Git.Git
winget install -e --id Python.Python.3.12
winget install -e --id OpenJS.NodeJS.LTS
winget install -e --id k3d.k3d
winget install -e --id Kubernetes.kubectl
winget install -e --id AquaSecurity.Trivy
```

Then **start Docker Desktop** and wait until it says *Engine running*. Close and reopen PowerShell so the
new tools are on your PATH.

> Docker stores its data on C: by default. If C: has less than 20 GB free, open
> Docker Desktop → Settings → Resources → Advanced → *Disk image location* and choose another drive.

### macOS

Install [Homebrew](https://brew.sh), then:

```bash
brew install --cask docker
brew install git python@3.12 node k3d kubectl trivy
open -a Docker      # wait until Docker Desktop is running
```

### Ubuntu / Debian Linux

```bash
# Docker Engine: https://docs.docker.com/engine/install/ubuntu/  then:
sudo usermod -aG docker $USER && newgrp docker
sudo apt install -y git python3 python3-venv python3-pip
# Node.js 20+: https://nodejs.org/en/download (or: curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt install -y nodejs)
curl -s https://raw.githubusercontent.com/k3d-io/k3d/main/install.sh | bash
sudo snap install kubectl --classic
# Trivy (optional): https://trivy.dev/latest/getting-started/installation/
```

Check that everything is installed:

```bash
docker info   # must not show an error
k3d version
kubectl version --client
git --version
python --version   # 3.12 or newer (use python3 on macOS/Linux)
node --version     # 20 or newer
```

---

## 2. Get the code

```bash
git clone https://github.com/muhaddasgujjar/devops-auto-deployment.git
cd devops-auto-deployment
```

---

## 3. Create the Python environment (once)

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt
```

**macOS / Linux:**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements-backend.txt
```

In the rest of this guide, `PY` means `.\.venv\Scripts\python.exe` on Windows and `.venv/bin/python`
on macOS/Linux.

```bash
PY scripts/local_dev.py check
```

Every line should say `ok`.

---

## 4. Set everything up

```bash
PY scripts/local_dev.py up
```

The first run takes about **5–10 minutes** because it downloads images. It:

1. starts **PostgreSQL** in Docker (container `rl-postgres`, port 55432, data in volume `rl-pgdata`)
2. starts a **local image registry** (container `rl-registry`, port 5001)
3. creates a **k3d Kubernetes cluster** `release-lab` (apps on port 8081)
4. writes the config files to `.local/cfg/` with new random keys
5. creates the database tables
6. creates the platform admin account **`admin`** with a random password, saved in `.local/admin-password.txt`
7. builds the web portal (`npm ci` + `npm run build`)

At the end it prints the portal address and the admin password.

---

## 5. Start the platform

```bash
PY scripts/local_dev.py run
```

This runs the API, the build worker and the deploy worker in one window. Lines start with `[api]`,
`[builder]` or `[deployer]`. Logs are also saved in `.local/logs/`. **Keep this window open.**
Press **Ctrl+C** to stop all three.

Open **http://127.0.0.1:8090/** in your browser and sign in as `admin` with the password from step 4
(or from `.local/admin-password.txt`). You can also create a normal account from the sign-up page.

---

## 6. Deploy your first app

In the portal open **Projects → New project** and fill in:

| Field | Example that works |
|---|---|
| Project name | `node-demo` |
| Git repository (https) | `https://github.com/heroku/node-js-getting-started` |
| Branch | `main` |

Leave the other fields as they are and click **Create project**. On the project page:

1. Click **Build now**. Follow the build log: fetching → building → scanning → pushing.
2. When the build has succeeded, click **Deploy this** next to it.
3. When the deployment says live, open **http://node-demo.localtest.me:8081**.

To deploy automatically on every push, turn on **auto-deploy** in the project settings.

Other repositories that work: `https://github.com/render-examples/flask-hello-world` (branch `main`),
and `https://github.com/gabrielecirulli/2048` (branch `master`, a static site).

> `localtest.me` is a public name that always points to 127.0.0.1, so the app address only works on the
> same computer.

---

## 7. Everyday use

| Task | Command |
|---|---|
| Start after a reboot | Start Docker Desktop, then `PY scripts/local_dev.py up`, then `PY scripts/local_dev.py run` |
| See what is running | `PY scripts/local_dev.py status` |
| Stop the platform | Ctrl+C in the `run` window, then `PY scripts/local_dev.py down` |
| After `git pull` | `PY -m pip install -r requirements-backend.txt`, then `PY scripts/local_dev.py up --rebuild-frontend` |
| Start over (deletes all data) | `PY scripts/local_dev.py reset --yes`, then `up` |
| Portal only, no workers | `PY scripts/local_dev.py run --api-only` |
| No Kubernetes (builds only) | `PY scripts/local_dev.py up --no-cluster` |

`up` is safe to run again at any time: it keeps your data, keys and admin password.

---

## 8. Optional: Google and GitHub sign-in

By default people sign in with a username and password. To add Google or GitHub buttons:

1. Create the OAuth apps as described in [docs/accounts.md](accounts.md). Use these callback URLs:
   - Google: `http://127.0.0.1:8090/auth/google/callback`
   - GitHub: `http://127.0.0.1:8090/auth/github/callback`
2. Set the credentials and run `up` again:

   ```powershell
   # Windows PowerShell
   $env:GOOGLE_CLIENT_ID="..."; $env:GOOGLE_CLIENT_SECRET="..."
   $env:GITHUB_CLIENT_ID="..."; $env:GITHUB_CLIENT_SECRET="..."
   .\.venv\Scripts\python.exe scripts/local_dev.py up
   ```

   ```bash
   # macOS / Linux
   export GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... GITHUB_CLIENT_ID=... GITHUB_CLIENT_SECRET=...
   .venv/bin/python scripts/local_dev.py up
   ```

The credentials are saved in `.local/cfg/runtime.json` and kept by later `up` runs. Never commit them.

---

## 9. Run the tests (optional)

```bash
PY -m pip install -r requirements-validation.txt
PY -m unittest discover -s tests -v                    # core tests, no database needed
cd frontend && npm test                                # portal tests
```

The backend tests in `backend_tests/` need the PostgreSQL from step 4. Set `PYTHONPATH` to the repository
root and `backend_tests`, and `RELEASE_CONFIG_FILE` to `.local/cfg/runtime.json`.

---

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| `check` says Docker is not running | Start Docker Desktop and wait for *Engine running*. |
| Docker Desktop will not start on Windows | Run `wsl --update` and restart. Check that C: (or Docker's disk drive) has free space. |
| `port is already allocated` (5001, 8081, 8090, 55432 or 6550) | Another program uses that port. Stop it, or stop the other Docker container (`docker ps`). |
| Build fails at **fetching** with a network error | Check your internet connection or GitHub access (`git ls-remote <repo-url>`). Retry. |
| Build fails with `no such host` right after Docker starts | Docker's DNS needs a minute. Run `docker pull alpine` until it works, then retry. |
| First build is slow at **scanning** | Trivy downloads its vulnerability database the first time (a few minutes). |
| Cluster commands hang or return `EOF` after a Docker restart | `k3d cluster stop release-lab`, then `PY scripts/local_dev.py up`. |
| Pods fail with `exec format error` or `no users found` | The cluster's image cache is damaged after an unclean shutdown. Easiest fix: `k3d cluster delete release-lab`, then `up`. |
| `Cannot reach PostgreSQL` / password errors | The database volume belongs to an older setup. Run `reset --yes`, then `up`. |
| App deploy fails with a crash diagnosis | Read the message in the portal: usually the app needs an environment variable or secret. Add it under the project's **Secrets** and redeploy. |
| Portal is blank or old after `git pull` | `PY scripts/local_dev.py up --rebuild-frontend` |

---

## 11. Let an AI coding tool do the setup

You can give an AI coding agent (Claude Code, Cursor, Copilot agent mode, Windsurf, Codex and similar) the
prompt below. It needs permission to run terminal commands on your computer. Install Docker Desktop
yourself first, because it needs a restart and an administrator password.

```text
Set up and run the "devops-auto-deployment" platform on this computer from its GitHub repository.

Repository: https://github.com/muhaddasgujjar/devops-auto-deployment.git
Full instructions are in docs/RUN_LOCALLY.md in that repository: read the whole file first and follow it.

Steps:
1. Detect my operating system. Check whether Docker, k3d, kubectl, Git, Python 3.12+, Node.js 20+ and Trivy
   are installed (run each one's version command). Install the missing ones with the commands in section 1
   of docs/RUN_LOCALLY.md for my OS. Ask me before anything that needs administrator rights or a restart.
   If Docker is installed but not running, ask me to start Docker Desktop and wait until `docker info` works.
2. Clone the repository (skip if already cloned) and cd into it.
3. Create the .venv and install requirements-backend.txt into it (section 3).
4. Run `python scripts/local_dev.py check` with the venv's Python. Fix anything not "ok".
5. Run `python scripts/local_dev.py up` with the venv's Python. If it fails, read the error, use the
   troubleshooting table in section 10, fix the cause and run `up` again. Do not edit the project's source
   code to make setup pass, and do not delete Docker volumes or clusters without asking me.
6. Start `python scripts/local_dev.py run` in the background and wait until http://127.0.0.1:8090/ answers.
   Confirm the [builder] and [deployer] lines say "idle".
7. Tell me: the portal address, the admin username "admin" and the password from .local/admin-password.txt,
   and how to deploy a first app (section 6). Do not print other contents of .local/.
```

---

## What runs where

```
 Browser ──► API + portal (127.0.0.1:8090) ──► PostgreSQL (Docker, 127.0.0.1:55432)
                  ▲          ▲
                  │          └── deploy worker ──► k3d cluster "release-lab" ──► apps at *.localtest.me:8081
                  └── build worker ──► git clone → docker build → trivy → push to registry (127.0.0.1:5001)
```

The recovery and notification workers (see [recovery.md](recovery.md) and [monitoring.md](monitoring.md))
are Linux-only, so this guide does not start them; a failed release is still rolled back by the deploy worker.
