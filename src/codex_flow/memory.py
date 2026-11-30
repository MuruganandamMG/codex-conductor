"""Versioned, provenance-bound advisory memory in immutable private artifacts."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4
from .artifacts import write_artifact
from .locks import file_lock
from .privacy import private_root, managed_file

_KINDS = {'architecture', 'interface', 'rationale', 'task_summary', 'milestone_summary'}

@dataclass(frozen=True, slots=True)
class Decision:
    decision_id: str
    project_id: str
    revision: int
    kind: str
    content: str
    provenance: dict[str, str]
    created_at: str

class Memory:
    def __init__(self, root: Path):
        self.root = Path(root)
        with private_root(self.root): pass

    def _prefix(self, project_id):
        if not isinstance(project_id, str) or not project_id.strip(): raise ValueError('Project identity is required')
        return 'memory-' + sha256(project_id.encode('utf-8')).hexdigest() + '-'

    def _records(self, project_id):
        prefix = self._prefix(project_id)
        records = []
        with private_root(self.root) as user:
            for path in self.root.glob(prefix+'*.json'):
                with managed_file(path, user): record = json.loads(path.read_text(encoding='utf-8'))
                if path.stem.rsplit('-',1)[-1] != sha256(path.read_bytes()).hexdigest():
                    raise OSError('Memory artifact integrity failure')
                if record.get('schema') != 1 or record.get('project_id') != project_id:
                    raise ValueError('Memory identity/schema mismatch')
                records.append(record)
        return sorted(records, key=lambda item: item['revision'])

    def _append(self, project_id, records, record):
        record.update(schema=1, project_id=project_id, revision=1+max((item['revision'] for item in records), default=0),
                      created_at=datetime.now(timezone.utc).isoformat())
        data = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
        name = self._prefix(project_id) + sha256(data).hexdigest() + '.json'
        write_artifact(self.root, name, data)

    def record_decision(self, project_id, kind, content, provenance):
        if kind not in _KINDS or not isinstance(content, str) or not content.strip() or len(content)>8000:
            raise ValueError('Memory requires a bounded advisory decision or summary')
        if not isinstance(provenance, dict) or not provenance or any(not isinstance(k,str) or not k or not isinstance(v,str) or not v for k,v in provenance.items()):
            raise ValueError('Memory requires nonempty source provenance')
        with file_lock(self.root/'.memory.lock'):
            records = self._records(project_id)
            decision_id = str(uuid4())
            self._append(project_id, records, {'type':'decision','decision_id':decision_id,'kind':kind,
                         'content':content,'provenance':dict(provenance)})
            return decision_id

    def decisions(self, project_id):
        with file_lock(self.root/'.memory.lock'):
            records = self._records(project_id)
            invalid = {identity for item in records if item['type']=='invalidation' for identity in item['decision_ids']}
            return tuple(Decision(item['decision_id'],project_id,item['revision'],item['kind'],item['content'],
                                  dict(item['provenance']),item['created_at'])
                         for item in records if item['type']=='decision' and item['decision_id'] not in invalid)

    def invalidate_memory(self, project_id, changed_sources):
        changed = set(changed_sources)
        with file_lock(self.root/'.memory.lock'):
            records = self._records(project_id)
            invalid = {identity for item in records if item['type']=='invalidation' for identity in item['decision_ids']}
            affected = [item['decision_id'] for item in records if item['type']=='decision' and item['decision_id'] not in invalid
                        and any(key in changed or key.partition(':')[2] in changed for key in item['provenance'])]
            if affected:
                self._append(project_id, records, {'type':'invalidation','decision_ids':affected,'changed_sources':sorted(changed)})
            return affected


def _memory(memory=None, root=None):
    if memory is not None: return memory
    if root is None:
        from .config import prepare_default_runtime_root
        runtime = prepare_default_runtime_root()
        with private_root(runtime): pass
        root = runtime/'memory'
    return Memory(root)


def record_decision(project_id: str, kind: str, content: str, provenance: dict[str,str], *, memory=None, root=None) -> str:
    return _memory(memory,root).record_decision(project_id,kind,content,provenance)


def invalidate_memory(project_id: str, changed_sources: tuple[str,...], *, memory=None, root=None) -> list[str]:
    return _memory(memory,root).invalidate_memory(project_id,changed_sources)
