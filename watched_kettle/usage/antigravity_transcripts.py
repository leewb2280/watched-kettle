"""Per-turn token totals from Antigravity transcript files.

Antigravity writes one JSONL transcript per conversation under
``<gemini_root>/antigravity*/brain/<conversation_id>/.system_generated/logs/transcript.jsonl``.
Each ``USER_INPUT`` step starts a turn and each ``PLANNER_RESPONSE`` step
records ``input_tokens``, ``cache_read_tokens``, ``output_tokens`` and ``model``.
Prompts, thoughts, tool arguments and paths never leave this module; the
workspace folder becomes a 16-char hash and a display folder name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path

from watched_kettle.integrations.antigravity_transcript import (
    extract_workspace,
    title_from_entry,
)
from watched_kettle.integrations.claude_code_hooks import project_identity
from watched_kettle.usage.claude_code_transcripts import (
    MAIN_PART,
    MAX_PARSED_LINE_BYTES,
    TurnPart,
)
from watched_kettle.usage.identifiers import hash_identifier


_BRAIN_SURFACES = ("antigravity-cli", "antigravity-ide", "antigravity", "")


@dataclass
class FilePass:
    """Resumable parse of one Antigravity transcript from a turn boundary."""

    path: Path
    session_id: str
    part: str
    offset: int
    turns: dict = field(default_factory=dict)
    order: list = field(default_factory=list)
    current: str = ""
    current_offset: int = 0
    title: str = ""
    project_label: str = ""
    project_hash: str = ""
    pending: bytes = b""
    skipping: bool = False

    @property
    def session_hash(self):
        return hash_identifier(self.session_id)

    def read(self, budget_bytes):
        """Parse up to ``budget_bytes``; return True at the end of the file."""
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            data = stream.read(budget_bytes)
        if not data:
            return True
        pieces = (self.pending + data).split(b"\n")
        line_start = self.offset - len(self.pending)
        self.pending = pieces.pop()
        for piece in pieces:
            if self.skipping:
                self.skipping = False
            elif piece.strip():
                self._line(piece, line_start)
            line_start += len(piece) + 1
        self.offset += len(data)
        if len(self.pending) > MAX_PARSED_LINE_BYTES:
            self.pending = b""
            self.skipping = True
        return len(data) < budget_bytes

    def _line(self, raw, line_start):
        if len(raw) > MAX_PARSED_LINE_BYTES:
            return
        try:
            entry = json.loads(raw)
        except UnicodeDecodeError, ValueError:
            return
        if not isinstance(entry, dict):
            return

        kind = entry.get("type")
        source = entry.get("source")
        stamp = _timestamp(entry.get("created_at") or entry.get("timestamp"))
        step_idx = entry.get("step_index")
        step_key = (
            f"step-{step_idx}"
            if isinstance(step_idx, int) and not isinstance(step_idx, bool)
            else f"step-{len(self.order)}"
        )

        if kind == "USER_INPUT" or source == "USER_EXPLICIT":
            content = entry.get("content")
            if not self.project_hash and isinstance(content, str):
                cwd = extract_workspace(content)
                if cwd:
                    identity = project_identity(cwd)
                    self.project_hash = identity.get("project_ref", "")
                    self.project_label = identity.get("project_label", "")
            if not self.title:
                found_title = title_from_entry(entry)
                if found_title:
                    self.title = found_title
            self.current = step_key
            self.current_offset = line_start
            if step_key not in self.turns:
                self.order.append(step_key)
                self.turns[step_key] = TurnPart(
                    self.session_hash, hash_identifier(step_key), self.part
                )
            part = self.turns[step_key]
            if stamp is not None:
                part.started_at = min(filter(None, (part.started_at, stamp)))
                part.completed_at = max(filter(None, (part.completed_at, stamp)))
            return

        if kind != "PLANNER_RESPONSE":
            return

        if not self.current:
            self.current = "step-0"
            self.current_offset = line_start
            if self.current not in self.turns:
                self.order.append(self.current)
                self.turns[self.current] = TurnPart(
                    self.session_hash, hash_identifier(self.current), self.part
                )

        part = self.turns.get(self.current)
        if part is None:
            return
        if stamp is not None:
            part.started_at = min(filter(None, (part.started_at, stamp)))
            part.completed_at = max(filter(None, (part.completed_at, stamp)))

        usage = {
            "input_tokens": entry.get("input_tokens", 0),
            "cache_creation_input_tokens": entry.get("cache_creation_tokens", 0),
            "cache_read_input_tokens": entry.get("cache_read_tokens", 0),
            "output_tokens": entry.get("output_tokens", 0),
        }
        part.add_usage(step_key, usage)
        model = entry.get("model")
        if isinstance(model, str) and model.strip() and not model.startswith("<"):
            part.model = model.strip()[:80]
        tool_calls = entry.get("tool_calls")
        part.stop_reason = (
            "tool_use"
            if isinstance(tool_calls, list) and len(tool_calls) > 0
            else "end_turn"
        )

    def finish(self, idle):
        for index, prompt in enumerate(self.order):
            part = self.turns[prompt]
            part.project_hash = self.project_hash
            if self.part != MAIN_PART:
                continue
            if part.stop_reason == "end_turn":
                part.outcome = "completed"
            elif index < len(self.order) - 1 or idle:
                part.outcome = "cancelled"
            else:
                part.outcome = "running"
        return [self.turns[prompt] for prompt in self.order]

    @property
    def resume_offset(self):
        return self.current_offset if self.order else self.offset - len(self.pending)


def transcript_files(config_dir):
    """Yield ``(path, session_id, part)`` for Antigravity conversation transcripts."""
    root = Path(config_dir)
    seen = set()
    for surface in _BRAIN_SURFACES:
        brain = (root / surface / "brain") if surface else (root / "brain")
        try:
            if not brain.is_dir():
                continue
            folders = [path for path in brain.iterdir() if path.is_dir()]
        except OSError:
            continue
        for folder in folders:
            session_id = folder.name
            if session_id in seen:
                continue
            transcript = folder / ".system_generated" / "logs" / "transcript.jsonl"
            try:
                if transcript.is_file():
                    seen.add(session_id)
                    yield transcript, session_id, MAIN_PART
            except OSError:
                continue


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)
