"""Bounded interactive session context, compaction, pinning, and inspection."""

from dataclasses import dataclass
from pathlib import Path

from .memory import Memory
from .recovery import latest_event, run_state

MAX_HISTORY_TURNS = 12
MAX_HISTORY_ITEM_CHARS = 4096
MAX_HISTORY_TOTAL_CHARS = 32768
MAX_SUMMARY_CHARS = 4096
MAX_PINS = 20
MAX_PIN_CHARS = 2000
MAX_PINS_TOTAL_CHARS = 8000
MAX_CLARIFYING_ITEMS = 12


@dataclass(frozen=True, slots=True)
class CompactionResult:
    """Summary of one conversation compaction pass."""

    compacted_messages: int
    kept_messages: int
    before_chars: int
    after_chars: int
    before_tokens: int
    after_tokens: int
    summary: str


def approx_tokens(chars: int) -> int:
    """Return a conservative character-based token estimate (~4 chars/token)."""
    return (max(0, chars) + 3) // 4 if chars > 0 else 0


def _clean_line(text: str, limit: int = 240) -> str:
    collapsed = " ".join(str(text).split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def _discover_instruction_files(repo: Path) -> list[tuple[Path, int]]:
    """Discover AGENTS.md files along the repository ancestor chain."""
    resolved = Path(repo).resolve()
    candidates = [parent / "AGENTS.md" for parent in reversed(resolved.parents)]
    candidates.append(resolved / "AGENTS.md")
    found: list[tuple[Path, int]] = []
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        try:
            if path.is_file():
                found.append((path, path.stat().st_size))
        except OSError:
            continue
    return found


class SessionContext:
    """Tracks bounded conversation history, compacted summaries, and pinned notes."""

    def __init__(
        self,
        *,
        max_turns: int = MAX_HISTORY_TURNS,
        max_item_chars: int = MAX_HISTORY_ITEM_CHARS,
        max_total_chars: int = MAX_HISTORY_TOTAL_CHARS,
        max_summary_chars: int = MAX_SUMMARY_CHARS,
    ):
        self.max_turns = max_turns
        self.max_item_chars = max_item_chars
        self.max_total_chars = max_total_chars
        self.max_summary_chars = max_summary_chars
        self._history: list[dict[str, str]] = []
        self.summary: str = ""
        self.pins: list[str] = []
        self.clarifying: list[str] = []

    @property
    def history(self) -> list[dict[str, str]]:
        return self._history

    @history.setter
    def history(self, value) -> None:
        self._history = self._bound_entries(value)

    def _bound_entries(self, entries) -> list[dict[str, str]]:
        recent = list(entries or ())[-self.max_turns :]
        bounded: list[dict[str, str]] = []
        total = 0
        for item in reversed(recent):
            if not isinstance(item, dict):
                raise ValueError("History entries must be mappings")
            role = item.get("role")
            content = item.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                raise ValueError("History entries require role ('user'|'assistant') and string content")
            text = content[: self.max_item_chars]
            if total + len(text) > self.max_total_chars:
                remaining = self.max_total_chars - total
                if remaining > 0:
                    bounded.append({"role": role, "content": text[:remaining]})
                break
            bounded.append({"role": role, "content": text})
            total += len(text)
        bounded.reverse()
        return bounded

    def record_turn(self, user_text: str, assistant_text: str) -> None:
        """Append one user/assistant turn pair and enforce session bounds."""
        self._history.extend(
            (
                {"role": "user", "content": str(user_text)},
                {"role": "assistant", "content": str(assistant_text)},
            )
        )
        self._history = self._bound_entries(self._history)

    def record_clarifying(self, user_text: str) -> None:
        """Append one clarifying user message, bounded to recent items."""
        self.clarifying = [*self.clarifying, str(user_text)][-MAX_CLARIFYING_ITEMS:]

    def consume_clarifying(self, user_text: str) -> str:
        """Combine any pending clarifying chain with the final change request."""
        request = "\n\n".join([*self.clarifying, str(user_text)])
        self.clarifying = []
        return request

    def clear_clarifying(self) -> None:
        self.clarifying = []

    def pin(self, note: str) -> int:
        """Pin a persistent session context note and return its 1-based index."""
        text = " ".join(str(note).split())
        if not text:
            raise ValueError("Usage: /context pin NOTE")
        if len(text) > MAX_PIN_CHARS:
            raise ValueError(f"Pinned note exceeds {MAX_PIN_CHARS} characters")
        if text in self.pins:
            return self.pins.index(text) + 1
        if len(self.pins) >= MAX_PINS:
            raise ValueError(f"At most {MAX_PINS} pinned notes are allowed; unpin one first")
        if sum(len(item) for item in self.pins) + len(text) > MAX_PINS_TOTAL_CHARS:
            raise ValueError(f"Pinned context exceeds {MAX_PINS_TOTAL_CHARS} characters")
        self.pins.append(text)
        return len(self.pins)

    def unpin(self, selector: str) -> int:
        """Remove a 1-based pinned note or 'all'; returns count removed."""
        token = str(selector).strip().lower()
        if not token:
            raise ValueError("Usage: /context unpin NUMBER|all")
        if token == "all":
            count = len(self.pins)
            self.pins.clear()
            return count
        try:
            index = int(token)
        except ValueError as error:
            raise ValueError("Usage: /context unpin NUMBER|all") from error
        if not 1 <= index <= len(self.pins):
            raise ValueError(f"Pin #{index} does not exist")
        self.pins.pop(index - 1)
        return 1

    def clear(self, *, include_pins: bool = False) -> None:
        """Clear conversation history, compacted summary, and clarifying chain."""
        self._history = []
        self.summary = ""
        self.clarifying = []
        if include_pins:
            self.pins.clear()

    def compact(self, focus: str = "", *, keep_recent: int = 2) -> CompactionResult:
        """Compact older conversation turns into a bounded summary."""
        before_chars = self.total_chars()
        before_tokens = approx_tokens(before_chars)
        keep_count = max(0, keep_recent * 2)
        if not self._history:
            return CompactionResult(
                compacted_messages=0,
                kept_messages=0,
                before_chars=before_chars,
                after_chars=before_chars,
                before_tokens=before_tokens,
                after_tokens=before_tokens,
                summary=self.summary,
            )
        if len(self._history) <= keep_count and keep_count > 0:
            # When history is already within keep_recent, compact everything except the latest pair if possible.
            keep_count = 2 if len(self._history) > 2 else 0
        split_at = max(0, len(self._history) - keep_count)
        older = self._history[:split_at]
        recent = self._history[split_at:]
        if not older:
            older = list(self._history)
            recent = []

        focus_text = " ".join(focus.split())
        focus_terms = [term.lower() for term in focus_text.split() if len(term) > 2]

        bullets: list[str] = []
        if self.summary:
            bullets.append(self.summary)
        if focus_text:
            bullets.append(f"Compaction focus: {focus_text}")

        for entry in older:
            role_label = "User" if entry["role"] == "user" else "Assistant"
            limit = 220
            if focus_terms and any(term in entry["content"].lower() for term in focus_terms):
                limit = 360
            bullets.append(f"- {role_label}: {_clean_line(entry['content'], limit=limit)}")

        combined = "\n".join(bullets)
        if len(combined) > self.max_summary_chars:
            # Keep the most recent summary lines within the summary budget.
            trimmed: list[str] = []
            used = 0
            for line in reversed(bullets):
                cost = len(line) + (1 if trimmed else 0)
                if used + cost > self.max_summary_chars:
                    continue
                trimmed.append(line)
                used += cost
            trimmed.reverse()
            combined = "\n".join(trimmed) if trimmed else combined[-self.max_summary_chars :]

        self.summary = combined
        self._history = self._bound_entries(recent)
        after_chars = self.total_chars()
        return CompactionResult(
            compacted_messages=len(older),
            kept_messages=len(self._history),
            before_chars=before_chars,
            after_chars=after_chars,
            before_tokens=before_tokens,
            after_tokens=approx_tokens(after_chars),
            summary=self.summary,
        )

    def history_chars(self) -> int:
        return sum(len(item["content"]) for item in self._history)

    def pins_chars(self) -> int:
        return sum(len(item) for item in self.pins)

    def clarifying_chars(self) -> int:
        return sum(len(item) for item in self.clarifying)

    def total_chars(self) -> int:
        return self.history_chars() + len(self.summary) + self.pins_chars() + self.clarifying_chars()

    def usage_percent(self) -> int:
        budget = max(1, self.max_total_chars)
        return min(100, round((self.total_chars() * 100) / budget))

    def status_line(self) -> str:
        """Return a concise status string suitable for the TUI header."""
        turns = len(self._history)
        parts = [f"Context {self.usage_percent()}%"]
        if turns:
            parts.append(f"{turns} msg{'s' if turns != 1 else ''}")
        if self.summary:
            parts.append("compacted")
        if self.pins:
            parts.append(f"{len(self.pins)} pin{'s' if len(self.pins) != 1 else ''}")
        return " · ".join(parts)

    def snapshot(self, repo: Path, *, runtime_root: Path | None = None, run=None) -> dict:
        """Build a structured inspection snapshot of session and project context."""
        instruction_files = _discover_instruction_files(repo)
        memory_items: list[dict[str, str]] = []
        if runtime_root is not None:
            memory_root = Path(runtime_root) / "memory"
            if memory_root.is_dir():
                try:
                    decisions = Memory(memory_root).decisions(str(Path(repo).resolve()))
                    memory_items = [
                        {
                            "id": item.decision_id,
                            "kind": item.kind,
                            "revision": str(item.revision),
                            "preview": _clean_line(item.content, limit=140),
                        }
                        for item in decisions[-8:]
                    ]
                except Exception:
                    memory_items = []

        run_info = None
        if run is not None:
            context_events = [e for e in run.events if e.get("type") == "context_built"]
            plan_event = latest_event(run, "plan_ready")
            run_info = {
                "run_id": run.run_id,
                "state": run_state(run),
                "context_manifests": len(context_events),
                "has_plan": plan_event is not None,
            }

        total = self.total_chars()
        return {
            "repo": str(Path(repo).resolve()),
            "history_messages": len(self._history),
            "history_limit": self.max_turns,
            "history_chars": self.history_chars(),
            "history_budget": self.max_total_chars,
            "summary_chars": len(self.summary),
            "summary": self.summary,
            "pins": list(self.pins),
            "pins_chars": self.pins_chars(),
            "clarifying_count": len(self.clarifying),
            "clarifying_chars": self.clarifying_chars(),
            "total_chars": total,
            "approx_tokens": approx_tokens(total),
            "usage_percent": self.usage_percent(),
            "instruction_files": [
                {"path": str(path), "bytes": size} for path, size in instruction_files
            ],
            "memory_decisions": memory_items,
            "run": run_info,
        }

    def format_report(self, repo: Path, *, runtime_root: Path | None = None, run=None) -> str:
        """Format a human-readable context report for /context."""
        snap = self.snapshot(repo, runtime_root=runtime_root, run=run)
        lines = [
            f"Project: {snap['repo']}",
            (
                f"Session usage: {snap['total_chars']:,} / {snap['history_budget']:,} chars "
                f"(~{snap['approx_tokens']:,} tokens, {snap['usage_percent']}%)"
            ),
            f"Conversation messages: {snap['history_messages']} / {snap['history_limit']} ({snap['history_chars']:,} chars)",
            f"Compacted summary: {snap['summary_chars']:,} chars",
            f"Pinned notes: {len(snap['pins'])} ({snap['pins_chars']:,} chars)",
            f"Pending clarifications: {snap['clarifying_count']} ({snap['clarifying_chars']:,} chars)",
        ]

        if snap["pins"]:
            lines.append("")
            lines.append("Pinned session context:")
            for index, note in enumerate(snap["pins"], start=1):
                lines.append(f"  {index}. {note}")

        if snap["summary"]:
            lines.append("")
            lines.append("Compacted conversation summary:")
            lines.append(snap["summary"])

        if snap["instruction_files"]:
            lines.append("")
            lines.append("Project instructions (AGENTS.md):")
            for item in snap["instruction_files"]:
                lines.append(f"  - {item['path']} ({item['bytes']:,} bytes)")

        if snap["memory_decisions"]:
            lines.append("")
            lines.append(f"Advisory project memory ({len(snap['memory_decisions'])} recent):")
            for item in snap["memory_decisions"]:
                lines.append(f"  - [{item['kind']} r{item['revision']}] {item['preview']}")

        if snap["run"] is not None:
            info = snap["run"]
            lines.append("")
            lines.append(
                f"Attached run: {info['run_id']} · state={info['state']} · "
                f"context_manifests={info['context_manifests']}"
            )

        lines.extend(
            [
                "",
                "Commands:",
                "  /compact [focus]           Compact older turns into a bounded summary",
                "  /clear                     Clear conversation history and summary",
                "  /context pin NOTE          Pin a persistent note for this session",
                "  /context unpin N|all       Remove a pinned note or all pins",
                "  /context clear [all]       Clear conversation (or 'all' including pins)",
            ]
        )
        return "\n".join(lines)
