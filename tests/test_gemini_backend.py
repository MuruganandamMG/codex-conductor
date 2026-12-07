import unittest
from dataclasses import replace
from unittest.mock import patch
import _support
import test_live_backend as fixture

class GeminiModelBackendTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f=fixture.BackendTest();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.backend=self.f.backend()

    async def test_save_reopen_and_load_for_next_run(self):
        from codex_flow.config import load_config
        choice={'gemini_assistance':True,'gemini_model':'gemini-4-hydrogen-low'}
        await self.backend.handle_action('model',repo=self.backend.repo,changes=[],hybrid=choice)
        self.assertEqual(self.backend.hybrid_settings(),choice)
        policy=load_config(self.backend.repo,{'policy':self.backend._hybrid_overrides[self.backend.repo]}).policy
        self.assertEqual(policy.gemini_model,choice['gemini_model'])
        self.assertTrue(policy.gemini_assistance)

    async def test_invalid_codex_edit_does_not_apply_gemini_edit(self):
        with self.assertRaises(ValueError):
            await self.backend.handle_action('model',repo=self.backend.repo,
                changes=[{'role':'invalid','tier':'normal','model':'example','effort':'medium'}],
                hybrid={'gemini_assistance':True,'gemini_model':'gemini-4-hydrogen-low'})
        self.assertNotIn(self.backend.repo,self.backend._hybrid_overrides)

    async def test_invalid_gemini_model_is_rejected(self):
        with self.assertRaises(ValueError):
            await self.backend.handle_action('model',repo=self.backend.repo,changes=[],
                hybrid={'gemini_assistance':True,'gemini_model':'gpt-example'})
        self.assertNotIn(self.backend.repo,self.backend._hybrid_overrides)
