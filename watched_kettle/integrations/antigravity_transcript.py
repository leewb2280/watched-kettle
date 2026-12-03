"""Detect Antigravity session titles, tool waits and silent turn ends from transcripts.

Antigravity writes per-conversation JSONL transcripts under
``<gemini_root>/antigravity*/brain/<conversation_id>/.system_generated/logs/transcript.jsonl``
and stores generated session summaries in ``conversation_summaries.db``.
This monitor watches active sessions, prefers the summary DB title (falling back
to the first user request line) as an in-memory display title (never logged or
persisted), and observes planner tool calls (such as ``ask_question`` or
``invoke_subagent``) without installing an intrusive ``PreToolUse`` hook.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import time

from PySide6.QtCore import QObject, QTimer, Signal

from watched_kettle.integrations.antigravity_launcher import (
    _SESSION_ID,
    _clean_title_line,
    _summary_db_candidates,
    _valid_session_id,
    extract_workspace as extract_workspace,
    gemini_config_dir,
    locate_transcript,
    summary_metadata as summary_metadata,
    summary_scope as summary_scope,
    summary_title,
    summary_workspace as summary_workspace,
)


POLL_INTERVAL_MS = 1_000
MAX_READ_BYTES_PER_POLL = 1024 * 1024
MAX_CLASSIFIED_LINE_BYTES = 128 * 1024
MAX_LOCATE_ATTEMPTS = 30
TITLE_SCAN_BYTES = 128 * 1024
_USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL | re.IGNORECASE
)
_TURN_EVENTS = frozenset(
    {
        "prompt",
        "tool_start",
        "tool_end",
        "tool_failed",
        "permission",
        "waiting",
        "question_wait",
        "heartbeat",
        "task_start",
    }
)
_TURN_END_EVENTS = frozenset({"done", "cancelled", "failed", "session_end"})


def antigravity_detected(config_dir=None):
    """Whether Antigravity config exists on this PC."""
    root = Path(config_dir) if config_dir else gemini_config_dir()
    try:
        if not root.is_dir():
            return False
        for name in ("antigravity-cli", "antigravity-ide", "antigravity", "brain"):
            if (root / name).is_dir():
                return True
        if (root / "config" / "hooks.json").is_file():
            return True
        return False
    except OSError:
        return False


def _parse_line(line):
    if len(line) > MAX_CLASSIFIED_LINE_BYTES:
        return None
    try:
        entry = json.loads(line)
    except UnicodeDecodeError, ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def title_from_entry(entry):
    """Extract a display title from a USER_INPUT transcript entry."""
    if not isinstance(entry, dict):
        return None
    if entry.get("type") != "USER_INPUT" and entry.get("source") != "USER_EXPLICIT":
        return None
    content = entry.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    match = _USER_REQUEST_RE.search(content)
    extracted = match.group(1) if match else content
    if "<" in extracted and ">" in extracted and not match:
        return None
    title = _clean_title_line(extracted)
    return title or None


def planner_tool_events(entry, session_id):
    """Return normalized tool/wait events from a PLANNER_RESPONSE entry."""
    if not isinstance(entry, dict) or entry.get("type") != "PLANNER_RESPONSE":
        return ()
    calls = entry.get("tool_calls")
    if not isinstance(calls, list) or not calls:
        return ()
    step_idx = entry.get("step_index")
    step_prefix = (
        f"step-{step_idx}"
        if isinstance(step_idx, int) and not isinstance(step_idx, bool)
        else "step"
    )
    events = []
    now = time.time()
    for index, call in enumerate(calls):
        if not isinstance(call, dict):
            continue
        name = str(call.get("name") or "")
        if not name:
            continue
        call_id = str(call.get("id") or f"{step_prefix}-{index}")
        if name == "ask_question":
            events.append(
                {
                    "source": "antigravity",
                    "event": "question_wait",
                    "session_id": session_id,
                    "agent_scope": "main",
                    "event_id": call_id,
                    "collected_at": now,
                }
            )
        elif name in {"invoke_subagent", "swarm", "run_workflow"}:
            events.append(
                {
                    "source": "antigravity",
                    "event": "tool_start",
                    "session_id": session_id,
                    "agent_scope": "main",
                    "event_id": call_id,
                    "tool_status": "started",
                    "tool_kind": "subagent_wait",
                    "collected_at": now,
                }
            )
        elif name == "schedule":
            events.append(
                {
                    "source": "antigravity",
                    "event": "tool_start",
                    "session_id": session_id,
                    "agent_scope": "main",
                    "event_id": call_id,
                    "tool_status": "started",
                    "tool_kind": "time_wait",
                    "collected_at": now,
                }
            )
    return tuple(events)


class AntigravityTranscriptTail:
    """Read newly appended lines and scan initial user input for the title."""

    def __init__(self, path, session_id):
        self.path = Path(path)
        self.session_id = session_id
        self.offset = self.path.stat().st_size
        self._pending = bytearray()
        self._skipping = False
        self.title = ""
        self._scan_initial_title()

    def _scan_initial_title(self):
        with self.path.open("rb") as stream:
            data = stream.read(min(self.offset, TITLE_SCAN_BYTES))
        for line in data.split(b"\n"):
            if not line.strip():
                continue
            found = title_from_entry(_parse_line(line))
            if found:
                self.title = found
                return

    def read_events(self):
        size = self.path.stat().st_size
        if size < self.offset:
            self.offset = 0
            self._pending.clear()
            self._skipping = False
        if size == self.offset:
            return ()
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            data = stream.read(MAX_READ_BYTES_PER_POLL)
        self.offset += len(data)
        pieces = data.split(b"\n")
        remainder = pieces.pop()
        emitted = []
        for piece in pieces:
            if self._skipping:
                self._skipping = False
                continue
            line = bytes(self._pending) + piece
            self._pending.clear()
            if not line.strip():
                continue
            entry = _parse_line(line)
            if not self.title:
                found = title_from_entry(entry)
                if found:
                    self.title = found
            emitted.extend(planner_tool_events(entry, self.session_id))
        if not self._skipping:
            self._pending.extend(remainder)
            if len(self._pending) > MAX_CLASSIFIED_LINE_BYTES:
                self._pending.clear()
                self._skipping = True
        return tuple(emitted)


@dataclass
class _WatchedSession:
    tail: AntigravityTranscriptTail | None = None
    locate_attempts: int = 0
    title: str = ""
    summary_signature: tuple | None = None
    summary_title: str = ""
    is_subagent: bool = False
    subagent_reported: bool = False


def _summary_db_signature(config_dir, transcript_path):
    entries = []
    for db_path in _summary_db_candidates(config_dir, transcript_path):
        for candidate in (db_path, Path(f"{db_path}-wal")):
            try:
                stat = candidate.stat()
            except OSError:
                continue
            entries.append((str(candidate), stat.st_mtime_ns, stat.st_size))
    return tuple(entries)


class AntigravityTranscriptMonitor(QObject):
    """Emit display titles and tool wait events for active Antigravity turns."""

    payload_detected = Signal(dict)
    title_detected = Signal(str, str)

    def __init__(
        self,
        config_dir=None,
        parent=None,
        poll_interval_ms=POLL_INTERVAL_MS,
    ):
        super().__init__(parent)
        self.config_dir = Path(config_dir) if config_dir else gemini_config_dir()
        self._sessions: dict[str, _WatchedSession] = {}
        self.detected_count = 0
        self.timer = QTimer(self)
        self.timer.setInterval(max(100, int(poll_interval_ms)))
        self.timer.timeout.connect(self.poll)

    @property
    def watched_sessions(self):
        return tuple(self._sessions)

    def observe(self, payload):
        if not isinstance(payload, dict) or payload.get("source") != "antigravity":
            return
        if payload.get("agent_scope") in {"subagent", "internal"}:
            raw_id = payload.get("session_id")
            if isinstance(raw_id, str) and self._sessions.pop(raw_id, None) is not None:
                self._update_timer()
            return
        session_id = payload.get("parent_session_id") or payload.get("session_id")
        if not isinstance(session_id, str) or not _SESSION_ID.match(session_id):
            return
        event = payload.get("event")
        main = not payload.get("parent_session_id")
        if main and event in _TURN_END_EVENTS:
            # Scan one final time for the title before dropping the watch.
            watched = self._sessions.pop(session_id, None)
            if watched is not None:
                self._poll_once(session_id, watched)
        elif event in _TURN_EVENTS:
            watched = self._sessions.setdefault(session_id, _WatchedSession())
            self._poll_once(session_id, watched)
        self._update_timer()

    def poll(self):
        for session_id, watched in tuple(self._sessions.items()):
            self._poll_once(session_id, watched)
        self._update_timer()

    def _poll_once(self, session_id, watched):
        try:
            if watched.tail is None:
                path = locate_transcript(session_id, self.config_dir)
                if path is not None:
                    watched.tail = AntigravityTranscriptTail(path, session_id)
                else:
                    watched.locate_attempts += 1
            events = watched.tail.read_events() if watched.tail is not None else ()
        except OSError:
            watched.tail = None
            return
        transcript_path = watched.tail.path if watched.tail is not None else None
        signature = _summary_db_signature(self.config_dir, transcript_path)
        if signature != watched.summary_signature:
            watched.summary_signature = signature
            parent_id, nesting_depth = summary_scope(
                session_id, self.config_dir, transcript_path
            )
            if parent_id or nesting_depth > 0:
                watched.is_subagent = True
                if not watched.subagent_reported:
                    watched.subagent_reported = True
                    event_payload: dict[str, object] = {
                        "source": "antigravity",
                        "event": "heartbeat",
                        "session_id": session_id,
                        "agent_scope": "subagent",
                        "collected_at": time.time(),
                    }
                    if (
                        parent_id
                        and _valid_session_id(parent_id)
                        and parent_id != session_id
                    ):
                        event_payload["parent_session_id"] = parent_id
                    self.detected_count += 1
                    self.payload_detected.emit(event_payload)
            if not watched.is_subagent:
                watched.summary_title = summary_title(
                    session_id, self.config_dir, transcript_path
                )
        if not watched.is_subagent:
            title = watched.summary_title
            if not title and watched.tail is not None:
                title = watched.tail.title
            if title and title != watched.title:
                watched.title = title
                self.title_detected.emit(session_id, watched.title)
        if watched.tail is None and watched.locate_attempts >= MAX_LOCATE_ATTEMPTS:
            self._sessions.pop(session_id, None)
        if not watched.is_subagent:
            for event in events:
                self.detected_count += 1
                self.payload_detected.emit(event)

    def close(self):
        self.timer.stop()
        self._sessions.clear()

    def _update_timer(self):
        if self._sessions and not self.timer.isActive():
            self.timer.start()
        elif not self._sessions and self.timer.isActive():
            self.timer.stop()
