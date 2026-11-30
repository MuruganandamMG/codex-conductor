import unittest
import asyncio
from pathlib import Path
from dataclasses import asdict, replace
import os
import tempfile
from unittest.mock import patch, AsyncMock
from uuid import uuid4

import _support
from codex_flow.review import parse_review, acceptable_review


def payload(severity='medium', *, outcome='accepted', candidate='tree-a'):
    return {'version': 1, 'candidate_fingerprint': candidate, 'outcome': outcome,
            'findings': [{'severity': severity, 'location': 'app.py:1', 'reason': 'incorrect result',
                          'criterion': 'works', 'disposition': 'open'}]}


class ReviewTests(unittest.TestCase):
    def test_blocking_findings_cannot_be_accepted_by_model_claim(self):
        for severity in ('critical', 'high', 'medium'):
            review = parse_review(payload(severity), 'tree-a', ('works',))
            self.assertFalse(acceptable_review(review))
        self.assertTrue(acceptable_review(parse_review(payload('low'), 'tree-a', ('works',))))

    def test_invalid_missing_stale_and_unknown_criteria_are_rejected(self):
        for data in (None, {}, payload(candidate='tree-b'),
                     {**payload(), 'version': True}, {**payload(), 'findings': 'missing'}):
            with self.assertRaises(ValueError):
                parse_review(data, 'tree-a', ('works',))
        with self.assertRaises(ValueError):
            parse_review(payload(), 'tree-a', ('other',))

    def test_waiver_identifies_exact_finding_and_candidate(self):
        a = parse_review(payload(), 'tree-a', ('works',))
        b = parse_review(payload(candidate='tree-b'), 'tree-b', ('works',))
        self.assertNotEqual(a.findings[0].id, b.findings[0].id)
        self.assertTrue(acceptable_review(a, frozenset({a.findings[0].id})))
        self.assertFalse(acceptable_review(b, frozenset({a.findings[0].id})))

    def test_worker_disposition_is_not_a_human_waiver(self):
        data = payload()
        data['findings'][0]['disposition'] = 'waived'
        self.assertFalse(acceptable_review(parse_review(data, 'tree-a', ('works',))))

    def test_changes_required_without_explanation_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_review({**payload(outcome='changes-required'), 'findings': []}, 'tree-a', ('works',))


class WaiverTests(_support.IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        from codex_flow.config import load_config
        from codex_flow.store import Store
        self.store = Store(self.home / 'private' / 'state.db')
        self.run = self.store.create_run(load_config(self.repo, {}), 'request')
        self.review = parse_review(payload(), 'tree-a', ('works',))
        self.store.transition(self.run.run_id, self.run.version,
            {'type': 'review_recorded', 'candidate_fingerprint': 'tree-a',
             'findings': [asdict(f) for f in self.review.findings]})

    def test_only_recorded_current_finding_with_reason_can_be_waived(self):
        from codex_flow.review import waive_finding
        for finding, candidate, reason in [('unknown', 'tree-a', 'reason'),
                                           (self.review.findings[0].id, 'tree-b', 'reason'),
                                           (self.review.findings[0].id, 'tree-a', '')]:
            with self.assertRaises(ValueError):
                waive_finding(self.run.run_id, finding, candidate, reason, store=self.store,
                              current_fingerprint='tree-a')
        waive_finding(self.run.run_id, self.review.findings[0].id, 'tree-a', 'human inspection',
                      store=self.store, current_fingerprint='tree-a')
        decision = self.store.read_run(self.run.run_id).events[-1]
        self.assertEqual(decision['type'], 'finding_waived')
        self.assertEqual(decision['actor'], 'human')
        self.assertEqual(decision['reason'], 'human inspection')

    def test_worker_cannot_write_a_human_waiver(self):
        from codex_flow.review import waive_finding
        with patch.dict(os.environ, {'CODEX_FLOW_WORKER': 'yes'}):
            with self.assertRaises(PermissionError):
                waive_finding(self.run.run_id, self.review.findings[0].id, 'tree-a', 'reason',
                              store=self.store, current_fingerprint='tree-a')
        self.assertEqual(len(self.store.read_run(self.run.run_id).events), 1)


class IndependentReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from support.repos import repository
        from codex_flow.workspace import WorkspaceManager
        from codex_flow.config import load_config
        from codex_flow.contracts import AttemptSpec, ContextBundle, Launcher, ModelCandidate, ModelSelection
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.root / 'source')
        self.manager = WorkspaceManager(self.root / 'runtime')
        self.workspace = self.manager.capture_baseline(self.repo, str(uuid4()))
        config = load_config(self.repo, {})
        selection = ModelSelection('review', 'normal', ModelCandidate('fixture', 'medium'),
                                   'fixture', '0.172.0', 'openai', 'chatgpt', config.revision_hash)
        self.attempt = AttemptSpec(str(uuid4()), selection, Launcher(self.root / 'fixture.exe', 'hash',
                                  '0.172.0'), self.workspace.root, self.root / 'logs', 5)
        self.context = ContextBundle('Independent review request and evidence', config, {})

    async def test_fresh_success_missing_review_and_source_mutation(self):
        from codex_flow.contracts import AttemptResult
        from codex_flow.review import review_candidate
        fingerprint = await asyncio.to_thread(self.manager.fingerprint, self.workspace)
        result = AttemptResult(self.attempt.attempt_id, 0, 'completed', output={
            'version': 1, 'candidate_fingerprint': fingerprint, 'outcome': 'accepted', 'findings': []})
        kwargs = {'attempt': self.attempt, 'criteria_ids': ('works',),
                  'fingerprint_fn': self.manager.fingerprint}
        with patch('codex_flow.codex.run_stage', AsyncMock(return_value=result)):
            reviewed = await review_candidate(self.workspace, self.context, **kwargs)
        self.assertTrue(reviewed.accepted)
        with patch('codex_flow.codex.run_stage', AsyncMock(return_value=replace(result, output=None))):
            self.assertFalse((await review_candidate(self.workspace, self.context, **kwargs)).accepted)
        async def mutate(*args):
            (self.workspace.root / 'file.txt').write_text('unexpected review edit')
            return result
        with patch('codex_flow.codex.run_stage', mutate):
            reviewed = await review_candidate(self.workspace, self.context, **kwargs)
        self.assertFalse(reviewed.accepted)
        self.assertEqual(reviewed.error, 'review-mutated-candidate')

    async def test_review_cannot_resume_author_or_other_session(self):
        from codex_flow.review import review_candidate
        with self.assertRaises(ValueError):
            await review_candidate(self.workspace, self.context,
                attempt=replace(self.attempt, expected_session_id=str(uuid4())), criteria_ids=('works',),
                fingerprint_fn=self.manager.fingerprint)
