"""Project cards derived from turn-aware events; never persisted."""

from __future__ import annotations

from watched_kettle.localization import t
from watched_kettle.localization.collections import MessageId, MessageMapping

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime
import ntpath
import time
import math
from typing import Literal
import unicodedata

from PySide6.QtCore import QObject, Signal

from watched_kettle.activity_diagnostics import (
    DiagnosticRecorder,
    diagnostic_guard,
    diagnostic_ref,
    diagnostic_thread_ref,
)

from watched_kettle.state.agent_scope import normalize_agent_scope
from watched_kettle.state.events import approval_actor, build_decision
from watched_kettle.state.session_manager import DEFAULT_INACTIVITY_LIMITS
from watched_kettle.state.codex_activity import (
    CodexActivityObservation,
    CodexLiveToolStart,
    CodexTurnOutcome,
    CodexTurnTarget,
)
from watched_kettle.state.event_names import limit_resume_at, outcome_reason


PRIORITY = {
    "permission": 2,
    "waiting": 4,
    "failed": 3,
    "running": 2,
    "review": 2,
    "done": 1,
    "cancelled": 1,
    "ended": 1,
}
# Presentation order must not change parent/child activity aggregation.
ROW_PRIORITY = {
    "ended": 2,
    "permission": 1,
    "done": 4,
    "waiting": 3,
    "failed": 3,
    "cancelled": 2,
    "running": 1,
    "review": 1,
}
RUNNING_STALE_SECONDS = 60
TOOL_STALE_SECONDS = 180
# An uncertain row with no word from its source this long is dropped instead
# of waiting for the conversation's next turn.
UNCERTAIN_LIMIT_SECONDS = 15 * 60
COMPACTION_GRACE_SECONDS = 600
COMPLETION_RETENTION_SECONDS = 300
MAX_UNCONFIRMED_COMPLETIONS = 4096
# The missing-ID slot cannot collide with any explicit sanitized request ID.
_UNIDENTIFIED_REQUEST_ID = ""
# Recent events that ask the user to look are kept apart from progress, so a
# burst of running/review changes cannot push a failure or a request out.
ATTENTION_STATES = frozenset({"permission", "waiting", "failed"})
RECENT_PROGRESS_LIMIT = 20
RECENT_ATTENTION_LIMIT = 50
# Claude Code and Antigravity sessions share this service with Codex threads.
# The prefix keeps their keys apart and tells navigation which launcher to use.
CLAUDE_CODE_THREAD_PREFIX = "claude_code:"
ANTIGRAVITY_THREAD_PREFIX = "antigravity:"
DEFAULT_TITLES = MessageMapping(
    {
        "codex": MessageId("message.0467"),
        "claude_code": MessageId("message.0025"),
        "antigravity": MessageId("antigravity.default_title"),
    }
)
DEFAULT_PROJECT_LABELS = MessageMapping(
    {
        "codex": MessageId("message.0441"),
        "claude_code": MessageId("message.0026"),
        "antigravity": MessageId("antigravity.default_project"),
    }
)
LABELS = MessageMapping(
    {
        "ended": MessageId("message.0468"),
        "permission": MessageId("message.0469"),
        "waiting": MessageId("status.attention"),
        "failed": MessageId("message.0284"),
        "running": MessageId("message.0257"),
        "review": MessageId("message.0273"),
        "done": MessageId("message.0319"),
        "cancelled": MessageId("message.0320"),
    }
)
# Claude Code waits only on permission dialogs. Approving one sends no hook
# until the tool ends, so the label must stay true after approval.
SOURCE_STATE_LABELS = MessageMapping(
    {("claude_code", "waiting"): MessageId("message.0470")}
)


def state_label(state, source="codex"):
    """The user-facing name of an activity state for one agent source."""
    return SOURCE_STATE_LABELS.get((source, state)) or LABELS.get(state, state)


def is_compaction(payload):
    return (
        payload.get("source") in {"codex", "claude_code"}
        and payload.get("event") == "review"
        and payload.get("compaction_phase") in ("start", "end")
    )


def safe_label(value, fallback):
    text = " ".join(str(value or "").split())
    return text[:64] if text and not any(c in text for c in ("/", "\\")) else fallback


def thread_source(thread_id):
    """Return the agent source that owns a conversation key."""
    text = str(thread_id or "")
    if text.startswith(CLAUDE_CODE_THREAD_PREFIX):
        return "claude_code"
    if text.startswith(ANTIGRAVITY_THREAD_PREFIX):
        return "antigravity"
    return "codex"


def conversation_title(value):
    if not isinstance(value, str):
        return ""
    text = " ".join(
        "".join(
            " " if unicodedata.category(c).startswith("C") else c for c in value
        ).split()
    )
    return text


@dataclass(frozen=True)
class ThreadMetadata:
    thread_id: str
    project_id: str | None = None
    project_label: str = ""
    cwd: str = ""
    title: str = ""
    parent_thread_id: str = ""
    source: str = "codex"
    agent_scope: str = "unknown"

    @property
    def project_key(self):
        if self.project_id is None:
            return "thread:" + self.thread_id
        # Codex keys stay unchanged; other sources never share a Codex card.
        prefix = "" if self.source == "codex" else self.source + ":"
        if self.project_id:
            return "project:" + prefix + self.project_id
        return "unassigned:" + self.source

    @property
    def card_kind(self) -> Literal["project", "unassigned", "unknown"]:
        if self.project_id is None:
            return "unknown"
        return "project" if self.project_id else "unassigned"

    @property
    def label(self):
        if self.project_id == "":
            return t("message.0471")
        folder = ntpath.basename(ntpath.normpath(self.cwd)) if self.cwd else ""
        return safe_label(
            self.project_label or folder,
            DEFAULT_PROJECT_LABELS.get(self.source, t("message.0441")),
        )


@dataclass
class Activity:
    thread_id: str
    turn_id: str = ""
    state: str = "running"
    order: int = 0
    expires: float = 0
    waits: set[str] = field(default_factory=set)
    question_waits: set[str] = field(default_factory=set)
    permissions: set[str] = field(default_factory=set)
    permission_actors: dict[str, str] = field(default_factory=dict)
    active_tools: set[str] = field(default_factory=set)
    subagent_waits: set[str] = field(default_factory=set)
    time_waits: set[str] = field(default_factory=set)
    last_seen_at: float = 0
    scope: str = "main"
    started_at: float = 0
    state_changed_at: float = 0
    uncertain: bool = False
    started_wall_at: float = 0
    compaction_since: float | None = None
    compaction_turn_id: str = ""
    compaction_last_stamp: float = 0
    source: str = "codex"
    unidentified_permission_at: float | None = None
    # Claude Code background tasks still running when the turn completed.
    background_count: int = 0
    revision: int = 0
    last_confirmed_at: float = 0
    outcome_reason: str = "unknown"
    terminal_at: float | None = None
    recovered: bool = False
    hidden_uncertain: bool = False
    suppressed_by_parent: bool = False
    planning: bool = False
    mode_stamp: float = 0
    usage_resumes_at: float = 0


@dataclass(frozen=True)
class StoredTurnClosure:
    activity: Activity | None
    closed_at: float
    generation: int
    known_calls: frozenset[str]


@dataclass(frozen=True)
class ConversationRow:
    thread_id: str
    title: str
    state: str
    order: int
    sort_at: float = 0
    completion_id: str = ""
    highlighted: bool = False
    highlight_until: float = 0
    uncertain: bool = False
    compacting: bool = False
    source: str = "codex"
    background_count: int = 0
    last_confirmed_at: float = 0
    dismiss_id: str = ""
    outcome_reason: str = "unknown"
    subagent_waiting: bool = False
    time_waiting: bool = False
    planning: bool = False
    usage_resumes_at: float = 0


FAILURE_LABELS = MessageMapping(
    {
        "usage_limit": MessageId("status.usage_limit"),
        "rate_limit": MessageId("message.0473"),
        "budget_limit": MessageId("message.0474"),
        "context_limit": MessageId("message.0475"),
        "provider_error": MessageId("message.1277"),
    }
)
FAILURE_TOOLTIPS = MessageMapping(
    {
        "usage_limit": MessageId("message.1279"),
        "rate_limit": MessageId("message.1281"),
        "budget_limit": MessageId("message.1282"),
        "context_limit": MessageId("message.1283"),
        "provider_error": MessageId("message.1284"),
    }
)


def resume_time_text(at, now=None):
    """Local resume time: "15:20" today, "10/23 15:20" on another day; "" if invalid."""
    try:
        moment = datetime.fromtimestamp(at).astimezone()
    except ValueError, OSError, OverflowError:
        return ""
    today = (now or datetime.now().astimezone()).date()
    clock = moment.strftime("%H:%M")
    if moment.date() == today:
        return clock
    return f"{moment.month}/{moment.day} {clock}"


def _resume_text(row):
    resumes = limit_resume_at(getattr(row, "usage_resumes_at", 0))
    return resume_time_text(resumes) if resumes else ""


def _working(row):
    return row.state in {"running", "review"}


def row_status_label(row):
    """One status label for the bubble and tray; no lifecycle inference."""
    if getattr(row, "uncertain", False):
        return t("message.0295")
    if getattr(row, "compacting", False):
        return t("message.0296")
    if getattr(row, "subagent_waiting", False) and _working(row):
        return t("status.subagent_wait")
    if getattr(row, "time_waiting", False) and _working(row):
        return t("status.time_wait")
    if getattr(row, "planning", False) and _working(row):
        return t("status.planning")
    if (
        getattr(row, "source", "codex") in {"codex", "antigravity"}
        and row.state == "failed"
    ):
        reason = getattr(row, "outcome_reason", "unknown")
        if reason == "usage_limit" and (clock := _resume_text(row)):
            return t("status.usage_limit_resume", time=clock)
        return FAILURE_LABELS.get(reason) or LABELS["failed"]
    count = getattr(row, "background_count", 0)
    if row.state == "done" and count:
        return LABELS["done"] + " · " + t("message.0300", value0=count)
    return state_label(row.state, getattr(row, "source", "codex"))


