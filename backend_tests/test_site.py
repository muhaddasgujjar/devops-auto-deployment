"""The marketing site the lab serves at /site/: it must work under the portal's strict content policy and link to the lab."""
import unittest
from html.parser import HTMLParser
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.browser import mount_browser

SITE = Path(__file__).resolve().parents[1] / 'marketing/site'


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class SiteFilesTests(unittest.TestCase):
    def setUp(self):
        self.html = (SITE / 'index.html').read_text(encoding='utf-8')
        parser = Tags()
        parser.feed(self.html)
        self.tags = parser.tags

    def test_nothing_inline_that_the_content_policy_would_block(self):
        # script-src 'self' and style-src 'self': no inline scripts, styles, style attributes or event handlers.
        for tag, attrs in self.tags:
            self.assertFalse(tag == 'script' and 'src' not in attrs, 'inline <script>')
            self.assertNotEqual(tag, 'style', 'inline <style>')
            self.assertNotIn('style', attrs, f'style attribute on <{tag}>')
            self.assertFalse([a for a in attrs if a.startswith('on')], f'event handler on <{tag}>')
        self.assertNotRegex((SITE / 'site.js').read_text(encoding='utf-8'), r'style="', 'markup built in JS is also checked')

    def test_every_local_file_it_loads_exists_and_nothing_is_loaded_from_elsewhere(self):
        loaded = [attrs.get('src') or attrs.get('href') for tag, attrs in self.tags
                  if tag == 'script' or (tag == 'link' and attrs.get('rel') == 'stylesheet')]
        self.assertEqual(sorted(loaded), ['site.css', 'site.js'])
        for name in loaded:
            self.assertTrue((SITE / name).is_file(), name)
        everything = self.html + (SITE / 'site.css').read_text(encoding='utf-8') + (SITE / 'site.js').read_text(encoding='utf-8')
        self.assertNotRegex(everything, r'(src|href)="https?://|url\(\s*["\']?https?://|@import', 'connect-src/img-src are self only')

    def test_calls_to_action_open_the_console(self):
        console = [a for tag, a in self.tags if tag == 'a' and a.get('data-lab') == 'console']
        self.assertGreaterEqual(len(console), 3)
        self.assertTrue(all(a['href'] == '/#/projects' for a in console))
        self.assertIn(('meta', {'name': 'lab-portal', 'content': '/'}), self.tags)

    def test_no_promises_that_belong_to_the_demo_app_only(self):
        # Projects get a rolling update, a 40-request release check and a rollback that re-applies the previous
        # version. Canary analysis and rollback through Git exist only for the Phase 1 demo app.
        text = (self.html + (SITE / 'site.js').read_text(encoding='utf-8')).lower()
        for claim in ('canary', 'through git', 'back to git', 'sbom', 'argo'):
            self.assertNotIn(claim, text)

    def test_unknown_routes_show_a_not_found_page_and_the_tab_has_an_icon(self):
        self.assertIn('data-page="notfound"', self.html)
        self.assertIn("?r:'notfound'", (SITE / 'site.js').read_text(encoding='utf-8'))
        icon = [a['href'] for tag, a in self.tags if tag == 'link' and a.get('rel') == 'icon']
        self.assertEqual(icon, ['favicon.svg'])
        self.assertTrue((SITE / 'favicon.svg').is_file())

    def test_claims_only_the_stacks_the_lab_builds(self):
        script = (SITE / 'site.js').read_text(encoding='utf-8')
        for unsupported in ('"Go"', '"Java"', '"Ruby"', '"PHP"'):
            self.assertNotIn(unsupported, script)


class SiteServingTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        mount_browser(app, settings={})
        self.client = TestClient(app)

    def test_site_is_served_with_the_portal_headers(self):
        response = self.client.get('/site/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Release Lab', response.text)
        policy = response.headers['content-security-policy']
        self.assertIn("script-src 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertEqual(self.client.get('/site/site.js').status_code, 200)
        self.assertEqual(self.client.get('/site/favicon.svg').headers['content-type'], 'image/svg+xml')
        self.assertEqual(self.client.get('/site/site.css').headers['content-type'].split(';')[0], 'text/css')

    def test_bare_path_redirects_and_no_escape_from_the_folder(self):
        response = self.client.get('/site', follow_redirects=False)
        self.assertEqual((response.status_code, response.headers['location']), (308, '/site/'))
        self.assertEqual(self.client.get('/site/../backend/config.py').status_code, 404)
        self.assertEqual(self.client.get('/site/%2e%2e/backend/config.py').status_code, 404)


if __name__ == '__main__':
    unittest.main()
