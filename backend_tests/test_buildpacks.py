"""Stack detection and generated Dockerfiles for repositories without a Dockerfile."""
import json
import tempfile
import unittest
from pathlib import Path

from backend import buildpacks
from backend.buildpacks import Unsupported, detect, dockerignore


class StartCommandSettingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, files):
        for name, content in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(content)

    def test_setting_wins_over_procfile(self):
        self.write({'package.json': '{"scripts": {"start": "node index.js"}}', 'Procfile': 'web: node old.js\n'})
        plan = buildpacks.detect(self.root, 8080, 'node dist/server.js')
        self.assertIn('CMD ["sh", "-c", "exec node dist/server.js"]', plan.dockerfile)
        self.assertNotIn('old.js', plan.dockerfile)
        self.assertIn('instead of the Procfile', plan.notes[0])

    def test_python_uses_setting(self):
        self.write({'requirements.txt': 'flask\ngunicorn\n', 'app.py': ''})
        plan = buildpacks.detect(self.root, 8080, 'gunicorn wsgi:app --bind 0.0.0.0:$PORT')
        self.assertIn('exec gunicorn wsgi:app --bind 0.0.0.0:$PORT', plan.dockerfile)

    def test_python_app_folder_is_writable_by_the_app_user(self):
        self.write({'requirements.txt': 'flask', 'app.py': ''})
        lines = buildpacks.detect(self.root, 8080, 'flask run').dockerfile.splitlines()
        self.assertLess(lines.index('RUN chown 10001:10001 /app'), lines.index('USER 10001:10001'))

    def test_static_site_with_start_command_says_to_clear_it(self):
        self.write({'index.html': '<h1>hi</h1>'})
        with self.assertRaisesRegex(buildpacks.Unsupported, 'Clear the Start command'):
            buildpacks.detect(self.root, 8080, 'serve .')


class DetectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='buildpacks-test-')
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def files(self, files):
        for name, content in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(content if isinstance(content, str) else json.dumps(content))
        return self.root

    def lines(self, plan):
        return plan.dockerfile.splitlines()

    # ---------------------------------------------------------------- Node.js
    def test_node_with_lockfile_build_and_start_scripts(self):
        plan = detect(self.files({'package.json': {'scripts': {'build': 'vite build', 'start': 'node server.js'},
                                                   'engines': {'node': '>=20'}}, 'package-lock.json': '{}'}), 3000)
        lines = self.lines(plan)
        self.assertEqual((plan.kind, plan.label), ('node', 'Node.js 20 (npm)'))
        self.assertIn('FROM node:20-alpine', lines)
        self.assertIn('USER node', lines)
        self.assertLess(lines.index('RUN npm ci'), lines.index('RUN npm run build'))
        self.assertLess(lines.index('RUN npm run build'), lines.index('RUN npm prune --omit=dev'),
                        'dev dependencies stay available for the build step')
        self.assertEqual((lines[-1], plan.notes), ('CMD ["sh", "-c", "exec node server.js"]', []),
                         'the start script runs directly, as npm start would, without npm in the image')
        self.assertIn('ENV NODE_ENV=production PORT=3000 PATH=/app/node_modules/.bin:$PATH', lines)
        self.assertIn('EXPOSE 3000', lines)

    def test_node_image_drops_package_managers_and_dev_dependencies(self):
        plan = detect(self.files({'package.json': {'scripts': {'prestart': 'node migrate.js', 'start': 'node index.js'},
                                                   'devDependencies': {'jest': '^30'}}, 'package-lock.json': '{}'}), 8080)
        lines = self.lines(plan)
        removal = next(line for line in lines if line.startswith('RUN rm -rf'))
        for path in ('/usr/local/lib/node_modules/npm', '/usr/local/bin/npx', '/usr/local/lib/node_modules/corepack', '/opt/yarn-*'):
            self.assertIn(path, removal)
        self.assertEqual(lines[lines.index(removal) - 1:lines.index(removal) + 2], ['USER root', removal, 'USER node'],
                         'only the removal runs as root')
        self.assertLess(lines.index('RUN npm prune --omit=dev'), lines.index(removal))
        self.assertEqual(lines[-1], 'CMD ["sh", "-c", "node migrate.js && node index.js"]',
                         'prestart runs first; a compound command is not cut short by exec')
        self.assertTrue(any('Development dependencies were removed' in n for n in plan.notes))

    def test_start_command_that_calls_a_package_manager_keeps_it(self):
        plan = detect(self.files({'package.json': {'scripts': {'start': 'npm run serve'}}, 'package-lock.json': '{}'}), 8080)
        self.assertFalse(any(line.startswith('RUN rm -rf') for line in self.lines(plan)))
        self.assertTrue(any('calls npm, so it stays' in n for n in plan.notes))
        plan = detect(self.files({'Procfile': 'web: yarn start'}), 8080)
        self.assertFalse(any(line.startswith('RUN rm -rf') for line in self.lines(plan)))

    def test_yarn_and_pnpm_prune_their_own_way(self):
        plan = detect(self.files({'package.json': {'scripts': {'start': 'node a.js'}}, 'yarn.lock': ''}), 8080)
        self.assertIn('RUN yarn install --production --frozen-lockfile', self.lines(plan))
        (self.root / 'yarn.lock').unlink(); (self.root / 'pnpm-lock.yaml').write_text('')
        self.assertIn('RUN pnpm prune --prod', self.lines(detect(self.root, 8080)))

    def test_node_without_lockfile_warns_and_uses_default_version(self):
        plan = detect(self.files({'package.json': {'scripts': {'start': 'node index.js'}, 'engines': {'node': '16'}}}), 8080)
        self.assertIn('FROM node:22-alpine', self.lines(plan))
        self.assertIn('RUN npm install', self.lines(plan))
        self.assertTrue(any('Node.js 16 is not offered' in n for n in plan.notes))
        self.assertTrue(any('No lockfile' in n for n in plan.notes))

    def test_node_yarn_and_pnpm_use_corepack(self):
        plan = detect(self.files({'package.json': {'scripts': {'start': 'x'}}, 'yarn.lock': ''}), 8080)
        self.assertIn('RUN yarn install --frozen-lockfile', self.lines(plan))
        self.assertIn('corepack enable', plan.dockerfile)
        (self.root / 'yarn.lock').unlink()
        (self.root / 'pnpm-lock.yaml').write_text('')
        self.assertIn('RUN pnpm install --frozen-lockfile', self.lines(detect(self.root, 8080)))

    def test_yarn_berry_uses_immutable_install(self):
        plan = detect(self.files({'package.json': {'scripts': {'start': 'x'}, 'packageManager': 'yarn@4.5.0'}, 'yarn.lock': ''}), 8080)
        self.assertIn('RUN yarn install --immutable', self.lines(plan))

    def test_node_without_start_script_falls_back_to_entry_file(self):
        plan = detect(self.files({'package.json': {'name': 'x'}, 'package-lock.json': '{}', 'server.js': ''}), 8080)
        self.assertEqual(self.lines(plan)[-1], 'CMD ["node", "server.js"]')
        with self.assertRaisesRegex(Unsupported, 'no "start" script'):
            (self.root / 'server.js').unlink(); detect(self.root, 8080)

    def test_node_main_cannot_escape_the_project(self):
        self.files({'package.json': {'main': '../../etc/passwd'}})
        with self.assertRaises(Unsupported):
            detect(self.root, 8080)

    def test_invalid_package_json_is_reported(self):
        with self.assertRaisesRegex(Unsupported, 'not valid JSON'):
            detect(self.files({'package.json': '{oops'}), 8080)

    def test_procfile_overrides_start_and_expands_port(self):
        plan = detect(self.files({'package.json': {'scripts': {'start': 'x'}}, 'Procfile': 'worker: x\nweb: node dist/main.js --port $PORT\n'}), 8080)
        self.assertEqual(self.lines(plan)[-1], 'CMD ["sh", "-c", "exec node dist/main.js --port $PORT"]')

    # ---------------------------------------------------------------- Python
    def test_fastapi_with_uvicorn(self):
        plan = detect(self.files({'requirements.txt': 'fastapi==0.115.0\nuvicorn[standard]>=0.30\n',
                                  'main.py': 'from fastapi import FastAPI\napp = FastAPI()\n', '.python-version': '3.12.4\n'}), 8000)
        lines = self.lines(plan)
        self.assertEqual((plan.kind, plan.label), ('python', 'Python 3.12'))
        self.assertIn('FROM python:3.12-alpine', lines)
        self.assertIn('RUN pip install --no-cache-dir -r requirements.txt', lines)
        self.assertLess(lines.index('RUN pip install --no-cache-dir -r requirements.txt'), lines.index('USER 10001:10001'))
        self.assertEqual(lines[-1], 'CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port $PORT"]')

    def test_fastapi_extras_bring_uvicorn(self):
        for extra in ('fastapi[all]', 'fastapi[standard]>=0.115', 'FastAPI[standard,sqlmodel]'):
            plan = detect(self.files({'requirements.txt': extra + '\n', 'main.py': 'app = FastAPI()\n'}), 8080)
            self.assertEqual(self.lines(plan)[-1], 'CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port $PORT"]', extra)

    def test_asgi_app_without_a_server_is_refused_at_build_time(self):
        self.files({'requirements.txt': 'fastapi\n', 'main.py': 'app = FastAPI()\n'})
        with self.assertRaisesRegex(Unsupported, 'no server to run it'):
            detect(self.root, 8080)
        (self.root / 'main.py').write_text('app = FastAPI()\nif __name__ == "__main__":\n    uvicorn.run(app)\n')
        self.assertEqual(self.lines(detect(self.root, 8080))[-1], 'CMD ["python", "main.py"]', 'the file starts its own server')

    def test_flask_uses_gunicorn_when_listed(self):
        plan = detect(self.files({'requirements.txt': 'Flask\ngunicorn\n', 'app.py': 'app = Flask(__name__)\n'}), 8080)
        self.assertEqual(self.lines(plan)[-1], 'CMD ["sh", "-c", "exec gunicorn app:app --bind 0.0.0.0:$PORT"]')

    def test_flask_without_gunicorn_runs_the_file_with_advice(self):
        plan = detect(self.files({'requirements.txt': 'flask-cors\nflask>=3\n', 'app.py': 'app = Flask(__name__)\n'}), 8080)
        self.assertEqual(self.lines(plan)[-1], 'CMD ["python", "app.py"]')
        self.assertTrue(any('gunicorn' in n for n in plan.notes))

    def test_dependency_names_match_exactly(self):
        plan = detect(self.files({'requirements.txt': 'flask-cors\ngunicorn-extras\n', 'app.py': 'app = Flask(__name__)\n'}), 8080)
        self.assertEqual(self.lines(plan)[-1], 'CMD ["python", "app.py"]')

    def test_django_needs_gunicorn(self):
        self.files({'requirements.txt': 'Django==5.1\n', 'manage.py': '', 'shop/wsgi.py': ''})
        with self.assertRaisesRegex(Unsupported, 'gunicorn'):
            detect(self.root, 8080)
        (self.root / 'requirements.txt').write_text('Django==5.1\ngunicorn==23.0\n')
        plan = detect(self.root, 8080)
        lines = self.lines(plan)
        self.assertEqual(lines[-1], 'CMD ["sh", "-c", "exec gunicorn shop.wsgi --bind 0.0.0.0:$PORT"]')
        collect = next(l for l in lines if 'collectstatic' in l)
        self.assertTrue(collect.startswith('RUN python manage.py collectstatic --noinput || echo "WARNING'),
                        'collected at build time; a failure warns instead of blocking the build')
        self.assertLess(lines.index('RUN pip install --no-cache-dir -r requirements.txt'), lines.index(collect))
        self.assertLess(lines.index(collect), next(i for i, l in enumerate(lines) if 'pip uninstall' in l))

    def test_pyproject_is_installed_as_a_package(self):
        plan = detect(self.files({'pyproject.toml': '[project]\ndependencies = ["fastapi", "uvicorn"]\n',
                                  'app.py': 'app = FastAPI()\n', 'runtime.txt': 'python-3.9.1'}), 8080)
        self.assertIn('RUN pip install --no-cache-dir .', self.lines(plan))
        self.assertIn('FROM python:3.13-alpine', self.lines(plan))
        self.assertTrue(any('Python 3.9 is not offered' in n for n in plan.notes))

    def test_python_image_drops_pip_after_installing(self):
        plan = detect(self.files({'requirements.txt': 'Flask\ngunicorn\n', 'app.py': 'app = Flask(__name__)\n'}), 8080)
        lines = self.lines(plan)
        removal = 'RUN python -m pip uninstall --yes --quiet wheel setuptools pip && rm -rf /usr/local/lib/python*/ensurepip /usr/local/bin/pip*'
        self.assertIn(removal, lines)
        self.assertLess(lines.index('RUN pip install --no-cache-dir -r requirements.txt'), lines.index(removal))
        self.assertLess(lines.index(removal), lines.index('USER 10001:10001'), 'removed as root, before switching user')

    def test_declared_setuptools_and_pip_in_start_command_are_kept(self):
        plan = detect(self.files({'requirements.txt': 'setuptools>=70\nflask\ngunicorn\n', 'app.py': 'app = Flask(__name__)\n'}), 8080)
        removal = next(l for l in self.lines(plan) if 'pip uninstall' in l)
        self.assertIn('uninstall --yes --quiet wheel pip &&', removal, 'a declared dependency is not removed')
        plan = detect(self.files({'Procfile': 'web: pip install -e . && python app.py'}), 8080)
        self.assertFalse(any('pip uninstall' in l for l in self.lines(plan)))
        self.assertTrue(any('calls pip, so it stays' in n for n in plan.notes))

    def test_standard_library_app_needs_no_install(self):
        plan = detect(self.files({'app.py': 'import http.server\n'}), 8080)
        self.assertFalse(any(l.startswith('RUN pip') for l in self.lines(plan)))
        self.assertEqual(self.lines(plan)[-1], 'CMD ["python", "app.py"]')

    def test_python_without_entry_point_or_pipfile_is_unsupported(self):
        with self.assertRaisesRegex(Unsupported, 'Procfile'):
            detect(self.files({'requirements.txt': 'requests\n'}), 8080)
        (self.root / 'requirements.txt').unlink()
        with self.assertRaisesRegex(Unsupported, 'Pipfile'):
            detect(self.files({'Pipfile': '', 'app.py': ''}), 8080)

    # ---------------------------------------------------------------- static
    def test_static_site_from_public_folder(self):
        plan = detect(self.files({'public/index.html': '<h1>hi</h1>', 'README.md': ''}), 8080)
        lines = self.lines(plan)
        self.assertEqual(plan.kind, 'static')
        self.assertEqual(lines[0], '# syntax=docker/dockerfile:1')
        self.assertIn('    listen 8080;', lines)
        self.assertIn("COPY <<'EOF' /etc/nginx/conf.d/default.conf", lines, 'quoted: Docker must not expand $uri')
        self.assertIn('    location / { try_files $uri $uri/ /index.html; }', lines)
        self.assertIn('COPY --chown=101:101 public/ /usr/share/nginx/html/', lines)
        self.assertEqual(lines.count('USER 101'), 1)
        self.assertGreater(lines.index('USER 101'), lines.index('USER root'))

    def test_nothing_recognisable_is_unsupported(self):
        with self.assertRaisesRegex(Unsupported, 'No Dockerfile was found'):
            detect(self.files({'README.md': 'hello', 'main.go': 'package main'}), 8080)

    def test_oversized_marker_file_is_refused(self):
        with self.assertRaisesRegex(Unsupported, 'larger than'):
            detect(self.files({'package.json': ' ' * (300 * 1024)}), 8080)

    def test_dockerignore_keeps_secrets_out_and_repository_rules_last(self):
        text = dockerignore(self.files({'.dockerignore': '!node_modules/keep\n'}))
        lines = text.splitlines()
        for rule in ('.env', '.env.*', '.git', 'node_modules'):
            self.assertIn(rule, lines)
        self.assertEqual(lines[-1], '!node_modules/keep')


if __name__ == '__main__':
    unittest.main()
