# Release Lab end-to-end sample app

Used by `.github/workflows/e2e-deploy.yml` on the main project branch.

- `/`, `/healthz`, `/readyz` are static pages on `$PORT` (default 8080).
- `/cgi-bin/check` answers `ok`. With `MODE=error` it returns HTTP 500; with `MODE=slow` it takes 2 s.
  Health checks stay green either way, so only the release check (error rate / latency) can catch it.
- Without `GREETING` the app exits on start, on purpose, to test crash diagnosis and rollback.
