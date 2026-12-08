from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import _support  # noqa: F401
from codex_flow.live import Card, LiveState, TITLES


class ActivityPresentationTest(unittest.TestCase):
    def test_unified_stage_titles(self):
        expected = {
            'planning': 'Planning',
            'implementation': 'Make changes',
            'checks': 'Check work',
            'repair': 'Fix issues',
            'review': 'Review changes',
            'integration': 'Prepare changes',
            'conversation': 'Conversation',
            'deployment': 'Deployment',
            'deploy': 'Deployment',
        }
        for stage, title in expected.items():
            self.assertEqual(TITLES[stage], title)

    def test_summary_lines_meaningful_vs_empty_and_no_placeholders(self):
        empty_card = Card('implementation:t1', 'implementation', 't1', state='running', message='', file='')
        self.assertEqual(empty_card.summary_lines(), ['In progress'])

        placeholder_file_card = Card('implementation:t2', 'implementation', 't2', state='queued', message='', file='—')
        self.assertEqual(placeholder_file_card.summary_lines(), ['Not started'])

        duplicate_msg_card = Card('planning:t3', 'planning', 't3', state='completed', message='Completed')
        self.assertEqual(duplicate_msg_card.summary_lines(), ['Completed'])

        real_card = Card(
            'implementation:t4',
            'implementation',
            't4',
            state='running',
            message='Updating validator',
            file='src/auth.py',
            command='pytest -q',
            cwd='/tmp/wt-1',
            attempt_id='att-1',
            agent_id='worker-1',
            parent_agent_id='controller',
        )
        summary = '\n'.join(real_card.summary_lines())
        self.assertIn('In progress: Updating validator', summary)
        self.assertIn('File: src/auth.py', summary)
        for hidden in ('Command:', 'Worktree:', 'Attempt:', 'Agent:', 'Parent:', 'Checks:', 'not reported', '—'):
            self.assertNotIn(hidden, summary)

        checks_not_started = Card('checks:overview', 'checks', 'overview', state='queued', message='Waiting for this stage')
        self.assertEqual(
            checks_not_started.summary_lines(),
            ['Not started: Waiting for this stage', 'Checks: Not started'],
        )

    def test_checks_interrupted_unavailable_and_technical_lines(self):
        card = Card(
            'checks:c1',
            'checks',
            'c1',
            state='failed',
            message='Checks stopped',
            cwd='/tmp/wt-check',
            attempt_id='att-9',
            agent_id='checker-1',
            parent_agent_id='controller',
            checks={
                'unit': 'passed',
                'lint': 'interrupted',
                'e2e': 'unavailable',
                'typecheck': 'running',
            },
        )
        summary = '\n'.join(card.summary_lines())
        self.assertIn('1 passed', summary)
        self.assertIn('1 running', summary)
        self.assertIn('1 interrupted', summary)
        self.assertIn('1 unavailable', summary)
        self.assertNotIn('0 failed', summary)
        self.assertNotIn('completed', summary.casefold())
        self.assertNotIn('all passed', summary.casefold())

        technical = '\n'.join(card.technical_lines())
        self.assertIn('FAILED  Checks stopped', technical)
        self.assertIn('Worktree: /tmp/wt-check', technical)
        self.assertIn('File: —', technical)
        self.assertIn('1 passed · 0 failed · 1 running · 1 interrupted · 1 unavailable', technical)
        self.assertIn('Attempt: att-9', technical)
        self.assertIn('Agent: checker-1 · Parent: controller', technical)
        self.assertEqual(card.lines(), card.technical_lines())

    def test_malicious_labels_displayed_literally_without_controls(self):
        state = LiveState()
        state.consume({
            'type': 'stage',
            'stage': 'implementation',
            'task_id': 'sec-1',
            'state': 'running',
            'message': '\x1b]52;c;secret\x07[red]alert[/red]\u202e',
            'file': 'src/\x1b[31mevil.py',
            'agent_id': 'ag\x07-1',
            'parent_agent_id': 'ctrl\u202e',
        })
        card = state.cards['implementation:sec-1:ag\x07-1']
        for rendered in ('\n'.join(card.summary_lines()), '\n'.join(card.technical_lines())):
            self.assertNotIn('\x1b', rendered)
            self.assertNotIn('\x07', rendered)
            self.assertNotIn('\u202e', rendered)
            self.assertIn('[red]alert[/red]', rendered)

    def test_plan_summary_preserves_scopes_hides_raw_json_and_hashes(self):
        state = LiveState()
        self.assertEqual(state.plan_summary(), 'No plan yet.')

        state.consume({
            'type': 'run',
            'run': SimpleNamespace(
                run_id='run-42',
                version=1,
                events=({
                    'type': 'plan_ready',
                    'approval_hash': 'secret-internal-hash-999',
                    'plan': {
                        'requirements': [{'id': 'r1', 'description': 'Validate user tokens\x1b[31m'}],
                        'tasks': [
                            {
                                'id': 'task-auth',
                                'description': 'Add token parser',
                                'write_scopes': ['src/auth/parser.py', 'tests/test_auth.py'],
                            },
                            {
                                'id': 'task-docs',
                                'description': 'Review notes',
                                'write_scopes': [],
                            },
                        ],
                        'checks': [{'id': 'unit', 'argv': ['python', '-m', 'unittest']}],
                    },
                },),
            ),
        })

        summary = state.plan_summary()
        self.assertIn('Approval', summary)
        self.assertIn('Validate user tokens', summary)
        self.assertIn('Add token parser', summary)
        self.assertIn('src/auth/parser.py, tests/test_auth.py', summary)
        self.assertIn('Allowed write scopes: none', summary)
        self.assertIn('unit: python -m unittest', summary)
        self.assertNotIn('secret-internal-hash-999', summary)
        self.assertNotIn('"write_scopes"', summary)
        self.assertNotIn('"requirements"', summary)
        self.assertNotIn('\x1b', summary)

        # Verify ensure_stages and consume identity semantics remain intact.
        self.assertIn('planning:overview', state.cards)
        self.assertIn('implementation:task-auth', state.cards)
        self.assertIn('implementation:task-docs', state.cards)
        self.assertNotIn('implementation:overview', state.cards)

    def test_plan_summary_includes_dependencies_risk_and_criteria_cleanly(self):
        state = LiveState()
        state.consume({
            'type': 'run',
            'run': SimpleNamespace(
                run_id='run-99',
                version=1,
                events=({
                    'type': 'plan_ready',
                    'approval_hash': 'secret-approval-hash-xyz',
                    'plan': {
                        'requirements': [
                            {'id': 'req-1', 'description': 'Harden session validation\x1b[31m'},
                        ],
                        'criteria': [
                            {
                                'id': 'crit-auto',
                                'requirement_id': 'req-1',
                                'description': 'Unit suite verifies token expiry',
                                'manual': False,
                            },
                            {
                                'id': 'crit-manual',
                                'requirement_id': 'req-1',
                                'description': 'Confirm prompt wording in terminal\x07',
                                'manual': True,
                            },
                        ],
                        'tasks': [
                            {
                                'id': 'task-1',
                                'description': 'Update auth middleware',
                                'write_scopes': ['src/auth.py'],
                                'dependencies': ['task-0'],
                                'check_ids': ['unit', 'lint'],
                                'risk': 'high',
                            },
                            {
                                'id': 'task-2',
                                'description': 'Adjust docs',
                                'write_scopes': [],
                                'dependencies': [],
                                'check_ids': [],
                                'risk': 'low',
                            },
                        ],
                        'checks': [
                            {'id': 'unit', 'argv': ['python', '-m', 'unittest']},
                            {'id': 'lint', 'argv': ['ruff', 'check']},
                        ],
                    },
                },),
            ),
        })

        summary = state.plan_summary()
        self.assertIn('  - [auto] Unit suite verifies token expiry', summary)
        self.assertIn('  - [manual] Confirm prompt wording in terminal', summary)
        self.assertIn('[high risk]', summary)
        self.assertNotIn('[low risk]', summary)
        self.assertIn('  Allowed write scopes: src/auth.py', summary)
        self.assertIn('  Allowed write scopes: none', summary)
        self.assertIn('  Depends on: task-0', summary)
        self.assertIn('  Checks: unit, lint', summary)
        self.assertNotIn('secret-approval-hash-xyz', summary)
        self.assertNotIn('"write_scopes"', summary)
        self.assertNotIn('"requirements"', summary)
        self.assertNotIn('"dependencies"', summary)
        self.assertNotIn('\x1b', summary)
        self.assertNotIn('\x07', summary)

    def test_run_outcome_summary_helpers_for_completed_and_attention(self):
        from codex_flow.live import format_attention_summary, format_completed_summary

        completed_run = SimpleNamespace(
            run_id='run-done',
            version=5,
            model_calls=4,
            repair_calls=1,
            events=(
                {
                    'type': 'plan_ready',
                    'approval_hash': 'hash-1',
                    'plan': {
                        'tasks': [{'id': 't1'}, {'id': 't2'}],
                        'checks': [{'id': 'unit'}, {'id': 'lint'}],
                    },
                },
                {'type': 'task_integrated', 'task_id': 't1'},
                {'type': 'task_integrated', 'task_id': 't2'},
                {
                    'type': 'checks_recorded',
                    'evidence': [
                        {'check_id': 'unit', 'status': 'passed'},
                        {'check_id': 'lint', 'status': 'passed'},
                    ],
                },
            ),
        )
        completed_text = format_completed_summary(completed_run, 'abcdef1234567890extra')
        self.assertIn('2/2', completed_text)
        self.assertIn('4', completed_text)
        self.assertIn('1', completed_text)
        self.assertIn('abcdef123456', completed_text)
        self.assertNotIn('abcdef1234567890extra', completed_text)
        self.assertIn('View changes', completed_text)
        self.assertIn('View report', completed_text)
        self.assertIn('not been applied to your source checkout', completed_text)

        attention_run = SimpleNamespace(
            run_id='run-fail',
            version=4,
            model_calls=2,
            repair_calls=1,
            events=(
                {
                    'type': 'checks_recorded',
                    'evidence': [
                        {'check_id': 'unit', 'status': 'passed'},
                        {'check_id': 'e2e', 'status': 'failed'},
                    ],
                },
                {
                    'type': 'review_recorded',
                    'findings': [
                        {'id': 'low-note', 'severity': 'low', 'reason': 'minor style'},
                        {'id': 'sec-issue', 'severity': 'high', 'reason': 'Leaked token=supersecret\x1b[31m'},
                    ],
                },
                {
                    'type': 'needs_attention',
                    'reason': 'criteria-not-verified',
                    'category': 'CheckFailure',
                    'detail': 'e2e failed with Authorization: Bearer topsecret\x07',
                },
            ),
        )
        attention_text = format_attention_summary(attention_run, 'Work stopped\x1b[31m.')
        self.assertIn('Work stopped', attention_text)
        self.assertIn('criteria-not-verified', attention_text)
        self.assertIn('CheckFailure', attention_text)
        self.assertIn('e2e', attention_text)
        self.assertIn('sec-issue', attention_text)
        self.assertNotIn('low-note', attention_text)
        self.assertNotIn('supersecret', attention_text)
        self.assertNotIn('topsecret', attention_text)
        self.assertNotIn('\x1b', attention_text)
        self.assertNotIn('\x07', attention_text)


if __name__ == '__main__':
    unittest.main()
