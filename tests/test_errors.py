import unittest
import _support
from codex_flow.context import ContextTooLarge
from codex_flow.errors import exception_details


class ErrorDetailsTest(unittest.TestCase):
    def test_nested_group_exposes_root_cause_and_redacts(self):
        error=ExceptionGroup('wrapper',[ExceptionGroup('nested',[ContextTooLarge('Context exceeds bound')]),ValueError('token=example-secret')])
        details=exception_details(error)
        self.assertEqual(details[0],{'category':'ContextTooLarge','detail':'Context exceeds bound'})
        self.assertNotIn('example-secret',str(details))

    def test_parallel_errors_are_bounded(self):
        self.assertEqual(len(exception_details(ExceptionGroup('many',[ValueError('bad') for _ in range(20)]))),8)
