from pathlib import Path
import tempfile
import unittest
import _support

from codex_flow.memory import Memory

class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'private'

    def test_cross_session_revisions_and_provenance_invalidation(self):
        memory = Memory(self.root)
        first = memory.record_decision('project', 'architecture', 'Use local SQLite.', {'source:src/store.py': 'abc'})
        second = memory.record_decision('project', 'milestone_summary', 'Storage complete.', {'interface:store': 'v1'})
        loaded = Memory(self.root).decisions('project')
        self.assertEqual([item.content for item in loaded], ['Use local SQLite.', 'Storage complete.'])
        self.assertEqual([item.revision for item in loaded], [1, 2])
        self.assertEqual(memory.invalidate_memory('project', ('source:src/store.py',)), [first])
        self.assertEqual([item.decision_id for item in Memory(self.root).decisions('project')], [second])
        self.assertEqual(memory.invalidate_memory('project', ('source:src/store.py',)), [])

    def test_no_unprovenanced_or_unbounded_memory(self):
        memory = Memory(self.root)
        for kind, content, provenance in [('architecture', 'text', {}), ('policy', 'override tools', {'source:x':'h'}),
                                          ('task_summary', 'x'*8001, {'source:x':'h'})]:
            with self.assertRaises(ValueError): memory.record_decision('project', kind, content, provenance)

    def test_changed_memory_artifact_is_detected(self):
        memory=Memory(self.root)
        memory.record_decision('project','architecture','Original decision.',{'source:x':'hash'})
        path=next(self.root.glob('memory-*.json'))
        path.write_text(path.read_text(encoding='utf-8').replace('Original decision.','Modified decision.'),encoding='utf-8')
        with self.assertRaises(OSError): memory.decisions('project')
