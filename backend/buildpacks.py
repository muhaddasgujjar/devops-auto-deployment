"""Generated Dockerfiles for projects that do not bring their own.

The build worker calls `detect()` when a repository has no Dockerfile at its root. It looks at a
few well-known files (never runs repository code) and returns a platform-owned Dockerfile for one
of three stacks: Node.js, Python or a static site. The images run as a non-root user, listen on
the project's port (also passed as PORT) and use Alpine bases so the required vulnerability scan
has a realistic chance of passing. Anything else gets an actionable "add a Dockerfile" reason.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

NODE_VERSIONS, NODE_DEFAULT = ('20', '22', '24'), '22'
PYTHON_VERSIONS, PYTHON_DEFAULT = ('3.11', '3.12', '3.13', '3.14'), '3.13'
# mainline, not stable: nginx comes from nginx.org's repo, so `apk upgrade` cannot patch it, and the
# stable tag can lag behind nginx security fixes long enough to fail the required scan.
NGINX_IMAGE = 'nginxinc/nginx-unprivileged:mainline-alpine'
STATIC_ROOTS = ('.', 'public', 'dist', 'build')
# Kept out of every generated build context; the repository's own .dockerignore is appended after
# these, so its rules (including `!` re-includes) still win.
DEFAULT_IGNORE = ('.git', '.env', '.env.*', '!.env.example', 'node_modules', '**/node_modules', '.venv', 'venv',
                  '__pycache__', '**/__pycache__', '*.pyc', 'Dockerfile.generated*')
SUPPORTED = ('Builds without a Dockerfile support Node.js (package.json), Python (requirements.txt, pyproject.toml, '
             'app.py or main.py) and static sites (index.html). Otherwise add a Dockerfile next to the app (the repository root, or the App folder if set).')
SAFE_PATH = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}')
MODULE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,99}')


class Unsupported(Exception):
    """The project cannot be built without a Dockerfile; the message tells the owner what to do."""


@dataclass
class Plan:
    kind: str                     # node | python | static
    label: str                    # shown in the build log
    dockerfile: str
    notes: list = field(default_factory=list)   # warnings for the build log


def read(source, name, limit=256 * 1024):
    """Text of a small regular file in the repository, or None."""
    path = source / name
    if path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > limit:
        raise Unsupported(f'{name} is larger than {limit // 1024} KB, so the project type could not be detected safely. '
                          'Add a Dockerfile next to the app.')
    return path.read_text(encoding='utf-8', errors='replace')


def procfile_command(source):
    """The `web:` command of a Procfile, which overrides the detected start command."""
    text = read(source, 'Procfile', 64 * 1024)
    if text is None:
        return None
    for line in text.splitlines():
        match = re.fullmatch(r'\s*web\s*:\s*(.+?)\s*', line)
        if match:
            command = match[1]
            if len(command) > 1000 or '\x00' in command:
                raise Unsupported('The web command in the Procfile is too long. Keep it on one line under 1,000 characters.')
            return command
    return None


def exec_form(*args):
    return json.dumps(list(args))


def shell_cmd(command):
    """CMD running a shell command, so $PORT expands; `exec` keeps signals reaching the app.

    A compound command (`a && b`, pipes, `;`) runs as written: `exec` would replace the shell after the first part."""
    compound = re.search(r'&&|\|\||[;|&\n]', command)
    return 'CMD ' + exec_form('sh', '-c', command if compound else 'exec ' + command)


# Package managers are needed to install dependencies, not to run the app. Their own bundled
# libraries (pip vendors urllib3 and msgpack; npm ships tar, cross-spawn, sigstore...) are a steady
# source of HIGH vulnerabilities, which would fail the required scan for every app regardless of its
# own code. So the final image drops them, unless the start command itself calls one.
NODE_TOOLS = ('/usr/local/lib/node_modules/npm', '/usr/local/lib/node_modules/corepack', '/usr/local/bin/npm',
              '/usr/local/bin/npx', '/usr/local/bin/corepack', '/usr/local/bin/yarn', '/usr/local/bin/yarnpkg',
              '/usr/local/bin/pnpm', '/usr/local/bin/pnpx', '/opt/yarn-*', '/home/node/.npm', '/home/node/.cache')
NODE_TOOL_WORDS = re.compile(r'(?<![\w./-])(npm|npx|yarn|yarnpkg|pnpm|pnpx|corepack)(?![\w.-])')
PIP_WORDS = re.compile(r'(?<![\w./-])(pip3?|ensurepip)(?![\w.-])|-m\s+pip\b')
KEPT_TOOL_NOTE = ('The start command calls {tool}, so it stays in the image. Its bundled libraries may fail the '
                  'vulnerability scan; start the app directly (for example "node server.js") to avoid that.')


def pick_version(requested, allowed, default, what, notes):
    if requested is None:
        return default
    if requested in allowed:
        return requested
    notes.append(f'{what} {requested} is not offered for builds without a Dockerfile; using {what} {default}. '
                 f'Offered: {", ".join(allowed)}.')
    return default


# ------------------------------------------------------------------ Node.js
def node_plan(source, port, web):
    try:
        package = json.loads(read(source, 'package.json'))
    except ValueError:
        raise Unsupported('package.json is not valid JSON. Fix it and build again.') from None
    if not isinstance(package, dict):
        raise Unsupported('package.json must contain a JSON object.')
    scripts = package.get('scripts') if isinstance(package.get('scripts'), dict) else {}
    notes = []
    engines = package.get('engines') if isinstance(package.get('engines'), dict) else {}
    wanted = re.search(r'\d+', str(engines.get('node', ''))) if engines.get('node') else None
    version = pick_version(wanted[0] if wanted else None, NODE_VERSIONS, NODE_DEFAULT, 'Node.js', notes)

    manager_field = str(package.get('packageManager', ''))
    if (source / 'pnpm-lock.yaml').is_file() or manager_field.startswith('pnpm@'):
        manager, install = 'pnpm', 'pnpm install --frozen-lockfile'
    elif (source / 'yarn.lock').is_file() or manager_field.startswith('yarn@'):
        berry = (source / '.yarnrc.yml').is_file() or re.match(r'yarn@[2-9]', manager_field)
        manager, install = 'yarn', 'yarn install --immutable' if berry else 'yarn install --frozen-lockfile'
    elif (source / 'package-lock.json').is_file() or (source / 'npm-shrinkwrap.json').is_file():
        manager, install = 'npm', 'npm ci'
    else:
        manager, install = 'npm', 'npm install'
        notes.append('No lockfile was found, so dependency versions can change between builds. Commit package-lock.json '
                     '(or yarn.lock / pnpm-lock.yaml) for repeatable builds.')

    script = lambda name: scripts[name].strip() if isinstance(scripts.get(name), str) and scripts[name].strip() else None
    if web:
        command = web
        start = shell_cmd(web)
    elif script('start'):
        # What `npm start` would run, without npm: its prestart hook, then the script, with node_modules/.bin on PATH.
        command = ' && '.join(filter(None, (script('prestart'), script('start'))))
        if len(command) > 1000 or '\x00' in command:
            raise Unsupported('The "start" script in package.json is too long. Keep it under 1,000 characters.')
        start = shell_cmd(command)
    else:
        main = package.get('main') if isinstance(package.get('main'), str) else None
        candidates = ([main] if main else []) + ['server.js', 'index.js', 'app.js', 'main.js']
        entry = next((c for c in candidates if SAFE_PATH.fullmatch(c) and '..' not in c and (source / c).is_file()), None)
        if not entry:
            raise Unsupported('package.json has no "start" script and no server.js, index.js or app.js was found. '
                              'Add a "start" script (for example "node server.js") or a Procfile with a web: line.')
        command = f'node {entry}'
        start = 'CMD ' + exec_form('node', entry)
        notes.append(f'package.json has no "start" script; starting the app with node {entry}.')

    lines = [f'# Generated by the platform: Node.js {version}, {manager}',
             f'FROM node:{version}-alpine',
             'RUN apk upgrade --no-cache' + (' && corepack enable' if manager != 'npm' else ''),
             'WORKDIR /app',
             'RUN chown node:node /app',
             'USER node',
             'COPY --chown=node:node . .',
             f'RUN {install}']
    if script('build'):
        lines.append(f'RUN {manager} run build')
    # Development dependencies (test runners, bundlers) are needed for the build only, like on most hosts.
    prune = {'npm': 'npm prune --omit=dev', 'pnpm': 'pnpm prune --prod',
             'yarn': None if 'immutable' in install else 'yarn install --production --frozen-lockfile'}[manager]
    if prune:
        lines.append(f'RUN {prune}')
        if isinstance(package.get('devDependencies'), dict) and package['devDependencies']:
            notes.append('Development dependencies were removed after the build. If the app needs one of them at run time, '
                         'move it to "dependencies" in package.json.')
    else:
        notes.append('Yarn 2+ projects keep their development dependencies in the image.')
    tool = NODE_TOOL_WORDS.search(command)
    if tool:
        notes.append(KEPT_TOOL_NOTE.format(tool=tool[1]))
    else:
        lines += ['USER root', 'RUN rm -rf ' + ' '.join(NODE_TOOLS), 'USER node']
    lines += [f'ENV NODE_ENV=production PORT={port} PATH=/app/node_modules/.bin:$PATH', f'EXPOSE {port}', 'STOPSIGNAL SIGTERM', start]
    return Plan('node', f'Node.js {version} ({manager})', '\n'.join(lines) + '\n', notes)


# ------------------------------------------------------------------ Python
def dependency_text(source):
    return '\n'.join(t for t in (read(source, 'requirements.txt'), read(source, 'pyproject.toml')) if t)


def depends_on(text, name):
    return re.search(rf'(?im)(^|["\'\s]){re.escape(name)}(\[[^\]]*\])?(?=[\s<>=~!;,"\'\[]|$)', text) is not None


def python_version(source, notes):
    text = read(source, '.python-version', 1024)
    if text is None:
        text = read(source, 'runtime.txt', 1024)
    match = re.search(r'(\d+\.\d+)', text or '')
    return pick_version(match[1] if match else None, PYTHON_VERSIONS, PYTHON_DEFAULT, 'Python', notes)


def python_start(source, deps, notes):
    has = lambda name: depends_on(deps, name)
    if (source / 'manage.py').is_file() and has('django'):
        wsgi = sorted(p.parent.name for p in source.glob('*/wsgi.py') if MODULE.fullmatch(p.parent.name))
        if not wsgi:
            raise Unsupported('This looks like a Django project, but no <project>/wsgi.py was found. Add a Procfile with a web: line.')
        if not has('gunicorn'):
            raise Unsupported('This looks like a Django project. Add gunicorn to requirements.txt (or add a Procfile with a web: line) '
                              'so it can be served in production.')
        return shell_cmd(f'gunicorn {wsgi[0]}.wsgi --bind 0.0.0.0:$PORT')
    # fastapi[standard] and fastapi[all] install uvicorn as well.
    has_uvicorn = has('uvicorn') or re.search(r'(?im)(^|["\'\s])fastapi\[[^\]]*\b(standard|all)\b[^\]]*\]', deps) is not None
    for module in ('main', 'app', 'server'):
        text = read(source, f'{module}.py')
        if text is None:
            continue
        exports_app = re.search(r'(?m)^app\s*(:[^=\n]+)?=', text) is not None
        asgi = has('fastapi') or has('starlette')
        if exports_app and asgi and has_uvicorn:
            return shell_cmd(f'uvicorn {module}:app --host 0.0.0.0 --port $PORT')
        if exports_app and asgi and not re.search(r'(?m)^\s*(uvicorn|hypercorn|granian)\.run\(', text):
            raise Unsupported(f'This looks like a FastAPI/Starlette app ({module}.py), but no server to run it was found. '
                              'Add uvicorn to requirements.txt (or use fastapi[standard]), or add a Procfile with a web: line.')
        if exports_app and has('flask') and has('gunicorn'):
            return shell_cmd(f'gunicorn {module}:app --bind 0.0.0.0:$PORT')
        if exports_app and has('flask'):
            notes.append('Flask apps are best served by gunicorn. Add gunicorn to requirements.txt to have it used automatically.')
        notes.append(f'Starting the app with python {module}.py. It must listen on 0.0.0.0 and the port in the PORT variable.')
        return 'CMD ' + exec_form('python', f'{module}.py')
    raise Unsupported('No start command was found for this Python project. Add a Procfile with a web: line '
                      '(for example "web: gunicorn app:app --bind 0.0.0.0:$PORT"), or a main.py or app.py.')


def python_plan(source, port, web):
    notes = []
    version = python_version(source, notes)
    deps = dependency_text(source)
    if (source / 'requirements.txt').is_file():
        install = 'RUN pip install --no-cache-dir -r requirements.txt'
    elif (source / 'pyproject.toml').is_file():
        install = 'RUN pip install --no-cache-dir .'
    else:
        install = None
        if (source / 'Pipfile').is_file():
            raise Unsupported('Pipfile projects are not built automatically. Export a requirements.txt '
                              '(pipenv requirements > requirements.txt) or add a Dockerfile.')
    start = shell_cmd(web) if web else python_start(source, deps, notes)
    lines = [f'# Generated by the platform: Python {version}',
             f'FROM python:{version}-alpine',
             'RUN apk upgrade --no-cache && adduser -D -u 10001 app',
             'ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore',
             'WORKDIR /app',
             # The app may write next to its code (SQLite, uploads, Flask's instance folder): the folder itself
             # must belong to the app user, not only the copied files.
             'RUN chown 10001:10001 /app',
             'COPY --chown=10001:10001 . .']
    if install:
        lines.append(install)
    if (source / 'manage.py').is_file() and depends_on(deps, 'django'):
        # Like other hosts, gather static files at build time: with ManifestStaticFilesStorage (WhiteNoise's default)
        # every page that references a static file fails with HTTP 500 until this has run. A project whose settings
        # need run-time values to load is not blocked; the warning stays in the build log.
        lines.append('RUN python manage.py collectstatic --noinput || echo "WARNING: manage.py collectstatic failed (see above); '
                     'static files were not collected. Set STATIC_ROOT, or add a Dockerfile to control this step." >&2')
        notes.append('Django project: static files are collected at build time (python manage.py collectstatic).')
    if web and PIP_WORDS.search(web):
        notes.append(KEPT_TOOL_NOTE.format(tool='pip'))
    else:
        # setuptools and wheel come with older base images; keep them only when the project asks for them.
        tools = ['pip'] + [name for name in ('setuptools', 'wheel') if not depends_on(deps, name)]
        lines.append('RUN python -m pip uninstall --yes --quiet ' + ' '.join(reversed(tools)) +
                     ' && rm -rf /usr/local/lib/python*/ensurepip /usr/local/bin/pip*')
    lines += ['USER 10001:10001', f'ENV PORT={port}', f'EXPOSE {port}', 'STOPSIGNAL SIGTERM', start]
    notes.append('Python images use Alpine Linux. If a dependency fails to install because it needs compiling, '
                 'add a Dockerfile based on python:<version>-slim instead.')
    return Plan('python', f'Python {version}', '\n'.join(lines) + '\n', notes)


# ------------------------------------------------------------------ static site
def static_plan(source, port, root):
    copy_from = '.' if root == '.' else root + '/'
    config = ['server {', f'    listen {port};', '    root /usr/share/nginx/html;', '    index index.html;',
              '    location ~ /\\. { return 404; }',
              '    location / { try_files $uri $uri/ /index.html; }', '}']
    lines = ['# syntax=docker/dockerfile:1',
             '# Generated by the platform: static site served by nginx',
             f'FROM {NGINX_IMAGE}',
             'USER root',
             'RUN apk upgrade --no-cache && rm -rf /usr/share/nginx/html/*',
             "COPY <<'EOF' /etc/nginx/conf.d/default.conf", *config, 'EOF',
             'USER 101',
             f'COPY --chown=101:101 {copy_from} /usr/share/nginx/html/',
             f'ENV PORT={port}', f'EXPOSE {port}']
    where = 'the app folder' if root == '.' else f'{root}/'
    notes = [f'Serving the files in {where} as a static site. Unknown paths return index.html, '
             'so the health and readiness checks succeed while the server is up.']
    return Plan('static', 'static site (nginx)', '\n'.join(lines) + '\n', notes)


# ------------------------------------------------------------------ entry points
def detect(source, port, start_command=None):
    """Choose a stack for a repository without a Dockerfile. Raises Unsupported with a reason.

    start_command is the project's Start command setting; it wins over a Procfile `web:` line."""
    source = Path(source)
    procfile = procfile_command(source)
    web = start_command or procfile
    plan = None
    if (source / 'package.json').is_file():
        plan = node_plan(source, port, web)
    elif any((source / name).is_file() for name in ('requirements.txt', 'pyproject.toml', 'Pipfile', 'app.py', 'main.py')):
        plan = python_plan(source, port, web)
    if plan:
        if start_command:
            plan.notes.insert(0, 'Using the start command from the project settings' +
                              (', instead of the Procfile web: line.' if procfile else '.'))
        return plan
    root = next((r for r in STATIC_ROOTS if (source / r / 'index.html').is_file()), None)
    if root and start_command:
        raise Unsupported('This looks like a static site, which is served by nginx and has no start command. '
                          'Clear the Start command setting, or add a Dockerfile.')
    if root and not web:
        return static_plan(source, port, root)
    raise Unsupported('No Dockerfile was found, and the project type could not be detected. ' + SUPPORTED)


def dockerignore(source):
    """Platform defaults followed by the repository's own .dockerignore."""
    own = (read(source, '.dockerignore', 64 * 1024) or '').strip()
    return '\n'.join(('# platform defaults', *DEFAULT_IGNORE, '# repository .dockerignore', own)) + '\n'
