# Marketing site

The public site lives in `marketing/site/` (`index.html`, `site.css`, `site.js`) and the lab serves
it at **`/site/`**. The console stays at `/`.

- **Same security headers as the portal.** No inline scripts, styles, style attributes or event
  handlers, and nothing loaded from other hosts, so it runs under `script-src 'self'` /
  `style-src 'self'`. `backend_tests/test_site.py` enforces this.
- **Links into the lab.** "Sign in" opens the console; "Start deploying", "Deploy your first
  project" and "Get started" open the console's projects page (after sign-in).
- **Live status.** The footer reads `GET /health/live` (no key) and shows *Lab online*,
  *Lab not responding* or *Lab status unavailable*.
- **Access requests.** Set `<meta name="lab-contact" content="ops@example.com">` to have the form
  open an email to that address. Left empty (the default), the form tells people to sign in.
- **Hosting it elsewhere** (for example on its own domain): set
  `<meta name="lab-portal" content="https://lab.example.com/">`. The status line then needs the
  lab to allow that origin; otherwise it shows *Lab status unavailable*.
- Another copy of the site can be served with `RELEASE_SITE_DIRECTORY=<folder>`.
- Stacks are listed only if the lab builds them without a Dockerfile (Python, Node.js, static
  sites); anything else is "Any Dockerfile". Prices are placeholders.
- **Claims match what projects get.** A project is deployed with a rolling update and a release
  check of 40 requests through its public address; a failed release re-applies the previous
  version. Canary analysis, Git-based recovery and alerts belong to the demo app, so the site
  does not promise them for projects.
- **Other pages.** Unknown `#/` routes show a not-found page. `favicon.svg` and Open Graph tags
  give a tab icon and a share preview (title and description, no image).
- The console's sign-in page links back to the site at `/site/`.

The CI build context, the backend image (`/app/marketing/site`) and the service snapshot include
the site.
