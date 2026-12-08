"""Session model edits commit as one validated batch."""
from pathlib import Path
import unittest
from unittest.mock import patch
from dataclasses import replace

import _support
from codex_flow.backend import FlowBackend


class ModelSettingsBackendTest(unittest.IsolatedAsyncioTestCase):
    async def test_default_save_happens_before_session_commit_and_failure_leaves_session_untouched(self):
        backend = FlowBackend(Path.cwd())
        changes = [dict(role='conversation', tier='normal', model='saved-chat', effort='medium')]
        with patch('codex_flow.config.save_model_defaults', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                await backend.handle_action('model', repo=backend.repo, changes=changes, save_default=True)
        self.assertEqual(backend._chat_models, {})
        self.assertEqual(backend._model_overrides, {})
        with patch('codex_flow.config.save_model_defaults', return_value=Path('saved.toml')) as save:
            await backend.handle_action('model', repo=backend.repo, changes=changes, save_default=True)
        save.assert_called_once_with(changes, None)
        self.assertEqual(backend._chat_models[backend.repo], ('saved-chat', 'medium'))
        self.assertIn('Saved model defaults', backend.drain()[0]['message'])

    async def test_session_apply_never_writes_defaults(self):
        backend = FlowBackend(Path.cwd())
        with patch('codex_flow.config.save_model_defaults') as save:
            await backend.handle_action('model', repo=backend.repo, changes=[
                dict(role='planning', tier='normal', model='temporary', effort='medium')])
        save.assert_not_called()

    async def test_saved_conversation_default_and_session_override(self):
        from codex_flow.config import load_config
        from codex_flow.contracts import ModelCandidate
        backend = FlowBackend(Path.cwd())
        config = replace(load_config(backend.repo, {}), conversation=ModelCandidate('gpt-6-sol', 'medium'))
        with patch('codex_flow.config.load_config', return_value=config):
            self.assertEqual(backend.model_settings()[2], ('gpt-6-sol', 'medium'))
            backend._chat_models[backend.repo] = ('session-model', 'high')
            self.assertEqual(backend.model_settings()[2], ('session-model', 'high'))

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
