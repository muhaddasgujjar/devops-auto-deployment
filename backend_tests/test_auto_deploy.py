"""Auto-deploy by polling, on PostgreSQL: claims, build triggers, deploy on success, and the no-retry rules."""
import unittest

from sqlalchemy import text

import test_state
import test_project_deployments
from test_project_deployments import MANIFEST, image


C1, C2, C3 = 'a' * 40, 'b' * 40, 'c' * 40


class AutoDeployTests(unittest.TestCase):
    setUpClass = classmethod(test_project_deployments.ProjectDeploymentTests.setUpClass.__func__)
    tearDownClass = classmethod(test_state.PostgreSQLStateTests.tearDownClass.__func__)
    setUp = test_state.PostgreSQLStateTests.setUp
    tearDown = test_state.PostgreSQLStateTests.tearDown
    role, project, deploy, claim, event = (test_project_deployments.ProjectDeploymentTests.role, test_project_deployments.ProjectDeploymentTests.project, test_project_deployments.ProjectDeploymentTests.deploy,
                                           test_project_deployments.ProjectDeploymentTests.claim, test_project_deployments.ProjectDeploymentTests.event)

    def enable(self, on=True):
        version = self.client.get('/projects/shop-api').json()['version']
        response = self.client.patch('/projects/shop-api', json={'expected_version': version, 'auto_deploy': on}, headers=self.role('developer'))
        self.assertEqual(response.status_code, 200, response.text)

    def due(self, interval=60):
        response = self.client.post('/builder/watch/claim', json={'interval_seconds': interval}, headers=self.role('builder'))
        self.assertEqual(response.status_code, 200, response.text)
        return [x['project'] for x in response.json()]

    def report(self, **body):
        response = self.client.post('/builder/watch/shop-api', json=body, headers=self.role('builder'))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def run_build(self, commit, n, succeed=True):
        job = self.client.post('/builder/claim', headers=self.role('builder')).json()
        post = lambda **b: self.client.post(f"/builder/builds/{job['id']}/events", json={'lease_id': job['lease_id'], **b}, headers=self.role('builder'))
        post(state='building', source_commit=commit)
        if succeed:
            self.assertEqual(post(state='succeeded', image=image(n), image_digest='sha256:' + str(n) * 64).status_code, 200)
        else:
            post(state='failed', failure_stage='building', failure_reason='broken')
        return job

    def deployments(self):
        return [(d['build_number'], d['requested_by']) for d in self.client.get('/projects/shop-api/deployments').json()]

    def test_off_by_default_and_only_opted_in_projects_are_polled(self):
        self.project()
        self.assertFalse(self.client.get('/projects/shop-api').json()['auto_deploy'])
        self.assertEqual(self.due(), [])
        self.enable()
        self.assertEqual(self.due(), ['shop-api'])
        self.assertEqual(self.due(), [], 'claimed: not due again within the interval')
        with self.clean_engine.begin() as conn:
            conn.execute(text("UPDATE project_watch SET checked_at = now() - interval '2 minutes'"))
        self.assertEqual(self.due(), ['shop-api'])
        status = self.client.get('/projects/shop-api/auto-deploy', headers=self.role('read')).json()
        self.assertTrue(status['enabled'])
        audit = [a['action'] for a in self.client.get('/projects/shop-api/audit').json()]
        self.assertEqual(audit.count('project_updated'), 1, 'polling never changes settings history')

    def test_new_commit_builds_and_a_successful_auto_build_deploys(self):
        self.project(); self.enable()
        self.assertEqual(self.report(commit=C1), {'action': 'build_requested', 'build': 1})
        build = self.client.get('/projects/shop-api/builds/1').json()
        self.assertEqual((build['trigger'], build['requested_by']), ('auto', 'auto-deploy'))
        self.assertEqual(self.report(commit=C1)['action'], 'none', 'a build is already running')
        self.run_build(C1, 1)
        self.assertEqual(self.deployments(), [(1, 'auto-deploy')])
        self.assertEqual(self.report(commit=C1)['action'], 'none', 'already built')
        self.assertEqual(self.deployments(), [(1, 'auto-deploy')], 'never deployed twice')

    def test_failed_commit_is_not_retried_until_the_branch_moves(self):
        self.project(); self.enable()
        self.report(commit=C1); self.run_build(C1, 1, succeed=False)
        self.assertEqual(self.report(commit=C1)['action'], 'none')
        self.assertEqual(self.report(commit=C2), {'action': 'build_requested', 'build': 2})

    def test_deploy_waits_while_another_deployment_runs_then_the_next_poll_deploys(self):
        self.project(); self.enable()
        self.report(commit=C1); self.run_build(C1, 1)
        busy = self.claim()                     # deployment #1 is in progress
        self.report(commit=C2); self.run_build(C2, 2)
        self.assertEqual(self.deployments(), [(1, 'auto-deploy')])
        self.assertIn('deploying it when possible', self.client.get('/projects/shop-api/auto-deploy').json()['error'])
        self.event(busy, state='verifying', manifest_sha256=MANIFEST); self.event(busy, state='live')
        self.report(commit=C2)
        self.assertEqual(self.deployments(), [(2, 'auto-deploy'), (1, 'auto-deploy')])
        self.assertIsNone(self.client.get('/projects/shop-api/auto-deploy').json()['error'])

    def test_manual_builds_and_turning_it_off_stop_automatic_deploys(self):
        self.project(); self.enable()
        self.report(commit=C1)
        self.enable(False)
        self.run_build(C1, 1)
        self.assertEqual(self.deployments(), [], 'switched off before the build finished')
        self.enable(True)
        self.assertEqual(self.client.post('/projects/shop-api/builds', headers=self.role('developer')).status_code, 201)
        self.run_build(C3, 2)
        self.report(commit=C3)
        self.assertEqual(self.deployments(), [], 'a manual build is deployed by people, not by auto-deploy')

    def test_errors_are_recorded_and_only_the_builder_reports(self):
        self.project(); self.enable()
        self.assertEqual(self.report(error='The repository could not be read.')['action'], 'none')
        self.assertEqual(self.client.get('/projects/shop-api/auto-deploy').json()['error'], 'The repository could not be read.')
        for role in ('developer', 'admin'):
            self.assertEqual(self.client.post('/builder/watch/claim', json={'interval_seconds': 60}, headers=self.role(role)).status_code, 403)
        self.assertEqual(self.client.post('/builder/watch/shop-api', json={'commit': C1, 'error': 'x'}, headers=self.role('builder')).status_code, 422)
        self.assertEqual(self.client.post('/builder/watch/shop-api', json={'commit': 'nothex'}, headers=self.role('builder')).status_code, 422)


if __name__ == '__main__':
    unittest.main()