def row_status_tooltip(row):
    """Explain a failure reason, a wait or background work; "" if none."""
    if row.state == "done" and getattr(row, "background_count", 0):
        return t("message.0297")
    if getattr(row, "source", "codex") not in {"codex", "antigravity"}:
        return ""
    if row.state == "failed":
        reason = getattr(row, "outcome_reason", "unknown")
        if reason == "usage_limit" and (clock := _resume_text(row)):
            return t("message.1280", value0=clock)
        return FAILURE_TOOLTIPS.get(reason) or ""
    if getattr(row, "subagent_waiting", False) and _working(row):
        return t("message.1286")
    if getattr(row, "time_waiting", False) and _working(row):
        return t("message.1288")
    return ""


@dataclass(frozen=True)
class ProjectCard:
    key: str
    label: str
    rows: tuple[ConversationRow, ...]
    order: int
    kind: Literal["project", "unassigned", "unknown"] = "project"
    source: str = "codex"

    @property
    def running(self):
        return sum(
            row.state in {"running", "review"} and not row.uncertain
            for row in self.rows
        )

    @property
    def working(self):
        """Widget work includes neutral approval processing, without double labels."""
        return sum(
            row.state in {"running", "review", "permission"} and not row.uncertain
            for row in self.rows
        )

    @property
    def uncertain(self):
        return sum(row.uncertain for row in self.rows)

    @property
    def waiting(self):
        return sum(row.state == "waiting" for row in self.rows)

    @property
    def done(self):
        return sum(row.state == "done" for row in self.rows)

    @property
    def summary(self):
        return " · ".join(text for _, text in self.summary_parts)

    @property
    def summary_parts(self):
        return tuple(
            (kind, t("message.0476", value0=label, value1=count))
            for kind, label, count in (
                ("done", t("message.0319"), self.done),
                ("waiting", state_label("waiting", self.source), self.waiting),
                (
                    "permission",
                    t("message.0469"),
                    sum(
                        row.state == "permission" and not row.uncertain
                        for row in self.rows
                    ),
                ),
                ("running", t("message.0257"), self.running),
                (
                    "usage_limit",
                    t("status.usage_limit"),
                    sum(
                        row.state == "failed" and row.outcome_reason == "usage_limit"
                        for row in self.rows
                    ),
                ),
                ("uncertain", t("message.0295"), self.uncertain),
            )
            if count > 0
        )


@dataclass(frozen=True)
class ActivityRecord:
    thread_id: str
    state: str
    occurred_at: float


@dataclass(frozen=True)
class CompletionRecord:
    record_id: str
    thread_id: str
    turn_id: str
    occurred_at: float
    highlight_until: float
    expires_at: float
    dismissed: bool = False
    completed_at: float = 0
    activity_version: int = 0
    background_count: int = 0


def trace_ref(value):
    """Short one-way reference so traces never carry raw identifiers."""
    return diagnostic_ref(value)


