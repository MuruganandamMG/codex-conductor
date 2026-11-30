"""Independent, candidate-bound review and explicit human finding decisions."""
from dataclasses import dataclass
import asyncio
import hashlib
import json
import os


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    severity: str
    location: str
    reason: str
    criterion: str
    disposition: str


@dataclass(frozen=True, slots=True)
class ReviewResult:
    candidate_fingerprint: str
    outcome: str
    findings: tuple[Finding, ...]
    session_id: str | None = None
    error: str | None = None

    @property
    def accepted(self):
        return acceptable_review(self)


def parse_review(payload, fingerprint: str, criteria_ids: tuple[str, ...]) -> ReviewResult:
    if (not isinstance(payload, dict) or set(payload) != {'version', 'candidate_fingerprint', 'outcome', 'findings'} or
            type(payload.get('version')) is not int or
            payload['version'] != 1 or payload.get('candidate_fingerprint') != fingerprint or
            payload.get('outcome') not in ('accepted', 'changes-required') or
            not isinstance(payload.get('findings'), list)):
        raise ValueError('Missing, stale or invalid review output')
    findings = []
    for item in payload['findings']:
        fields = ('severity', 'location', 'reason', 'criterion', 'disposition')
        if (not isinstance(item, dict) or set(item) != set(fields) or
                any(not isinstance(item.get(k), str) or not item[k].strip() for k in fields) or
                item['severity'] not in ('low', 'medium', 'high', 'critical') or
                item['criterion'] not in criteria_ids):
            raise ValueError('Invalid review finding')
        try:
            content = json.dumps([fingerprint, item], ensure_ascii=False, sort_keys=True).encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Review text is not valid UTF-8') from None
        key = hashlib.sha256(content).hexdigest()
        if any(f.id == key for f in findings):
            raise ValueError('Duplicate review finding')
        findings.append(Finding(key, **item))
    if payload['outcome'] == 'changes-required' and not findings:
        raise ValueError('Changes require a structured finding')
    return ReviewResult(fingerprint, payload['outcome'], tuple(findings))


def acceptable_review(review: ReviewResult, waived: frozenset[str] = frozenset()) -> bool:
    if review.error or review.outcome not in ('accepted', 'changes-required'):
        return False
    blockers = [f for f in review.findings if f.severity != 'low']
    if any(f.id not in waived for f in blockers):
        return False
    return review.outcome == 'accepted' or bool(blockers and all(f.id in waived for f in blockers))


async def review_candidate(workspace, context, *, attempt, criteria_ids: tuple[str, ...],
                           fingerprint_fn=None) -> ReviewResult:
    from .codex import run_stage
    if attempt.selection.role != 'review' or attempt.expected_session_id is not None:
        raise ValueError('Independent review requires a fresh review-role attempt')
    if attempt.cwd.resolve(strict=True).parts != workspace.root.resolve(strict=True).parts:
        raise ValueError('Review attempt must address the candidate workspace')
    if fingerprint_fn is None:
        from .workspace import fingerprint as fingerprint_fn
    before = await asyncio.to_thread(fingerprint_fn, workspace)
    result = await run_stage(attempt, context)
    after = await asyncio.to_thread(fingerprint_fn, workspace)
    if after != before:
        return ReviewResult(before, 'unavailable', (), result.session_id, 'review-mutated-candidate')
    if result.outcome != 'completed':
        return ReviewResult(before, 'unavailable', (), result.session_id, result.error or 'review-unavailable')
    try:
        parsed = parse_review(result.output, before, criteria_ids)
    except ValueError:
        return ReviewResult(before, 'unavailable', (), result.session_id, 'invalid-review-output')
    return ReviewResult(parsed.candidate_fingerprint, parsed.outcome, parsed.findings, result.session_id)


def waive_finding(run_id: str, finding_id: str, candidate_hash: str, reason: str, *, store,
                  current_fingerprint: str) -> None:
    if os.environ.get('CODEX_FLOW_WORKER'):
        raise PermissionError('Workers cannot record human decisions')
    if not isinstance(reason, str) or not reason.strip() or candidate_hash != current_fingerprint:
        raise ValueError('Waiver requires a current candidate and nonempty human reason')
    with store.claim_run(run_id):
        record = store.read_run(run_id)
        events = record.events
        # Only a controller-recorded review is authority; a CLI-supplied finding is not.
        reviews = [e for e in events if e.get('type') == 'review_recorded']
        if not reviews:
            raise ValueError('No recorded review')
        latest = reviews[-1]
        if latest.get('candidate_fingerprint') != candidate_hash:
            raise ValueError('Review candidate is stale')
        ids = {f.get('id') for f in latest.get('findings', []) if isinstance(f, dict)}
        if finding_id not in ids:
            raise ValueError('Unknown finding')
        store.transition(run_id, record.version, {'type': 'finding_waived', 'finding_id': finding_id,
            'candidate_fingerprint': candidate_hash, 'reason': reason.strip(), 'actor': 'human'})
