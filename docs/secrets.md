# Project secrets

Phase 2, step 3. Most real apps need values that must not sit in plain settings: a database URL
with a password, an API token, a signing key. Before this step, environment variable names that
looked like secrets were rejected. Now each project has **secrets**. Their values are encrypted
in the database, nobody can read them back through the API, and the app receives them as
environment variables.

## What people do

| Method and path | Project role | Purpose |
|---|---|---|
| `GET /projects/{slug}/secrets` | viewer | Names, who changed each one last, and when. **Never values** |
| `PUT /projects/{slug}/secrets/{NAME}` with `{"value": "..."}` | developer | Add or replace a secret |
| `POST /projects/{slug}/secrets/{NAME}/remove` | developer | Remove a secret |

- Names follow the environment variable rules (`UPPER_SNAKE_CASE`, at most 64 characters).
  `PORT`, `APP_REVISION`, `DEMO_MODE`, `DEMO_FAULT_FILE` and `KUBERNETES_*` belong to the platform.
- Values are 1 byte to 16 KiB and cannot contain NUL. Multi-line values such as PEM keys are fine.
  A project can have up to 50 secrets.
- A name cannot be both a plain environment variable and a secret. Each side rejects a clash
  with a message that names the other.
- Plain `env` still rejects names that look like secrets (`PASSWORD`, `TOKEN`, `API_KEY` …).
  The message now points to project secrets.
- Validation errors never repeat the submitted value.
- A change applies to the **next deployment**. The running version keeps the values it started with.
  Changing a secret allows the same build to be deployed again.
- The project change history records `secret_added`, `secret_changed` and `secret_removed`
  with the name and the person. It never records a value.

## How values are protected

- **At rest:** AES-256-GCM (`cryptography` package) with a random 96-bit nonce per value. The
  ciphertext is bound to its row id, project and name, so a value copied to another row or
  project cannot be decrypted. Keys live in the API configuration file, not in the database,
  so a database backup alone does not reveal values.
- **Immutable rows:** setting a secret adds a new row and marks the previous one replaced. The
  runtime database role can only insert rows and set `replaced_at`/`replaced_by`. It cannot
  change or delete a value (`backend/security.py`).
- **Pinned per deployment:** a deployment records `{name: version id}` in its settings snapshot,
  never the value. A **rollback restores the exact values** the previous version ran with,
  even if the secret was changed or removed since.
- **Only the deployer sees plaintext:** values are decrypted in the API when the deploy worker
  claims a deployment, and sent only in that response (to the `deployer` role over the local
  API origin). No endpoint for people returns them.
- **In the cluster:** values go into an immutable Kubernetes `Secret` named
  `app-secrets-<hash of version ids>`, and the container reads them with `secretKeyRef`. Pod
  specs contain references only. Each new set of values gets a new Secret object, so pods of the
  old version keep their values during a rolling update. Once a version is live (or restored),
  the worker deletes the Secret objects of versions that no longer serve.
- **Recorded digest:** `manifest_sha256` is computed over a copy with version ids in place of
  values. It changes when a secret changes, but it cannot be used to guess a value.
- **Logs:** before any line leaves the deploy worker, it replaces each secret value (and each
  line of a multi-line value) with `[secret]`. That covers app logs collected for a diagnosis.
  Values shorter than 4 characters are not masked.

## Failure cases

| Situation | What happens |
|---|---|
| The platform has no key configured | Setting a secret returns `503` with "Secrets are not enabled on this platform". Listing works |
| A key was removed while values still used it | Claiming the deployment fails it at once, before anything is applied, naming the secret and key id |
| The previous version's secrets cannot be read | The new version is deployed, but automatic rollback is not possible. If it fails, nothing is scaled down (old pods keep serving) and the deployment says the project needs attention |

## Operator setup

Add a `secrets` block to the API configuration (`RELEASE_CONFIG_FILE`):

```json
"secrets": {"active": "k1", "keys": {"k1": "<base64 of 32 random bytes>"}}
```

Generate a key with `python -c "from backend.secrets_store import new_key; print(new_key())"`.
Keep the configuration file protected (it already holds the database password and API key
hashes), and back up the keys separately from the database.

**Rotating:** add a new key, make it `active` and restart the API. New values use the new key,
and old values stay readable while their key is listed. After every secret has been set again,
the old key can be removed.

## In the console

The project page has a **Secrets** panel (between Builds and Members), built on the endpoints above.

- Everyone with access sees each secret's name, who set it last and when. Values show as dots;
  the panel never receives one.
- Developers add a secret with a name and a value. The value field is a password field, or a
  text area for multi-line values such as PEM keys. Names are uppercased as you type. The panel
  checks the API's rules before sending: reserved names, clashes with plain environment
  variables, duplicates, 50 secrets, 16 KiB counted in bytes, no NUL. Messages never repeat the
  value.
- **Replace** locks the name and asks for a new value. **Remove** asks for confirmation in the row
  (no browser dialog).
- After a change, a notice says it applies on the next deployment. When a version is live, it
  offers **Redeploy build #N**, which deploys the live build again with the new values.
- The change history shows "Secret X added / replaced / removed", never a value.

Verified in Chrome on 2026-12-08 (`flask-tutorial`): a reserved name was refused; `SECRET_KEY`
was added; Redeploy went live with the pod referencing `app-secrets-<hash>` (no value in the pod
spec, the right value inside the container); then replaced and removed.

## Not done yet

- Build-time secrets (for example a token for a private package registry). Secrets reach the
  running app only, never `docker build`.
- Reading a value back, or showing a fingerprint of it. This is deliberate: a value is set,
  never shown.
- The deploy worker writes the manifest, including Secret data, to its temporary work folder
  (created private and deleted after each deployment) before `kubectl apply`.