class ProjectActivityService(QObject):
    changed = Signal()
    metadata_requested = Signal(str)
    # Optional ``trace(event, **fields)`` set by the composition root when
    # WATCHED_KETTLE_TRACE_ACTIVITY is on. Fields are hashes and enums only.
    trace = None

    def __init__(
        self,
        parent=None,
        now=None,
        duration=8,
        running_stale_seconds=RUNNING_STALE_SECONDS,
        tool_stale_seconds=TOOL_STALE_SECONDS,
        wall_now=None,
    ):
        super().__init__(parent)
        self.now = now or time.monotonic
        self.wall_now = wall_now or time.time
        self.duration = duration
        self.completion_duration = 15
        self.completions: tuple[CompletionRecord, ...] = ()
        self.pending_completions: dict[str, CompletionRecord] = {}
        self._unconfirmed_completions: OrderedDict[str, CompletionRecord] = (
            OrderedDict()
        )
        self._completion_sequence = 0
        self._completion_phase: tuple[tuple[str, bool], ...] = ()
        self.running_stale_seconds = max(1, float(running_stale_seconds))
        self.tool_stale_seconds = max(
            self.running_stale_seconds, float(tool_stale_seconds)
        )
        self.uncertain_limit_seconds = UNCERTAIN_LIMIT_SECONDS
        self.generation = 0
        self.activity_diagnostics = DiagnosticRecorder()
        self.activities: dict[str, Activity] = {}
        self.metadata: dict[str, ThreadMetadata] = {}
        self.recent: tuple[ActivityRecord, ...] = ()
        self._seen: OrderedDict[tuple, float] = OrderedDict()
        self._retired: OrderedDict[tuple, None] = OrderedDict()
        self._stored_closures: OrderedDict[tuple[str, str], StoredTurnClosure] = (
            OrderedDict()
        )
        self._sequence = 0
        self._revision = 0
        self._project_order: dict[str, int] = {}
        self.stale_expired_count = 0
        self.uncertain_recovered_count = 0
        self._first_display: dict[str, float] = {}
        self._confirmed_scopes: dict[str, str] = {}
        self._unverified_threads: OrderedDict[str, None] = OrderedDict()
        self._collection_started_at = self.wall_now()
        self._closed_threads: OrderedDict[str, float] = OrderedDict()
        self._blocked_parents: OrderedDict[str, str] = OrderedDict()
        self._blocked_children: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._tool_turns: OrderedDict[tuple[str, str], str] = OrderedDict()
        self.rejected_events: dict[str, int] = {}
        self.latency: OrderedDict[str, dict] = OrderedDict()
        self._recovery_deadlines: dict[str, float] = {}
        # Sources without a heartbeat release rows after the same silence as
        # the pet instead of showing "상태 확인 중" (InactivityLimit, ms).
        self.inactivity_limits = dict(DEFAULT_INACTIVITY_LIMITS)
        # Claude Code session titles read from transcripts; memory only.
        self._claude_code_titles: OrderedDict[str, str] = OrderedDict()
        # Where each Claude Code session runs (vscode-panel, vscode-terminal,
        # terminal); decides how its row opens. Memory only.
        self._claude_code_clients: OrderedDict[str, str] = OrderedDict()

    def set_claude_code_title(self, session_id, title):
        """Show a Claude Code session's title; never logged or persisted."""
        self._set_local_title(
            CLAUDE_CODE_THREAD_PREFIX, "claude_code", session_id, title
        )

    def set_antigravity_title(self, session_id, title):
        """Show an Antigravity session's title; never logged or persisted."""
        self._set_local_title(
            ANTIGRAVITY_THREAD_PREFIX, "antigravity", session_id, title
        )

    def _set_local_title(self, prefix, source, session_id, title):
        thread = prefix + str(session_id or "")
        title = conversation_title(title)
        self._claude_code_titles[thread] = title
        self._claude_code_titles.move_to_end(thread)
        while len(self._claude_code_titles) > 512:
            self._claude_code_titles.popitem(last=False)
        old = self.metadata.get(thread)
        if old is not None and old.source == source and old.title != title:
            self.metadata[thread] = replace(old, title=title)
            self._diagnose_current(thread, "title_updated")
            self.changed.emit()

    def claude_code_client(self, thread_id):
        """Where a Claude Code or Antigravity session runs, or "" when unknown."""
        return self._claude_code_clients.get(str(thread_id or ""), "")

    def set_inactivity_limit(self, source, limit):
        """Replace one source's silence limit; None restores stale marking."""
        if limit is None:
            self.inactivity_limits.pop(source, None)
        else:
            self.inactivity_limits[source] = limit

    def mark_latency(self, thread, stage, at=None):
        now = self.now()
        for key, previous in tuple(self.latency.items()):
            if now - previous["detected"] >= 600:
                del self.latency[key]
        trace = self.latency.get(thread)
        if stage == "detected":
            trace = {"detected": now}
            self.latency[thread] = trace
            self.latency.move_to_end(thread)
        if trace is not None:
            trace.setdefault(stage, now if at is None else at)
        while len(self.latency) > 512:
            self.latency.popitem(last=False)

    def restore_activity(self, snapshot):
        """Restore evidence without replaying lifecycle effects or history."""
        thread = snapshot.thread_id
        if (
            thread in self.activities
            or thread in self._closed_threads
            or (thread, snapshot.turn_id) in self._retired
            or snapshot.observed_at < self._collection_started_at
            or not 0 <= self.wall_now() - snapshot.last_activity_at <= 600
        ):
            return
        self._sequence += 1
        at = self.now()
        self.activities[thread] = Activity(
            thread,
            snapshot.turn_id,
            order=self._sequence,
            active_tools=set(snapshot.active_tools),
            last_seen_at=at,
            scope=snapshot.scope,
            started_at=at,
            state_changed_at=at,
            uncertain=True,
            started_wall_at=snapshot.started_at,
            last_confirmed_at=snapshot.last_activity_at,
            recovered=True,
        )
        self._revise(self.activities[thread])
        self.metadata.setdefault(
            thread, ThreadMetadata(thread, parent_thread_id=snapshot.parent_thread_id)
        )
        self._confirmed_scopes[thread] = snapshot.scope
        self._recovery_deadlines[thread] = at + 60
        self._trace(
            "activity_restored",
            source=thread_source(thread),
            thread_ref=trace_ref(thread),
            turn_ref=trace_ref(snapshot.turn_id),
            parent_ref=trace_ref(snapshot.parent_thread_id),
            scope=snapshot.scope,
        )
        for call in snapshot.active_tools:
            self._tool_turns[(thread, call)] = snapshot.turn_id
        self.mark_latency(thread, "detected")
        self.mark_latency(thread, "restored")
        self._diagnose_current(thread, "restore")
        self._bound_unverified(thread)
        self.changed.emit()

    def reset(self, source="codex"):
        """Forget one agent's work: a Codex account change, or a tool switched off.

        Claude Code sessions are not tied to the Codex account, and the Codex
        account generation moves only when Codex state is forgotten.
        """

        def kept(thread):
            return thread_source(thread) != source

        for thread in set(self.activities) | set(self.pending_completions):
            if not kept(thread):
                self._diagnose_reset(thread)

        def keep_keys(mapping, key=lambda item: item):
            for item in tuple(mapping):
                if not kept(key(item)):
                    del mapping[item]

        keep_keys(self.latency)
        if source == "codex":
            # Log recovery belongs to Codex sessions only.
            self._recovery_deadlines.clear()
            self._collection_started_at = self.wall_now()
        keep_keys(self._closed_threads)
        keep_keys(self._blocked_parents)
        keep_keys(self._blocked_children, lambda item: item[0])
        keep_keys(self._tool_turns, lambda item: item[0])
        keep_keys(self._first_display)
        keep_keys(self._confirmed_scopes)
        keep_keys(self._unverified_threads)
        if source == "codex":
            self.generation += 1
        keep_keys(self.activities)
        keep_keys(self.metadata)
        self.recent = tuple(r for r in self.recent if kept(r.thread_id))
        self.completions = tuple(r for r in self.completions if kept(r.thread_id))
        keep_keys(self.pending_completions)
        keep_keys(self._unconfirmed_completions)
        self._completion_phase = ()
        keep_keys(self._seen, lambda item: item[0])
        keep_keys(self._retired, lambda item: item[0])
        keep_keys(self._stored_closures, lambda item: item[0])
        non_codex_prefixes = {
            "claude_code": ("project:claude_code:", "unassigned:claude_code"),
            "antigravity": ("project:antigravity:", "unassigned:antigravity"),
        }
        all_non_codex = (
            *non_codex_prefixes["claude_code"],
            *non_codex_prefixes["antigravity"],
        )
        for key in tuple(self._project_order):
            if source in non_codex_prefixes:
                if key.startswith(non_codex_prefixes[source]):
                    del self._project_order[key]
            elif not key.startswith(all_non_codex):
                del self._project_order[key]
        self.changed.emit()

    @diagnostic_guard
    def _diagnose_reset(self, thread):
        self.activity_diagnostics.emit(
            "activity_reset",
            **self.diagnostic_summary(thread),
            reason="account_reset",
        )
        self.activity_diagnostics.forget("activity_changed", trace_ref(thread))

    @diagnostic_guard
    def _diagnose_completion_removed(self, thread, record, reason):
        self.activity_diagnostics.emit(
            "completion_removed",
            thread_ref=trace_ref(thread),
            turn_ref=trace_ref(record.turn_id),
            source=thread_source(thread),
            reason=reason,
            generation=self.generation,
        )

    def set_metadata(self, metadata, generation):
        if generation != self.generation:
            return
        old = self.metadata.get(metadata.thread_id)
        if old:
            metadata = replace(
                metadata,
                title=old.title if not metadata.title else metadata.title,
                project_id=old.project_id
                if metadata.project_id is None
                else metadata.project_id,
                project_label=metadata.project_label or old.project_label,
                cwd=metadata.cwd or old.cwd,
            )
        if old and not metadata.parent_thread_id:
            metadata = replace(metadata, parent_thread_id=old.parent_thread_id)
        self.metadata[metadata.thread_id] = metadata
        if metadata.project_id is not None and bool(metadata.title):
            self.mark_latency(metadata.thread_id, "named")
        activity = self.activities.get(metadata.thread_id)
        candidate = self._unconfirmed_completions.get(metadata.thread_id)
        if candidate and activity and candidate.activity_version != activity.revision:
            self._unconfirmed_completions.pop(metadata.thread_id)
        scope_changed = self._confirm_scope(metadata.thread_id, metadata.agent_scope)
        self._resolve_unconfirmed_completion(metadata.thread_id)
        if metadata.parent_thread_id and metadata.parent_thread_id not in self.metadata:
            self.metadata_requested.emit(metadata.parent_thread_id)
        if old != metadata or scope_changed:
            self._trace(
                "metadata_applied",
                source=thread_source(metadata.thread_id),
                thread_ref=trace_ref(metadata.thread_id),
                parent_ref=trace_ref(metadata.parent_thread_id),
                state=metadata.card_kind,
                result="named" if bool(metadata.title) else "unnamed",
                scope=activity.scope if activity is not None else "",
            )
            self._diagnose_current(metadata.thread_id, "metadata_applied")
            self.changed.emit()

    def effective_scope(self, thread, incoming="unknown"):
        """Identity evidence is independent of names and project assignment."""
        known = self._confirmed_scopes.get(thread, "unknown")
        incoming = normalize_agent_scope(incoming)
        metadata = self.metadata.get(thread)
        if "internal" in {known, incoming}:
            return "internal"
        if "subagent" in {known, incoming} or (metadata and metadata.parent_thread_id):
            return "subagent"
        if thread_source(thread) != "codex":
            return "main"
        return "main" if "main" in {known, incoming} else "unknown"

    def _confirm_scope(self, thread, incoming):
        scope = self.effective_scope(thread, incoming)
        previous = self._confirmed_scopes.get(thread, "unknown")
        item = self.activities.get(thread)
        changed = previous != scope or bool(item and item.scope != scope)
        if scope != "unknown":
            self._confirmed_scopes[thread] = scope
            self._unverified_threads.pop(thread, None)
        if item is not None and item.scope != scope:
            item.scope = scope
            self._revise(item)
        if (
            item is not None
            and item.source == "codex"
            and scope == "main"
            and item.expires
            and (
                item.state == "cancelled"
                or (item.state == "failed" and item.outcome_reason == "usage_limit")
            )
        ):
            self._block_parent_result(item)
        if scope in {"internal", "subagent"}:
            self._unconfirmed_completions.pop(thread, None)
            self.pending_completions.pop(thread, None)
            self.completions = tuple(
                r for r in self.completions if r.thread_id != thread
            )
            self.recent = tuple(r for r in self.recent if r.thread_id != thread)
        if changed:
            self._trace(
                "conversation_classified",
                source=thread_source(thread),
                thread_ref=trace_ref(thread),
                scope=scope,
                reason="identity_pending"
                if scope == "unknown"
                else "identity_evidence",
            )
        return changed

    @property
    def unconfirmed_completion_threads(self):
        return tuple(
            thread
            for thread, record in self._unconfirmed_completions.items()
            if record.expires_at > self.now()
        )

    def _resolve_unconfirmed_completion(self, thread):
        record = self._unconfirmed_completions.get(thread)
        if record is None or self.effective_scope(thread) != "main":
            return
        self._unconfirmed_completions.pop(thread)
        item = self.activities.get(thread)
        if record.expires_at <= self.now() or (item and item.state != "done"):
            return
        # New activity invalidates the candidate before any scope promotion.
        self._publish_completion(record)
        self._remember(ActivityRecord(thread, "done", record.occurred_at))
        self._trace(
            "completion_confirmed",
            source=thread_source(thread),
            thread_ref=trace_ref(thread),
            scope="main",
        )

    def _remember(self, record):
        kept, counts = [], {True: 0, False: 0}
        for item in reversed((*self.recent, record)):
            attention = item.state in ATTENTION_STATES
            limit = RECENT_ATTENTION_LIMIT if attention else RECENT_PROGRESS_LIMIT
            if counts[attention] < limit:
                counts[attention] += 1
                kept.append(item)
        self.recent = tuple(reversed(kept))

    def _defer_completion(self, record):
        self._unconfirmed_completions[record.thread_id] = record
        self._trace(
            "completion_deferred",
            source=thread_source(record.thread_id),
            thread_ref=trace_ref(record.thread_id),
            scope="unknown",
        )

    def _bound_unverified(self, thread):
        if self.effective_scope(thread) != "unknown":
            return
        self._unverified_threads[thread] = None
        self._unverified_threads.move_to_end(thread)
        while len(self._unverified_threads) > MAX_UNCONFIRMED_COMPLETIONS:
            oldest, _ = self._unverified_threads.popitem(last=False)
            self._remember_closed(oldest)
            self.activities.pop(oldest, None)
            self._recovery_deadlines.pop(oldest, None)
            self._confirmed_scopes.pop(oldest, None)
            self._unconfirmed_completions.pop(oldest, None)
            self.metadata.pop(oldest, None)
            self._first_display.pop(oldest, None)
            self.latency.pop(oldest, None)
            self._clear_tool_turns(oldest)
            self._trace(
                "conversation_discarded",
                source=thread_source(oldest),
                thread_ref=trace_ref(oldest),
                reason="unverified_limit",
            )

    def set_project_relation(self, thread_id, project_id, label, generation):
        if generation != self.generation or project_id is None:
            return
        old = self.metadata.get(thread_id, ThreadMetadata(thread_id))
        updated = replace(
            old, project_id=project_id, project_label=label or old.project_label
        )
        if updated != old:
            self.metadata[thread_id] = updated
            if updated.project_id is not None and bool(updated.title):
                self.mark_latency(thread_id, "named")
            self._diagnose_current(thread_id, "project_relation")
            self.changed.emit()

    def observe(self, payload):
        accepted = self._observe_traced(payload)
        self._diagnose_payload(payload)
        # Claude Code has a single hook channel whose pet states are verified
        # on their own. Its card never decides whether the pet sees an event,
        # except compaction: /compact between turns sends no Stop, so it may
        # only extend a turn the card has open.
        if isinstance(payload, dict) and payload.get("source") in {
            "claude_code",
            "antigravity",
        }:
            if not is_compaction(payload):
                return True
            prefix = (
                CLAUDE_CODE_THREAD_PREFIX
                if payload.get("source") == "claude_code"
                else ANTIGRAVITY_THREAD_PREFIX
            )
            thread = prefix + str(payload.get("session_id") or "")
            return accepted and thread in self.activities
        return accepted

    @diagnostic_guard
    def _diagnose_payload(self, payload):
        if isinstance(payload, dict):
            keyed = self._source_payload(payload)
            thread = str(keyed.get("thread_id") or keyed.get("session_id") or "")
            self._diagnose_current(thread, str(payload.get("event") or ""), payload)

    def _observe_traced(self, payload):
        if self.trace is None or not isinstance(payload, dict):
            return self._observe(payload)
        rejected = dict(self.rejected_events)
        accepted = self._observe(payload)
        self._diagnose_observed(payload, accepted, rejected)
        return accepted

    @diagnostic_guard
    def _diagnose_observed(self, payload, accepted, rejected):
        reason = next(
            (
                key
                for key, count in self.rejected_events.items()
                if count != rejected.get(key, 0)
            ),
            "",
        )
        keyed = self._source_payload(payload)
        thread = str(keyed.get("thread_id") or keyed.get("session_id") or "")
        activity = self.activities.get(thread)
        self._trace(
            "event_observed",
            source=str(payload.get("source") or ""),
            operation=str(payload.get("event") or ""),
            scope=str(payload.get("agent_scope") or ""),
            actor=str(payload.get("approval_actor") or ""),
            thread_ref=trace_ref(thread),
            turn_ref=trace_ref(payload.get("turn_id")),
            call_ref=trace_ref(payload.get("event_id")),
            parent_ref=diagnostic_thread_ref(
                payload.get("source"),
                payload.get("parent_thread_id") or payload.get("parent_session_id"),
            ),
            result="rejected" if reason else "accepted" if accepted else "ignored",
            reason=reason,
            state=activity.state if activity is not None else "none",
            uncertain=bool(activity and activity.uncertain),
        )

    @diagnostic_guard
    def _trace(self, event, **fields):
        if event != "event_observed":
            if event in {"activity_expired", "activity_inactive", "recovery_dropped"}:
                self.activity_diagnostics.forget(
                    "activity_changed", fields.get("thread_ref", "")
                )
            self.activity_diagnostics.emit(
                event,
                generation=self.generation,
                **fields,
            )
        if self.trace is not None:
            try:
                self.trace(event, **fields)
            except Exception:
                pass

    def diagnostic_summary(self, thread):
        """Read-only content-free snapshot, also used after failed navigation."""
        item = self.activities.get(thread)
        metadata = self.metadata.get(thread)
        completion = self.pending_completions.get(thread)
        return dict(
            thread_ref=trace_ref(thread),
            source=thread_source(thread),
            turn_ref=trace_ref(
                item.turn_id if item else completion.turn_id if completion else ""
            ),
            state=item.state if item else "none",
            scope=item.scope if item else "unknown",
            parent_ref=trace_ref(metadata.parent_thread_id) if metadata else "",
            project_ref=trace_ref(metadata.project_key) if metadata else "",
            project_known=bool(metadata and metadata.project_id is not None),
            title_present=bool(metadata and bool(metadata.title)),
            uncertain=bool(item and item.uncertain),
            compacting=bool(item and item.compaction_since is not None),
            active=bool(item and not item.expires),
            completed=bool(completion),
            generation=self.generation,
        )

    @diagnostic_guard
    def _diagnose_current(self, thread, operation, payload=None):
        recorder = self.activity_diagnostics
        if recorder.callback is None:
            return
        key = trace_ref(thread)
        if thread not in self.activities and thread not in self.metadata:
            if ("activity_changed", key) not in recorder.states:
                return
        fields = self.diagnostic_summary(thread)
        recorder.record(
            "activity_changed",
            key,
            compare=tuple(fields),
            operation=operation,
            call_ref=trace_ref((payload or {}).get("event_id")),
            **fields,
        )

    @staticmethod
    def _source_payload(payload):
        """Give Claude Code and Antigravity sessions keys that cannot collide with Codex."""
        source = payload.get("source")
        prefix = (
            CLAUDE_CODE_THREAD_PREFIX
            if source == "claude_code"
            else ANTIGRAVITY_THREAD_PREFIX
            if source == "antigravity"
            else ""
        )
        if not prefix:
            return payload
        payload = dict(payload)
        for key in ("session_id", "parent_session_id"):
            if payload.get(key):
                payload[key] = prefix + str(payload[key])
        return payload

    def _observe(self, payload):
        if not isinstance(payload, dict):
            return True
        payload = self._source_payload(payload)
        if payload.get("source") == "codex" and payload.get("event") == "turn_mode":
            return self._observe_turn_mode(payload)
        if is_compaction(payload):
            return self._observe_compaction(payload)
        if (
            payload.get("source") in {"codex", "antigravity"}
            and payload.get("event") == "heartbeat"
        ):
            return self._observe_heartbeat(payload)
        decision = build_decision(payload)
        if decision is None or decision.source not in {
            "codex",
            "claude_code",
            "antigravity",
        }:
            return True
        thread = str(payload.get("thread_id") or payload.get("session_id") or "default")
        turn = str(payload.get("turn_id") or "")
        parent = str(
            payload.get("parent_thread_id") or payload.get("parent_session_id") or ""
        )
        if parent == thread:
            parent = ""
        incoming_scope = (
            "subagent"
            if parent and decision.agent_scope != "internal"
            else decision.agent_scope
        )
        decision = replace(
            decision, agent_scope=self.effective_scope(thread, incoming_scope)
        )
        event = decision.event
        current = self.activities.get(thread)
        if self._blocked_child(thread, turn, parent):
            return self._reject_event("blocked_parent_result")
        stamp = self._valid_stamp(payload.get("collected_at"))
        starts = event in {"prompt", "task_start"}
        active = current is not None and not current.expires
        if thread == "default" or not thread:
            return self._reject_event("missing_identity")
        if event in {"question_wait", "question_resolved"} and not decision.event_id:
            return self._reject_event("missing_question_id")
        if stamp and stamp < self._collection_started_at:
            return self._reject_event("old_collection")
        if (
            decision.source == "codex"
            and current is not None
            and current.state == "ended"
            and turn
            and turn == current.turn_id
            and decision.terminal
            and event != "ended"
        ):
            self._enrich_ended(
                current, event, {**payload, "agent_scope": decision.agent_scope}
            )
            return False
        unconfirmed = self._unconfirmed_completions.get(thread)
        if (
            unconfirmed is not None
            and turn
            and unconfirmed.turn_id == turn
            and decision.terminal
            and (
                decision.agent_scope != "unknown"
                or event != "done"
                or payload.get("parent_session_id")
                or payload.get("parent_thread_id")
            )
        ):
            self._unconfirmed_completions.pop(thread)
            parent = payload.get("parent_thread_id") or payload.get("parent_session_id")
            metadata = self.metadata.get(thread, ThreadMetadata(thread))
            if parent:
                metadata = replace(metadata, parent_thread_id=str(parent))
                self.metadata[thread] = metadata
            self._confirm_scope(thread, decision.agent_scope)
            if (
                event == "done"
                and decision.agent_scope == "main"
                and not active
                and not parent
                and not metadata.parent_thread_id
                and unconfirmed.expires_at > self.now()
            ):
                self._publish_completion(unconfirmed)
                self._remember(ActivityRecord(thread, "done", unconfirmed.occurred_at))
            self.changed.emit()
            # This enriches an ended turn's card only. Do not replay its pet
            # animation or pass a terminal event to a newer animation session.
            return False
        live_tool = self._live_tool_evidence(payload, thread, turn, event, stamp)
        resumed_stored = False
        closure = self._stored_closures.get((thread, turn))
        if (
            closure is not None
            and closure.activity is not None
            and live_tool is not None
            and closure.generation == self.generation
            and stamp > closure.closed_at
            and decision.event_id not in closure.known_calls
            and (current is None or current.turn_id == turn)
        ):
            current = closure.activity
            self.activities[thread] = current
            self._retired.pop((thread, turn), None)
            for identity in tuple(self._seen):
                if identity[:2] == (thread, turn) and identity[2] in {
                    "done",
                    "failed",
                    "cancelled",
                    "ended",
                    "session_end",
                    "idle",
                }:
                    del self._seen[identity]
            self._stored_closures[(thread, turn)] = replace(closure, activity=None)
            # Preserve other pending requests and their own return correlations.
            for call in (
                current.active_tools
                | current.waits
                | current.permissions
                | current.question_waits
            ):
                self._tool_turns[(thread, call)] = turn
            while len(self._tool_turns) > 4096:
                self._tool_turns.popitem(last=False)
            self._trace_stored_resolution(thread, turn, "live_tool_recovered")
            active = True
            resumed_stored = True
        if decision.terminal and turn:
            self._stored_closures.pop((thread, turn), None)
        if not active:
            if starts:
                if (
                    decision.source != "antigravity"
                    and not turn
                    and thread in self._closed_threads
                    and (not stamp or stamp <= self._closed_threads[thread])
                ):
                    return self._reject_event("closed_turn")
            elif event == "tool_start":
                if (
                    thread == "default"
                    or not thread
                    or not decision.event_id
                    or not stamp
                ):
                    return self._reject_event("missing_start")
                if thread in self._closed_threads and (
                    not turn or stamp <= self._closed_threads[thread]
                ):
                    return self._reject_event("closed_turn")
            else:
                return self._reject_event("missing_start")
        if current is not None and active and stamp and stamp < current.started_wall_at:
            return self._reject_event("old_turn_time")
        if (
            current is not None
            and active
            and current.turn_id
            and turn
            and current.turn_id != turn
            and not starts
            and decision.source == "claude_code"
            and decision.agent_scope == "main"
            and (thread, turn) not in self._retired
        ):
            # Claude Code reads a background task's result in a turn it starts
            # by itself, with a new prompt ID and no prompt hook. Its tools and
            # Stop belong to the open turn. A replaced turn is retired, so its
            # late events are still rejected below (BA-02).
            turn = current.turn_id
        if event in {"tool_end", "tool_failed", "permission_resolved"}:
            call = decision.event_id or _UNIDENTIFIED_REQUEST_ID
            if (
                current is None
                or not active
                or self._tool_turns.get((thread, call)) != current.turn_id
            ):
                return self._reject_event("unmatched_tool")
            if turn and turn != current.turn_id:
                return self._reject_event("closed_turn")
        if event == "question_resolved" and (
            current is None
            or not active
            or decision.event_id not in current.question_waits
            or (turn and turn != current.turn_id)
        ):
            return self._reject_event("unmatched_question")
        if starts and not active:
            current = None
        if turn and (thread, turn) in self._retired:
            return self._reject_event("closed_turn")
        if current and current.turn_id and turn and current.turn_id != turn:
            if not starts and not (event == "tool_start" and not active):
                return False
            self._retire(thread, current.turn_id)
            current = None
        # ID-less legacy hooks cannot end a newer, identified turn. JSONL supplies
        # the correlated terminal event; do not guess from arrival order.
        # Claude Code has no second channel, and SessionEnd or a transcript
        # cancellation carries no prompt ID, so its own session may end here.
        if (
            current
            and current.turn_id
            and not turn
            and decision.terminal
            and decision.source == "codex"
        ):
            return False
        if (
            current is not None
            and decision.source == "codex"
            and decision.terminal
            and (current.hidden_uncertain or current.suppressed_by_parent)
        ):
            self._drop_terminal_activity(current)
            return False
        if starts and active and current is not None:
            # A hook start followed by its identified log confirmation is one run.
            if not current.turn_id and turn:
                current.turn_id = turn
                self._forget_other_stored_closures(thread, turn)
                self._record_parent_link(thread, parent)
                self._confirm_scope(thread, decision.agent_scope)
                self._revise(current)
                for key in tuple(self._tool_turns):
                    if key[0] == thread and self._tool_turns[key] == "":
                        self._tool_turns[key] = turn
                self.changed.emit()
                return False
            if current.turn_id and (not turn or turn == current.turn_id):
                parent_changed = self._record_parent_link(thread, parent)
                scope_changed = self._confirm_scope(thread, decision.agent_scope)
                if parent_changed or scope_changed:
                    self.changed.emit()
                return False
        clears_unidentified = bool(
            current is not None
            and current.unidentified_permission_at is not None
            and live_tool is not None
            and stamp > current.unidentified_permission_at
        )
        tool_kind = payload.get("tool_kind")
        if decision.source not in {"codex", "antigravity"} or tool_kind not in (
            "subagent_wait",
            "time_wait",
        ):
            tool_kind = ""
        identity = (
            thread,
            turn or (current.turn_id if current else ""),
            event,
            decision.event_id,
            approval_actor(payload) if event == "permission" else "",
            tool_kind if event == "tool_start" else "",
        )
        at = self.now()
        self._first_display.setdefault(thread, at)
        previous = self._seen.get(identity)
        stable_event = (
            bool(decision.event_id)
            or decision.terminal
            or event in {"prompt", "task_start", "session_start"}
        )
        actor_changed = (
            event == "permission"
            and current is not None
            and decision.approval_actor != "unknown"
            and (decision.event_id or _UNIDENTIFIED_REQUEST_ID)
            in current.permission_actors
            and current.permission_actors.get(
                decision.event_id or _UNIDENTIFIED_REQUEST_ID
            )
            != decision.approval_actor
        )
        if (
            stable_event
            and not actor_changed
            and not clears_unidentified
            and previous is not None
            and (turn or at - previous < 2)
        ):
            return False
        self._seen[identity] = at
        while len(self._seen) > 4096:
            self._seen.popitem(last=False)
        if ((starts and turn) or resumed_stored) and thread in self._blocked_parents:
            self._block_descendants(thread)
            self._blocked_parents.pop(thread, None)
        if thread not in self.metadata or parent:
            old = self.metadata.get(thread, ThreadMetadata(thread))
            self.metadata[thread] = replace(
                old, parent_thread_id=parent or old.parent_thread_id
            )
        if decision.source in {"claude_code", "antigravity"}:
            # A subagent's card is its parent's; the parent may not have
            # reported yet when the app starts mid-session.
            for session_key in filter(None, (thread, parent)):
                self._remember_local_project(session_key, payload, decision.source)
                if payload.get("client"):
                    self._claude_code_clients[session_key] = str(payload["client"])
                    self._claude_code_clients.move_to_end(session_key)
            while len(self._claude_code_clients) > 512:
                self._claude_code_clients.popitem(last=False)
            # A parent reports nothing while its subagent works; the
            # subagent's events keep the parent's turn from going silent.
            parent_activity = self.activities.get(parent) if parent else None
            if parent_activity is not None and not parent_activity.expires:
                parent_activity.last_seen_at = at
        else:
            self.metadata_requested.emit(thread)
        if decision.terminal and event in {"idle", "session_end"}:
            self._remember_closed(thread)
            self.activities.pop(thread, None)
            self.changed.emit()
            return True
        if not decision.terminal and not decision.persistent_state:
            return True
        new_activity = current is None or bool(current.expires)
        if new_activity:
            self.mark_latency(thread, "detected")
        self._recovery_deadlines.pop(thread, None)
        if current is None:
            self._sequence += 1
            current = Activity(
                thread, order=self._sequence, last_seen_at=at, source=decision.source
            )
            self.activities[thread] = current
        old_state = current.state
        if new_activity:
            self._clear_tool_turns(thread)
            current.started_at = at
            stamp = payload.get("collected_at")
            current.started_wall_at = self._valid_stamp(stamp) or self.wall_now()
            current.state_changed_at = at
        current.last_seen_at = at
        current.last_confirmed_at = self.wall_now()
        current.recovered = False
        self._revise(current)
        if new_activity:
            self._forget_other_stored_closures(thread, current.turn_id)
        self._confirm_scope(thread, decision.agent_scope)
        resumes = (
            event
            in {
                "prompt",
                "task_start",
                "session_start",
                "tool_start",
                "tool_end",
                "tool_failed",
                "waiting",
                "question_wait",
                "question_resolved",
                "permission",
                "permission_resolved",
            }
            or decision.terminal
        )
        if resumes:
            current.compaction_since = None
            current.compaction_turn_id = ""
            current.hidden_uncertain = False
            current.suppressed_by_parent = False
        if current.uncertain and (resumes or current.compaction_since is None):
            self.uncertain_recovered_count += 1
            current.uncertain = False
        current.turn_id = turn or current.turn_id
        if event == "prompt":
            current.waits.clear()
            current.permissions.clear()
            current.permission_actors.clear()
            current.active_tools.clear()
            current.subagent_waits.clear()
            current.time_waits.clear()
            if decision.source == "antigravity":
                current.question_waits.clear()
        if (
            new_activity
            or resumed_stored
            or event in {"prompt", "task_start", "session_start"}
        ):
            previous_completion = self.pending_completions.get(thread)
            if previous_completion is not None:
                self._diagnose_completion_removed(
                    thread, previous_completion, "new_activity"
                )
            self.pending_completions.pop(thread, None)
            self._unconfirmed_completions.pop(thread, None)
            self.completions = tuple(
                replace(record, dismissed=True)
                if record.thread_id == thread
                else record
                for record in self.completions
            )
        if clears_unidentified:
            current.permissions.discard(_UNIDENTIFIED_REQUEST_ID)
            current.permission_actors.pop(_UNIDENTIFIED_REQUEST_ID, None)
            current.unidentified_permission_at = None
        if event == "permission":
            call = decision.event_id or _UNIDENTIFIED_REQUEST_ID
            current.waits.discard(call)
            current.permissions.discard(call)
            actor = approval_actor(payload)
            if actor == "unknown":
                actor = current.permission_actors.get(call, actor)
            current.permission_actors[call] = actor
            if actor == "user":
                current.waits.add(call)
            elif actor == "unknown":
                current.permissions.add(call)
            if not decision.event_id:
                current.unidentified_permission_at = (
                    stamp or self.wall_now() if actor == "unknown" else None
                )
        elif event == "permission_resolved":
            current.permission_actors.pop(
                decision.event_id or _UNIDENTIFIED_REQUEST_ID, None
            )
            current.waits.discard(decision.event_id or _UNIDENTIFIED_REQUEST_ID)
            current.permissions.discard(decision.event_id or _UNIDENTIFIED_REQUEST_ID)
        elif event == "waiting":
            current.waits.add(decision.event_id or _UNIDENTIFIED_REQUEST_ID)
        elif event == "question_wait":
            current.question_waits.add(decision.event_id)
        elif event == "question_resolved":
            self._tool_turns.pop((thread, decision.event_id), None)
            current.question_waits.discard(decision.event_id)
        elif event == "tool_start":
            current.active_tools.add(decision.event_id or _UNIDENTIFIED_REQUEST_ID)
            if (
                decision.source in {"codex", "antigravity"}
                and decision.event_id
                and tool_kind == "subagent_wait"
                and len(current.subagent_waits) < 4096
            ):
                current.subagent_waits.add(decision.event_id)
            elif (
                decision.source in {"codex", "antigravity"}
                and decision.event_id
                and tool_kind == "time_wait"
                and len(current.time_waits) < 4096
            ):
                current.time_waits.add(decision.event_id)
            current.waits.discard(_UNIDENTIFIED_REQUEST_ID)
        elif event in {"tool_end", "tool_failed"}:
            current.subagent_waits.discard(decision.event_id)
            current.time_waits.discard(decision.event_id)
            if decision.event_id not in current.question_waits:
                self._tool_turns.pop(
                    (thread, decision.event_id or _UNIDENTIFIED_REQUEST_ID), None
                )
            current.waits.discard(_UNIDENTIFIED_REQUEST_ID)
            current.waits.discard(decision.event_id)
            current.permissions.discard(decision.event_id or _UNIDENTIFIED_REQUEST_ID)
            current.active_tools.discard(_UNIDENTIFIED_REQUEST_ID)
            current.permission_actors.pop(
                decision.event_id or _UNIDENTIFIED_REQUEST_ID, None
            )
            if decision.event_id:
                current.active_tools.discard(decision.event_id)
        if decision.terminal:
            self._remember_closed(thread)
            current.state = (
                "failed"
                if event == "failed"
                else "cancelled"
                if event == "cancelled"
                else "ended"
                if event == "ended"
                else "done"
            )
            current.waits.clear()
            current.question_waits.clear()
            current.permissions.clear()
            current.permission_actors.clear()
            current.unidentified_permission_at = None
            current.active_tools.clear()
            current.subagent_waits.clear()
            current.time_waits.clear()
            current.background_count = (
                int(payload.get("background_count") or 0) if event == "done" else 0
            )
            current.expires = at + self.duration
            current.planning = False
            current.terminal_at = at
            if decision.source == "codex":
                current.outcome_reason = outcome_reason(payload.get("outcome_reason"))
                current.usage_resumes_at = (
                    limit_resume_at(payload.get("usage_resumes_at"))
                    if current.outcome_reason == "usage_limit"
                    else 0.0
                )
                self._suppress_stale_children(thread)
                if event == "cancelled":
                    self._block_parent_result(current)
                self._apply_usage_failure(current)
            elif decision.source == "antigravity":
                current.outcome_reason = outcome_reason(payload.get("outcome_reason"))
            if current.turn_id:
                self._retire(thread, current.turn_id)
            if (
                event == "done"
                and decision.agent_scope in {"main", "unknown"}
                and current.scope not in {"subagent", "internal"}
                and not parent
                and not self.metadata[thread].parent_thread_id
            ):
                self._completion_sequence += 1
                record = CompletionRecord(
                    f"completion:{self.generation}:{self._completion_sequence}",
                    thread,
                    current.turn_id,
                    time.time(),
                    at + self.completion_duration,
                    at + COMPLETION_RETENTION_SECONDS,
                    completed_at=at,
                    activity_version=current.revision,
                    background_count=current.background_count,
                )
                if current.scope == "main":
                    self._publish_completion(record)
                else:
                    self._defer_completion(record)
        else:
            current.state = (
                "waiting"
                if current.waits or current.question_waits
                else "permission"
                if current.permissions
                else "review"
                if event == "review"
                else decision.persistent_state or "running"
            )
            current.background_count = 0
            current.expires = 0
        if event in {"tool_start", "waiting", "question_wait", "permission"}:
            self._tool_turns[
                (thread, decision.event_id or _UNIDENTIFIED_REQUEST_ID)
            ] = current.turn_id
            while len(self._tool_turns) > 4096:
                self._tool_turns.popitem(last=False)
        if current.state != old_state:
            current.state_changed_at = at
        if current.scope == "main" and (current.state != old_state or new_activity):
            self._remember(ActivityRecord(thread, current.state, time.time()))
        if decision.source == "codex":
            self._bound_unverified(thread)
        self.changed.emit()
        return True

    def _remember_claude_code_project(self, thread, payload):
        self._remember_local_project(thread, payload, "claude_code")

    def _remember_local_project(self, thread, payload, source):
        """Fix the card on the session's first folder; never request metadata."""
        old = self.metadata.get(thread, ThreadMetadata(thread))
        if old.source == source and old.project_id:
            return
        reference = str(payload.get("project_ref") or "")
        self.metadata[thread] = replace(
            old,
            source=source,
            project_id=reference,
            project_label=str(payload.get("project_label") or "") if reference else "",
            title=self._claude_code_titles.get(thread, ""),
        )

    def _publish_completion(self, record):
        self.pending_completions[record.thread_id] = record
        self.completions = (*self.completions, record)[-100:]

    def _revise(self, item):
        self._revision += 1
        item.revision = self._revision

    def _enrich_ended(self, current, event, payload):
        if current.expires <= self.now() or current.recovered:
            return
        if event not in {"done", "failed", "cancelled"}:
            return
        parent = payload.get("parent_thread_id") or payload.get("parent_session_id")
        if parent:
            old = self.metadata.get(
                current.thread_id, ThreadMetadata(current.thread_id)
            )
            self.metadata[current.thread_id] = replace(
                old, parent_thread_id=str(parent)
            )
        self._confirm_scope(current.thread_id, payload.get("agent_scope", "unknown"))
        current.state = event
        current.outcome_reason = outcome_reason(payload.get("outcome_reason"))
        current.usage_resumes_at = (
            limit_resume_at(payload.get("usage_resumes_at")) or current.usage_resumes_at
            if current.outcome_reason == "usage_limit"
            else 0.0
        )
        if current.source == "codex" and event == "cancelled":
            self._block_parent_result(current)
        self._apply_usage_failure(current)
        self._revise(current)
        at = current.terminal_at if current.terminal_at is not None else self.now()
        if (
            event == "done"
            and current.scope in {"main", "unknown"}
            and not self.metadata.get(
                current.thread_id, ThreadMetadata(current.thread_id)
            ).parent_thread_id
        ):
            self._completion_sequence += 1
            publish = (
                self._publish_completion
                if current.scope == "main"
                else self._defer_completion
            )
            publish(
                CompletionRecord(
                    f"completion:{self.generation}:{self._completion_sequence}",
                    current.thread_id,
                    current.turn_id,
                    current.last_confirmed_at,
                    at + self.completion_duration,
                    at + COMPLETION_RETENTION_SECONDS,
                    completed_at=at,
                    activity_version=current.revision,
                )
            )
        if current.scope == "main":
            self._remember(
                ActivityRecord(current.thread_id, event, current.last_confirmed_at)
            )
        self.changed.emit()

    def _drop_terminal_activity(self, current):
        self.activities.pop(current.thread_id, None)
        self._recovery_deadlines.pop(current.thread_id, None)
        self._remember_closed(current.thread_id)
        self._retire(current.thread_id, current.turn_id)
        self.changed.emit()

    def _apply_usage_failure(self, current):
        if (
            current.source != "codex"
            or current.state != "failed"
            or current.outcome_reason != "usage_limit"
        ):
            return
        # The row keeps the usual result time; the badge names the reset time.
        if current.usage_resumes_at <= self.wall_now():
            current.usage_resumes_at = 0.0
        self._block_parent_result(current)

    def _parent_chain(self, thread, parent=""):
        visited = {thread}
        while True:
            metadata = self.metadata.get(thread)
            thread = parent or (metadata.parent_thread_id if metadata else "")
            parent = ""
            if not thread or thread in visited:
                return
            visited.add(thread)
            yield thread

    def _blocked_child(self, thread, turn="", parent=""):
        if (thread, turn) in self._blocked_children or (
            not turn and any(key[0] == thread for key in self._blocked_children)
        ):
            return True
        return any(
            root in self._blocked_parents for root in self._parent_chain(thread, parent)
        )

    def _block_descendants(self, root):
        for item in self.activities.values():
            if item.source != "codex" or root not in self._parent_chain(item.thread_id):
                continue
            item.suppressed_by_parent = True
            self._blocked_children[(item.thread_id, item.turn_id)] = None
            self._blocked_children.move_to_end((item.thread_id, item.turn_id))
        while len(self._blocked_children) > 4096:
            self._blocked_children.popitem(last=False)

    def _block_parent_result(self, item):
        if (
            item.scope != "main"
            or self.metadata.get(
                item.thread_id, ThreadMetadata(item.thread_id)
            ).parent_thread_id
        ):
            return
        self._blocked_parents[item.thread_id] = item.turn_id
        self._blocked_parents.move_to_end(item.thread_id)
        while len(self._blocked_parents) > 4096:
            self._blocked_parents.popitem(last=False)
        self._block_descendants(item.thread_id)

    def _suppress_stale_children(self, root):
        for item in self.activities.values():
            if item.source != "codex" or not item.uncertain or item.thread_id == root:
                continue
            thread, visited = item.thread_id, set()
            while thread in self.metadata and thread not in visited:
                visited.add(thread)
                thread = self.metadata[thread].parent_thread_id
                if thread == root:
                    item.suppressed_by_parent = True
                    break

    def codex_observations(self):
        return tuple(
            CodexActivityObservation(
                item.thread_id,
                item.turn_id,
                item.revision,
                item.state,
                item.uncertain,
                item.last_confirmed_at,
                item.scope,
            )
            for item in self.activities.values()
            if item.source == "codex"
            and not item.expires
            and not self._blocked_child(item.thread_id, item.turn_id)
        )

    def codex_turn_targets(self):
        now = self.now()
        targets = []
        for item in self.activities.values():
            if item.source != "codex" or not item.turn_id or item.scope == "internal":
                continue
            if self._blocked_child(item.thread_id, item.turn_id):
                continue
            closure = self._stored_closures.get((item.thread_id, item.turn_id))
            if closure is not None and closure.activity is None:
                continue
            ended = item.state == "ended" and item.expires > now
            silence = now - (
                item.compaction_since
                if item.compaction_since is not None
                else item.last_seen_at
            )
            threshold = (
                COMPACTION_GRACE_SECONDS
                if item.compaction_since is not None
                else self.tool_stale_seconds
                if item.active_tools and item.state != "waiting"
                else self.running_stale_seconds
            )
            if ended or item.recovered or (not item.expires and silence >= threshold):
                targets.append(
                    CodexTurnTarget(
                        item.thread_id,
                        item.turn_id,
                        item.revision,
                        self.generation,
                        ended,
                    )
                )
        return tuple(sorted(targets, key=lambda t: not t.ended))

    def apply_turn_outcome(self, outcome: CodexTurnOutcome):
        target = outcome.target
        current = self.activities.get(target.thread_id)
        if (
            target.generation != self.generation
            or current is None
            or current.source != "codex"
            or current.turn_id != target.turn_id
            or current.revision != target.version
            or (current.expires and current.expires <= self.now())
            or outcome.state not in {"done", "failed", "cancelled"}
        ):
            return None
        closure = self._stored_closures.get((target.thread_id, target.turn_id))
        if (
            closure is not None
            and closure.activity is None
            and current.state != "ended"
        ):
            self._trace_stored_resolution(
                target.thread_id, target.turn_id, "stored_conflict_ignored"
            )
            return None
        saved = replace(
            current,
            waits=set(current.waits),
            question_waits=set(current.question_waits),
            permissions=set(current.permissions),
            permission_actors=dict(current.permission_actors),
            active_tools=set(current.active_tools),
            subagent_waits=set(current.subagent_waits),
            time_waits=set(current.time_waits),
        )
        if (
            current.recovered
            or current.hidden_uncertain
            or current.suppressed_by_parent
        ):
            self._drop_terminal_activity(current)
            self._remember_stored_closure(saved)
            return None
        payload = dict(
            source="codex",
            session_id=target.thread_id,
            turn_id=target.turn_id,
            event=outcome.state,
            agent_scope=current.scope,
            outcome_reason=outcome.reason,
            usage_resumes_at=outcome.usage_resumes_at or current.usage_resumes_at,
        )
        if current.state == "ended":
            self._enrich_ended(current, outcome.state, payload)
            return None
        if self.observe(payload):
            self._remember_stored_closure(saved)
            return payload
        return None

    @staticmethod
    def _live_tool_evidence(payload, thread, turn, event, stamp):
        evidence = payload.get("_codex_live_tool")
        if (
            payload.get("source") == "codex"
            and event == "tool_start"
            and turn
            and stamp
            and isinstance(evidence, CodexLiveToolStart)
            and (
                evidence.thread_id,
                evidence.turn_id,
                evidence.call_id,
                evidence.recorded_at,
            )
            == (thread, turn, payload.get("event_id"), stamp)
        ):
            return evidence
        return None

    def _remember_stored_closure(self, activity):
        key = (activity.thread_id, activity.turn_id)
        self._stored_closures[key] = StoredTurnClosure(
            activity,
            self.wall_now(),
            self.generation,
            frozenset(
                activity.active_tools
                | activity.waits
                | activity.question_waits
                | activity.permissions
                | {
                    key[3]
                    for key in self._seen
                    if key[:2] == (activity.thread_id, activity.turn_id) and key[3]
                }
            ),
        )
        self._stored_closures.move_to_end(key)
        while len(self._stored_closures) > 4096:
            self._stored_closures.popitem(last=False)

    def _forget_other_stored_closures(self, thread, turn):
        for key in tuple(self._stored_closures):
            if key[0] == thread and key[1] != turn:
                del self._stored_closures[key]

    @diagnostic_guard
    def _trace_stored_resolution(self, thread, turn, reason):
        self.activity_diagnostics.emit(
            "stored_turn_resolution",
            source="codex",
            thread_ref=trace_ref(thread),
            turn_ref=trace_ref(turn),
            reason=reason,
            generation=self.generation,
        )

    def dismiss_rows(self, identifiers):
        self.dismiss_completions(identifiers)
        identifiers = set(identifiers)
        roots = {
            row.thread_id
            for card in self.cards
            for row in card.rows
            if row.dismiss_id and row.dismiss_id in identifiers
        }
        changed = False
        for item in self.activities.values():
            if item.source != "codex" or not item.uncertain:
                continue
            thread, visited = item.thread_id, set()
            while thread and thread not in visited:
                if thread in roots:
                    item.hidden_uncertain = True
                    changed = True
                    break
                visited.add(thread)
                thread = self.metadata.get(
                    thread, ThreadMetadata(thread)
                ).parent_thread_id
        if changed:
            self.changed.emit()

    def _dismiss_id(self, item):
        return f"uncertain:{self.generation}:{item.thread_id}:{item.revision}"

    def _reject_event(self, reason):
        self.rejected_events[reason] = self.rejected_events.get(reason, 0) + 1
        return False

    def _remember_closed(self, thread):
        self._clear_tool_turns(thread)
        for identity in tuple(self._seen):
            if identity[0] == thread and not identity[1]:
                del self._seen[identity]
        self._closed_threads[thread] = self.wall_now()
        self._closed_threads.move_to_end(thread)
        while len(self._closed_threads) > 4096:
            self._closed_threads.popitem(last=False)

    def _clear_tool_turns(self, thread):
        for key in tuple(self._tool_turns):
            if key[0] == thread:
                del self._tool_turns[key]

    @staticmethod
    def _valid_stamp(value):
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value > 0
        ):
            return float(value)
        return 0.0

    def _observe_compaction(self, payload):
        thread = str(payload.get("thread_id") or payload.get("session_id") or "")
        current = self.activities.get(thread)
        if current is None or current.expires:
            return False
        turn = str(payload.get("turn_id") or "")
        if self._blocked_child(thread, turn):
            return False
        stamp = self._valid_stamp(payload.get("collected_at"))
        if turn and turn != current.turn_id:
            return False
        if not turn and not stamp:
            return False
        if stamp and (
            stamp < current.started_wall_at or stamp < current.compaction_last_stamp
        ):
            return False
        phase = payload["compaction_phase"]
        event_id = str(payload.get("event_id") or "")
        identity = (
            thread,
            current.turn_id,
            "compaction:" + phase,
            event_id or str(stamp),
        )
        if (event_id or stamp) and identity in self._seen:
            return False
        self._seen[identity] = self.now()
        while len(self._seen) > 4096:
            self._seen.popitem(last=False)
        if phase == "start":
            if current.state == "waiting" or current.compaction_since is not None:
                return False
            age = max(0, self.wall_now() - stamp) if stamp else 0
            current.compaction_since = self.now() - age
            current.compaction_turn_id = current.turn_id
            current.uncertain = age >= COMPACTION_GRACE_SECONDS
        else:
            current.compaction_since = None
            current.compaction_turn_id = ""
            current.uncertain = False
        current.compaction_last_stamp = stamp or self.wall_now()
        self._recovery_deadlines.pop(thread, None)
        self._confirm_scope(thread, payload.get("agent_scope", "unknown"))
        current.last_seen_at = self.now()
        current.last_confirmed_at = self.wall_now()
        current.recovered = False
        self._revise(current)
        current.hidden_uncertain = False
        current.suppressed_by_parent = False
        self.changed.emit()
        return True

    def _observe_turn_mode(self, payload):
        """Accept mode metadata only for an open identified turn, without liveness."""
        thread = payload.get("session_id")
        turn = payload.get("turn_id")
        mode = payload.get("collaboration_mode")
        stamp = self._valid_stamp(payload.get("collected_at"))
        if not isinstance(thread, str) or not isinstance(turn, str) or not turn:
            return False
        current = self.activities.get(thread)
        if (
            mode not in ("plan", "default")
            or self._blocked_child(thread, turn)
            or not stamp
            or stamp < self._collection_started_at
            or current is None
            or current.source != "codex"
            or current.expires
            or turn != current.turn_id
            or stamp < current.mode_stamp
        ):
            return False
        changed = current.planning != (mode == "plan")
        current.planning = mode == "plan"
        current.mode_stamp = stamp
        if changed:
            self.changed.emit()
        # Metadata must not enter the pet's activity-event path.
        return False

    def _record_parent_link(self, thread, parent):
        """Record parent link and seed non-Codex parent metadata when needed."""
        if not thread or not parent or parent == thread:
            return False
        old = self.metadata.get(
            thread, ThreadMetadata(thread, source=thread_source(thread))
        )
        changed = False
        if old.parent_thread_id != parent:
            self.metadata[thread] = replace(old, parent_thread_id=parent)
            changed = True
        if parent not in self.metadata and old.source in {
            "claude_code",
            "antigravity",
        }:
            self.metadata[parent] = ThreadMetadata(
                parent,
                project_id=old.project_id,
                project_label=old.project_label,
                source=old.source,
                title=self._claude_code_titles.get(parent, ""),
            )
            changed = True
        return changed

    def _observe_heartbeat(self, payload):
        thread = str(payload.get("thread_id") or payload.get("session_id") or "")
        if not thread:
            return True
        incoming_scope = normalize_agent_scope(payload.get("agent_scope", "unknown"))
        parent = str(
            payload.get("parent_thread_id") or payload.get("parent_session_id") or ""
        )
        if parent == thread:
            parent = ""
        current = self.activities.get(thread)
        if current is None or current.expires:
            if payload.get("source") == "antigravity" and (
                incoming_scope in {"subagent", "internal"} or parent
            ):
                meta_changed = self._record_parent_link(thread, parent)
                scope_changed = self._confirm_scope(thread, incoming_scope)
                if meta_changed or scope_changed:
                    self.changed.emit()
            return True
        turn = str(payload.get("turn_id") or "")
        if self._blocked_child(thread, turn, parent):
            return False
        if current.turn_id and turn and current.turn_id != turn:
            return False
        self._recovery_deadlines.pop(thread, None)
        self._record_parent_link(thread, parent)
        self._confirm_scope(thread, incoming_scope)
        at = self.now()
        current.last_seen_at = at
        current.last_confirmed_at = self.wall_now()
        current.recovered = False
        self._revise(current)
        current.hidden_uncertain = False
        current.suppressed_by_parent = False
        if current.uncertain and current.compaction_since is None:
            current.uncertain = False
            self.uncertain_recovered_count += 1
        if parent:
            parent_activity = self.activities.get(parent)
            if parent_activity is not None and not parent_activity.expires:
                parent_activity.last_seen_at = at
        self.changed.emit()
        return True

    @property
    def visible_completions(self):
        at = self.now()
        return tuple(
            record
            for record in sorted(
                self.pending_completions.values(),
                key=lambda r: (-r.completed_at, r.thread_id),
            )
            if not record.dismissed and record.expires_at > at
        )

    def dismiss_completions(self, record_ids):
        identifiers = set(record_ids)
        for thread, record in self.pending_completions.items():
            if record.record_id in identifiers:
                self._diagnose_completion_removed(thread, record, "dismissed")
        pending = {
            key: r
            for key, r in self.pending_completions.items()
            if r.record_id not in identifiers
        }
        pending_changed = pending != self.pending_completions
        self.pending_completions = pending
        updated = tuple(
            replace(record, dismissed=True)
            if record.record_id in identifiers
            else record
            for record in self.completions
        )
        if updated != self.completions or pending_changed:
            self.completions = updated
            self.changed.emit()

    def _retire(self, thread, turn):
        self._retired[(thread, turn)] = None
        while len(self._retired) > 4096:
            self._retired.popitem(last=False)

    def expire(self):
        now = self.now()
        for thread, deadline in tuple(self._recovery_deadlines.items()):
            if deadline <= now:
                self._recovery_deadlines.pop(thread)
                self._trace(
                    "recovery_dropped",
                    thread_ref=trace_ref(thread),
                    source=thread_source(thread),
                    reason="recovery_expired",
                )
                self.activities.pop(thread, None)
                self._clear_tool_turns(thread)
                self.changed.emit()
        expired = [
            key
            for key, item in self.activities.items()
            if item.expires and item.expires <= now
        ]
        silent = [
            key
            for key, item in self.activities.items()
            if not item.expires and self._inactive(item, now)
        ]
        for key in silent:
            # Not a completion or failure: the source stopped reporting.
            self._trace(
                "activity_inactive",
                thread_ref=trace_ref(key),
                source=thread_source(key),
                turn_ref=trace_ref(self.activities[key].turn_id),
                reason="inactivity",
                state=self.activities[key].state,
            )
            self._remember_closed(key)
            del self.activities[key]
        # A parent waiting on a working subagent reports nothing itself.
        fresh_parents = {
            parent
            for key, item in self.activities.items()
            if not item.expires and not item.uncertain
            for parent in self._parent_chain(key)
        }
        abandoned = [
            key
            for key, item in self.activities.items()
            if not item.expires
            and item.uncertain
            and not item.recovered
            and key not in fresh_parents
            and item.source not in self.inactivity_limits
            and item.last_seen_at
            and now
            - (
                item.compaction_since
                if item.compaction_since is not None
                else item.last_seen_at
            )
            >= self.uncertain_limit_seconds
        ]
        for key in abandoned:
            # Still not a completion: the row stops claiming the work is open.
            self._trace(
                "activity_inactive",
                thread_ref=trace_ref(key),
                source=thread_source(key),
                turn_ref=trace_ref(self.activities[key].turn_id),
                reason="uncertain_expired",
                state=self.activities[key].state,
            )
            self._remember_closed(key)
            del self.activities[key]
        stale = [
            key
            for key, item in self.activities.items()
            if not item.expires
            and item.source not in self.inactivity_limits
            and not item.uncertain
            and item.state != "waiting"
            and item.last_seen_at
            and now
            - (
                item.compaction_since
                if item.compaction_since is not None
                else item.last_seen_at
            )
            >= (
                COMPACTION_GRACE_SECONDS
                if item.compaction_since is not None
                else self.tool_stale_seconds
                if item.active_tools
                else self.running_stale_seconds
            )
        ]
        for key in stale:
            item = self.activities[key]
            if not item.uncertain:
                item.uncertain = True
                self.stale_expired_count += 1
                self._trace(
                    "activity_stale",
                    source=thread_source(key),
                    thread_ref=trace_ref(key),
                    turn_ref=trace_ref(item.turn_id),
                    state=item.state,
                    scope=item.scope,
                )
        for key in expired:
            self._trace(
                "activity_expired",
                thread_ref=trace_ref(key),
                source=thread_source(key),
                turn_ref=trace_ref(self.activities[key].turn_id),
                reason="result_expired",
                state=self.activities[key].state,
            )
            del self.activities[key]
        for thread, record in self.pending_completions.items():
            if record.expires_at <= now:
                self._diagnose_completion_removed(thread, record, "completion_expired")
        self.pending_completions = {
            key: r for key, r in self.pending_completions.items() if r.expires_at > now
        }
        unconfirmed_expired = [
            key
            for key, record in self._unconfirmed_completions.items()
            if record.expires_at <= now
        ]
        for key in unconfirmed_expired:
            self._trace(
                "completion_confirmation_expired",
                source=thread_source(key),
                thread_ref=trace_ref(key),
                reason="confirmation_deadline",
            )
        self._unconfirmed_completions = OrderedDict(
            (key, record)
            for key, record in self._unconfirmed_completions.items()
            if record.expires_at > now
        )
        retained = (
            set(self.activities)
            | {r.thread_id for r in self.recent}
            | {r.thread_id for r in self.completions}
            | set(self.pending_completions)
            | set(self._unconfirmed_completions)
            | set(self._blocked_parents)
            | {key[0] for key in self._blocked_children}
        )
        retained |= {
            self.metadata[k].parent_thread_id for k in retained if k in self.metadata
        }
        for key in set(self._unverified_threads) - retained:
            self._unverified_threads.pop(key, None)
        for key in set(self.metadata) - retained:
            del self.metadata[key]
        for key in set(self._first_display) - retained:
            del self._first_display[key]
        for key in set(self._confirmed_scopes) - retained:
            self._confirmed_scopes.pop(key, None)
        active_keys = {card.key for card in self.cards}
        self._project_order = {
            k: v for k, v in self._project_order.items() if k in active_keys
        }
        phase = tuple(
            (r.record_id, r.highlight_until > now) for r in self.visible_completions
        )
        phase_changed = phase != self._completion_phase
        self._completion_phase = phase
        if (
            expired
            or silent
            or abandoned
            or stale
            or phase_changed
            or unconfirmed_expired
        ):
            self.changed.emit()

    def _inactive(self, item, now):
        limit = self.inactivity_limits.get(item.source)
        if limit is None or not item.last_seen_at:
            return False
        # An open tool call may run long without events; it waits like a
        # confirmation does.
        limit_ms = (
            limit.waiting_ms
            if item.state == "waiting" or item.active_tools
            else limit.work_ms
        )
        return limit_ms > 0 and (now - item.last_seen_at) * 1000 >= limit_ms

    def diagnostics(self):
        self.mark_latency("", "prune")
        return {
            "stale_expired_count": self.stale_expired_count,
            "uncertain_recovered_count": self.uncertain_recovered_count,
            "rejected_events": dict(self.rejected_events),
            "latency": {
                diagnostic_ref(key): dict(value) for key, value in self.latency.items()
            },
        }

    @diagnostic_guard
    def _diagnose_aggregation(self, thread, members, selected, metadata):
        if len(members) == 1 and selected.thread_id == thread:
            self.activity_diagnostics.forget("activity_aggregated", trace_ref(thread))
            return
        self.activity_diagnostics.record(
            "activity_aggregated",
            trace_ref(thread),
            thread_ref=trace_ref(thread),
            source=thread_source(thread),
            selected_ref=trace_ref(selected.thread_id),
            member_count=len(members),
            state=selected.state,
            uncertain=selected.uncertain,
            project_ref=trace_ref(metadata.project_key),
            generation=self.generation,
        )

    @property
    def cards(self):
        roots: dict[str, list[Activity]] = {}
        for item in self.activities.values():
            if item.state == "done":
                continue
            if item.scope == "subagent" and item.expires:
                continue
            if item.source == "codex" and self._blocked_child(
                item.thread_id, item.turn_id
            ):
                continue
            if item.source == "codex" and (
                item.hidden_uncertain or item.suppressed_by_parent
            ):
                continue
            metadata = self.metadata.get(item.thread_id, ThreadMetadata(item.thread_id))
            root = metadata.parent_thread_id or item.thread_id
            if item.scope == "internal" or (
                item.scope != "main" and not metadata.parent_thread_id
            ):
                continue
            visited = {item.thread_id}
            while (
                root in self.metadata
                and self.metadata[root].parent_thread_id
                and root not in visited
            ):
                visited.add(root)
                root = self.metadata[root].parent_thread_id
            roots.setdefault(root, []).append(item)
        grouped: dict[str, list[ConversationRow]] = {}
        labels = {}
        kinds = {}
        sources = {}
        for thread, members in roots.items():
            metadata = self.metadata.get(thread, ThreadMetadata(thread))
            active = [m for m in members if not m.expires]
            waiting = [m for m in active if m.state == "waiting"]
            fresh = [m for m in active if not m.uncertain]
            selected = max(
                waiting or fresh or active or members,
                key=lambda m: (PRIORITY.get(m.state, 0), m.state_changed_at),
            )
            self._diagnose_aggregation(thread, members, selected, metadata)
            state = selected.state
            order = min(m.order for m in members)
            key = metadata.project_key
            grouped.setdefault(key, []).append(
                ConversationRow(
                    thread,
                    conversation_title(metadata.title)
                    or DEFAULT_TITLES.get(metadata.source, DEFAULT_TITLES["codex"]),
                    state,
                    order,
                    self.activities.get(thread, selected).started_at
                    if state in {"running", "review"}
                    else selected.state_changed_at,
                    uncertain=selected.uncertain,
                    background_count=selected.background_count
                    if state == "done"
                    else 0,
                    compacting=bool(
                        thread in self.activities
                        and self.activities[thread].compaction_since is not None
                        and not self.activities[thread].uncertain
                        and state in {"running", "review"}
                    ),
                    source=metadata.source,
                    last_confirmed_at=max(m.last_confirmed_at for m in members),
                    dismiss_id=self._dismiss_id(selected)
                    if selected.source == "codex" and selected.uncertain
                    else "",
                    outcome_reason=selected.outcome_reason,
                    usage_resumes_at=selected.usage_resumes_at,
                    subagent_waiting=bool(
                        state in {"running", "review"}
                        and thread in self.activities
                        and not self.activities[thread].expires
                        and self.activities[thread].subagent_waits
                    ),
                    time_waiting=bool(
                        state in {"running", "review"}
                        and (
                            (
                                thread in self.activities
                                and not self.activities[thread].expires
                                and self.activities[thread].time_waits
                            )
                            or (selected.time_waits and not selected.expires)
                        )
                    ),
                    planning=bool(
                        state in {"running", "review"}
                        and thread in self.activities
                        and not self.activities[thread].expires
                        and self.activities[thread].planning
                    ),
                )
            )
            labels[key] = metadata.label
            kinds[key] = metadata.card_kind
            sources[key] = metadata.source
            self._project_order.setdefault(key, order)
        for record in self.visible_completions:
            # A current parent/child activity takes precedence over an old result.
            if record.thread_id in roots:
                continue
            metadata = self.metadata.get(
                record.thread_id, ThreadMetadata(record.thread_id)
            )
            key = metadata.project_key
            order = self._sequence
            grouped.setdefault(key, []).append(
                ConversationRow(
                    record.thread_id,
                    conversation_title(metadata.title)
                    or DEFAULT_TITLES.get(metadata.source, DEFAULT_TITLES["codex"]),
                    "done",
                    order,
                    record.completed_at,
                    record.record_id,
                    record.highlight_until > self.now(),
                    record.highlight_until,
                    source=metadata.source,
                    background_count=record.background_count,
                )
            )
            labels[key] = metadata.label
            kinds[key] = metadata.card_kind
            sources[key] = metadata.source
            self._project_order.setdefault(key, order)
        cards = [
            ProjectCard(
                key,
                labels[key],
                tuple(
                    sorted(
                        rows,
                        key=lambda r: (
                            -ROW_PRIORITY.get(r.state, 0),
                            -r.sort_at,
                            r.thread_id,
                        ),
                    )
                ),
                self._project_order[key],
                kinds[key],
                sources[key],
            )
            for key, rows in grouped.items()
        ]
        return tuple(
            sorted(
                cards,
                key=lambda c: (-max(PRIORITY.get(r.state, 0) for r in c.rows), c.order),
            )
        )

    @property
    def bubble_cards(self):
        """Group unresolved conversations without delaying their first frame."""
        cards = []
        unknown: list[ConversationRow] = []
        order = self._sequence
        for card in self.cards:
            if card.kind != "unknown":
                cards.append(card)
                continue
            rows = tuple(
                r
                for r in card.rows
                if self.now() >= self._first_display.get(r.thread_id, 0)
            )
            unknown.extend(rows)
            if rows:
                order = min(order, card.order)
        if unknown:
            rows = tuple(
                sorted(
                    unknown,
                    key=lambda r: (
                        -ROW_PRIORITY.get(r.state, 0),
                        -r.sort_at,
                        r.thread_id,
                    ),
                )
            )
            cards.append(
                ProjectCard(
                    "unknown:pending", t("message.0477"), rows, order, "unknown"
                )
            )
        return tuple(
            sorted(
                cards,
                key=lambda c: (-max(PRIORITY.get(r.state, 0) for r in c.rows), c.order),
            )
        )
