"""Session model edits commit as one validated batch."""
from pathlib import Path
import unittest

import _support
from codex_flow.backend import FlowBackend


class ModelSettingsBackendTest(unittest.IsolatedAsyncioTestCase):
    async def test_batch_updates_chat_and_both_tiers_and_preserves_other_overrides(self):
        backend = FlowBackend(Path.cwd())
        repo = backend.repo
        old_review = {'normal': [{'model': 'review-model', 'effort': 'medium'}]}
        backend._model_overrides[repo] = {'review': old_review}
        changes = [
            dict(role='conversation', tier='normal', model='chat-model', effort='medium'),
            dict(role='planning', tier='normal', model='plan-model', effort='medium'),
            dict(role='planning', tier='strong', model='strong-model', effort='high'),
        ]
        await backend.handle_action('model', repo=repo, changes=changes)
        self.assertEqual(backend._chat_models[repo], ('chat-model', 'medium'))
        self.assertEqual(backend._model_overrides[repo]['planning'], {
            'normal': [{'model': 'plan-model', 'effort': 'medium'}],
            'strong': [{'model': 'strong-model', 'effort': 'high'}],
        })
        self.assertEqual(backend._model_overrides[repo]['review'], old_review)

    async def test_invalid_later_entry_does_not_commit_earlier_entries(self):
        for invalid in (
            dict(role='planning', tier='normal', model='bad model', effort='medium'),
            dict(role='unknown', tier='normal', model='valid', effort='medium'),
            dict(role='planning', tier='wrong', model='valid', effort='medium'),
        ):
            with self.subTest(invalid=invalid):
                backend = FlowBackend(Path.cwd())
                backend._chat_models[backend.repo] = ('original', 'medium')
                with self.assertRaises(ValueError):
                    await backend.handle_action('model', repo=backend.repo, changes=[
                        dict(role='conversation', tier='normal', model='new', effort='high'),
                        invalid,
                    ])
                self.assertEqual(backend._chat_models[backend.repo], ('original', 'medium'))
                self.assertEqual(backend._model_overrides, {})
                self.assertEqual(backend.drain(), [])

    async def test_batch_rejects_changed_project(self):
        backend = FlowBackend(Path.cwd())
        with self.assertRaisesRegex(ValueError, 'Project changed'):
            await backend.handle_action('model', repo=backend.repo / 'other', changes=[
                dict(role='planning', tier='normal', model='new', effort='medium'),
            ])
        self.assertEqual(backend._model_overrides, {})

    async def test_existing_single_entry_requests_still_work(self):
        backend = FlowBackend(Path.cwd())
        await backend.handle_action('model', repo=backend.repo, role='planning',
                                    tier='normal', model='plan-model', effort='medium')
        self.assertEqual(backend._model_overrides[backend.repo]['planning']['normal'],
                         [{'model': 'plan-model', 'effort': 'medium'}])
