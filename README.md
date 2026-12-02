# Release Lab end-to-end sample app

Used by `.github/workflows/e2e-deploy.yml` on the main project branch. It serves `/`, `/healthz` and
`/readyz` on `$PORT` (default 8080), and exits with an error when `GREETING` is not set. That
exit is on purpose: the test uses it to check crash diagnosis and automatic rollback.
