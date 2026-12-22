"""Antigravity task history and budget limits from local transcripts."""

from __future__ import annotations

from watched_kettle.localization import t

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from watched_kettle.application.logging import log_event
from watched_kettle.features.notifications.models import NoticeRequest
from watched_kettle.integrations.antigravity_cli_usage import (
    AntigravityCliUsageClient,
)
from watched_kettle.integrations.antigravity_transcript import (
    gemini_config_dir,
    summary_metadata,
)
from watched_kettle.integrations.claude_code_hooks import project_identity
from watched_kettle.storage.claude_code_repository import FileState
from watched_kettle.usage.antigravity_limits import (
    DEFAULT_GROUP,
    GROUP_ORDER,
    LOCAL_ACCOUNT,
    QuotaSample,
    bucket,
    group_label,
    is_grouped_sample_window,
    samples_from_payload,
    split_sample_window,
    threshold_notices,
)
from watched_kettle.usage.antigravity_transcripts import (
    MAIN_PART,
    FilePass,
    transcript_files,
)
from watched_kettle.usage.claude_code_service import (
    BUSY_INTERVAL_MS,
    HOOK_DELAY_MS,
    IDLE_INTERVAL_MS,
    MAX_FILES,
    NAME_SCAN_BYTES,
    RUNNING_IDLE_SECONDS,
    TICK_BUDGET_BYTES,
    TICK_BUDGET_SECONDS,
    UNCHANGED_SAMPLE_SECONDS,
    _sort_tasks,
    today_hourly_tokens,
    trend_values,
)
from watched_kettle.usage.conversation_models import (
    ConversationUsage,
    ProjectUsageSummary,
    sort_projects,
)
from watched_kettle.usage.identifiers import hash_identifier
from watched_kettle.usage.models import TaskUsageRecord, UsageAvailability
from watched_kettle.usage.reset_time import REMAINING, normalize_reset_display
from watched_kettle.usage.task_query import ORDERS, PAGE_SIZE, search_text
from watched_kettle.usage.trends import remaining_series


ACCOUNT_KEY = "antigravity"
ACTIVE_BUCKET_LOAD_WINDOW = timedelta(minutes=30)
STALE_BUCKET_AGE = timedelta(minutes=5)
STALE_BUCKET_MISS_COUNT = 3
DEFAULT_QUOTA_POLL_MINUTES = 5
QUOTA_POLL_MIN_MINUTES = 0
QUOTA_POLL_MAX_MINUTES = 60
COMPLETION_POLL_DELAY_MS = 5_000
RECENT_LIMITS_SKIP_SECONDS = 30.0
NOT_FOUND_BACKOFF_SECONDS = 30 * 60.0
ERROR_BACKOFF_SECONDS = 15 * 60.0
_COMPLETION_EVENTS = frozenset({"done", "cancelled", "failed"})


@dataclass(frozen=True)
class AntigravityUsageSnapshot:
    availability: UsageAvailability = field(
        default_factory=lambda: UsageAvailability("starting", t("message.0342"))
    )
    projects: tuple = ()
    project_search: str = ""
    project_order: str = "recent"
    project_offset: int = 0
    projects_has_more: bool = False
    project_count: int = 0
    selected_project_key: str = ""
    conversations: tuple = ()
    conversation_search: str = ""
    conversation_order: str = "recent"
    conversation_offset: int = 0
    conversations_has_more: bool = False
    selected_thread_hash: str = ""
    recent_tasks: tuple = ()
    latest_tasks: tuple = ()
    task_history_search: str = ""
    task_history_order: str = "recent"
    task_history_limit: int = PAGE_SIZE
    task_history_has_more: bool = False
    import_remaining: int = 0
    history_message: str = ""
    buckets: tuple = ()
    limits_observed_at: datetime | None = None
    quota_poll_failed: bool = False
    today_hourly_tokens: tuple = ()
    trend_hours: dict | None = None
    trend_quota: dict | None = None
    daily_tokens: tuple = ()
    account_hash: str = LOCAL_ACCOUNT


class AntigravityUsageService(QObject):
    snapshot_changed = Signal(object)
    notice_requested = Signal(object)

    def __init__(
        self,
        repository,
        config_dir=None,
        enabled=True,
        parent=None,
        quota_poll_minutes=DEFAULT_QUOTA_POLL_MINUTES,
        cli_client=None,
        now_monotonic=monotonic,
    ):
        super().__init__(parent)
        self.repository = repository
        self.config_dir = Path(config_dir) if config_dir else gemini_config_dir()
        self.enabled = bool(enabled)
        self.quota_poll_minutes = max(
            QUOTA_POLL_MIN_MINUTES,
            min(QUOTA_POLL_MAX_MINUTES, int(quota_poll_minutes)),
        )
        self._now_monotonic = now_monotonic
        self.reset_display = REMAINING
        self.snapshot = AntigravityUsageSnapshot()
        self.titles: dict[str, str] = {}
        self.project_names: dict[str, str] = {}
        self._queue: list = []
        self._pass: FilePass | None = None
        self._job: tuple = ()
        self._named: set[str] = set()
        self._closed = False
        self._account = LOCAL_ACCOUNT
        self._latest: dict[str, QuotaSample] = {}
        self._history: list[QuotaSample] = []
        self._stored: dict[str, QuotaSample] = {}
        self._group_miss_counts: dict[str, int] = {}
        self._last_limits_observed_monotonic: float | None = None
        self._backoff_until = 0.0
        self.cli_client = (
            cli_client
            if cli_client is not None
            else AntigravityCliUsageClient(parent=self)
        )
        self.cli_client.limits_fetched.connect(self._on_cli_limits_fetched)
        self.cli_client.fetch_failed.connect(self._on_cli_fetch_failed)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)
        self.quota_poll_timer = QTimer(self)
        self.quota_poll_timer.timeout.connect(self._on_quota_poll_timer)
        self.completion_poll_timer = QTimer(self)
        self.completion_poll_timer.setSingleShot(True)
        self.completion_poll_timer.setInterval(COMPLETION_POLL_DELAY_MS)
        self.completion_poll_timer.timeout.connect(self._on_completion_poll_timer)

    def start(self):
        if self.repository is None:
            self._publish(
                availability=UsageAvailability(
                    "offline", t("antigravity.usage_offline")
                )
            )
            return
        if not self.enabled:
            self.set_enabled(False)
            return
        self._load_limits(self._account)
        self._schedule(0)
        self._sync_quota_poll_timer()
        if self.quota_poll_minutes > 0:
            self._poll_limits(force=False)

    def close(self):
        self._closed = True
        self.timer.stop()
        self.quota_poll_timer.stop()
        self.completion_poll_timer.stop()
        if self.cli_client is not None:
            self.cli_client.close()

    def set_reset_display(self, display):
        self.reset_display = normalize_reset_display(display)

    def set_quota_poll_minutes(self, minutes):
        clamped = max(QUOTA_POLL_MIN_MINUTES, min(QUOTA_POLL_MAX_MINUTES, int(minutes)))
        previous = self.quota_poll_minutes
        self.quota_poll_minutes = clamped
        self._backoff_until = 0.0
        self._sync_quota_poll_timer()
        if clamped > 0 and previous == 0 and self.enabled and not self._closed:
            self._poll_limits(force=False)

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        if not self.enabled:
            self.timer.stop()
            self.quota_poll_timer.stop()
            self.completion_poll_timer.stop()
            self._pass = None
            self._queue.clear()
            self._publish(
                quota_poll_failed=False,
                availability=UsageAvailability(
                    "disabled", t("antigravity.usage_disabled")
                ),
            )
        else:
            self._backoff_until = 0.0
            self._load_limits(self._account)
            self._schedule(0)
            self._sync_quota_poll_timer()
            if self.quota_poll_minutes > 0:
                self._poll_limits(force=False)

    def observe_agent_payload(self, payload):
        if not self.enabled or not isinstance(payload, dict):
            return
        if payload.get("source") != "antigravity":
            return
        if payload.get("event") == "rate_limits":
            self._observe_limits(payload)
            return
        if (
            self.quota_poll_minutes > 0
            and payload.get("event") in _COMPLETION_EVENTS
            and not self._closed
        ):
            self.completion_poll_timer.start(COMPLETION_POLL_DELAY_MS)
        if not self._queue and self._pass is None:
            self._schedule(HOOK_DELAY_MS)

    def refresh(self):
        if not self.enabled or self._closed:
            return False
        self._schedule(0)
        self.refresh_limits()
        return True

    def refresh_limits(self):
        if not self.enabled or self._closed:
            return False
        return self._poll_limits(force=True)

    def _sync_quota_poll_timer(self):
        if self._closed or not self.enabled or self.quota_poll_minutes <= 0:
            self.quota_poll_timer.stop()
            self.completion_poll_timer.stop()
            return
        interval_ms = self.quota_poll_minutes * 60_000
        if (
            not self.quota_poll_timer.isActive()
            or self.quota_poll_timer.interval() != interval_ms
        ):
            self.quota_poll_timer.start(interval_ms)

    def _on_quota_poll_timer(self):
        self._poll_limits(force=False)

    def _on_completion_poll_timer(self):
        self._poll_limits(force=False)

    def _poll_limits(self, *, force=False):
        if self._closed or not self.enabled or self.cli_client is None:
            return False
        now = self._now_monotonic()
        if not force:
            if self.quota_poll_minutes <= 0:
                return False
            if now < self._backoff_until:
                return False
            if (
                self._last_limits_observed_monotonic is not None
                and now - self._last_limits_observed_monotonic
                < RECENT_LIMITS_SKIP_SECONDS
            ):
                return False
        else:
            self._backoff_until = 0.0
        return bool(self.cli_client.fetch())

    def _on_cli_limits_fetched(self, payload):
        if self._closed or not self.enabled:
            return
        self._backoff_until = 0.0
        self._observe_limits(payload)

    def _on_cli_fetch_failed(self, error_code):
        if self._closed or not self.enabled:
            return
        delay = (
            NOT_FOUND_BACKOFF_SECONDS
            if error_code == "executable_not_found"
            else ERROR_BACKOFF_SECONDS
        )
        self._backoff_until = self._now_monotonic() + delay
        if not self.snapshot.quota_poll_failed:
            self._publish(quota_poll_failed=True)

    def _load_limits(self, account):
        self._latest = {}
        self._stored = {}
        self._history = []
        self._group_miss_counts = {}
        if self.repository is not None:
            since = datetime.now(timezone.utc) - timedelta(days=8)
            try:
                rows = self.repository.quota_samples(account, since)
            except Exception as error:  # noqa: BLE001
                log_event(
                    "usage.antigravity",
                    "limits_load_failed",
                    logging.WARNING,
                    error_code=type(error).__name__,
                )
                rows = ()
            loaded = [
                QuotaSample(window, observed, percent, resets)
                for window, observed, percent, resets in rows
                if is_grouped_sample_window(window)
            ]
            self._history = loaded
            for sample in loaded:
                previous = self._stored.get(sample.window)
                if previous is None or sample.observed_at >= previous.observed_at:
                    self._stored[sample.window] = sample
            if loaded:
                max_observed = max(sample.observed_at for sample in loaded)
                active_cutoff = max_observed - ACTIVE_BUCKET_LOAD_WINDOW
                for sample in loaded:
                    if sample.observed_at < active_cutoff:
                        continue
                    previous = self._latest.get(sample.window)
                    if previous is None or sample.observed_at >= previous.observed_at:
                        self._latest[sample.window] = sample
        self._publish_limits()

    def _prune_stale_groups(self, seen_groups, observed):
        active_last_seen: dict[str, datetime] = {}
        for window, sample in self._latest.items():
            group = split_sample_window(window)[0]
            if group in seen_groups:
                continue
            previous = active_last_seen.get(group)
            if previous is None or sample.observed_at > previous:
                active_last_seen[group] = sample.observed_at

        stale_groups: set[str] = set()
        for group, last_seen in active_last_seen.items():
            if observed < last_seen:
                continue
            misses = self._group_miss_counts.get(group, 0) + 1
            self._group_miss_counts[group] = misses
            if misses >= STALE_BUCKET_MISS_COUNT and (
                observed - last_seen >= STALE_BUCKET_AGE
            ):
                stale_groups.add(group)

        if stale_groups:
            self._latest = {
                window: sample
                for window, sample in self._latest.items()
                if split_sample_window(window)[0] not in stale_groups
            }
            for group in stale_groups:
                self._group_miss_counts.pop(group, None)

    def _observe_limits(self, payload):
        samples = samples_from_payload(payload)
        if not samples:
            return
        self._last_limits_observed_monotonic = self._now_monotonic()
        seen_groups = {split_sample_window(sample.window)[0] for sample in samples}
        observed = max(sample.observed_at for sample in samples)
        for group in seen_groups:
            self._group_miss_counts[group] = 0
        self._prune_stale_groups(seen_groups, observed)
        for sample in samples:
            for notice in threshold_notices(
                self._latest.get(sample.window),
                sample,
                reset_display=self.reset_display,
            ):
                self.notice_requested.emit(
                    NoticeRequest(
                        source="system",
                        session_id="antigravity-usage",
                        urgency=notice.urgency,
                        message=notice.message,
                        deduplication_key=notice.deduplication_key,
                        replacement_key=notice.replacement_key,
                        category="usage",
                    )
                )
            self._latest[sample.window] = sample
            self._history.append(sample)
        cutoff = datetime.now(timezone.utc) - timedelta(days=2)
        self._history = [s for s in self._history if s.observed_at >= cutoff][-2000:]
        changed = [sample for sample in samples if self._worth_storing(sample)]
        if self.repository is not None and changed:
            try:
                self.repository.append_quota_samples(self._account, changed)
                self._stored.update({sample.window: sample for sample in changed})
            except Exception as error:  # noqa: BLE001
                log_event(
                    "usage.antigravity",
                    "limits_save_failed",
                    logging.WARNING,
                    error_code=type(error).__name__,
                )
        self._publish_limits(fresh=True)

    def _worth_storing(self, sample):
        previous = self._stored.get(sample.window)
        return (
            previous is None
            or previous.used_percent != sample.used_percent
            or previous.resets_at != sample.resets_at
            or (sample.observed_at - previous.observed_at).total_seconds()
            >= UNCHANGED_SAMPLE_SECONDS
        )

    def _publish_limits(self, *, fresh=False):
        buckets = bucket(self._latest)
        observed = max((s.observed_at for s in self._latest.values()), default=None)
        quota = self._quota_trend()
        if (
            buckets != self.snapshot.buckets
            or observed != self.snapshot.limits_observed_at
            or self._account != self.snapshot.account_hash
            or quota != self.snapshot.trend_quota
            or (fresh and self.snapshot.quota_poll_failed)
        ):
            self._publish(
                buckets=buckets,
                limits_observed_at=observed,
                quota_poll_failed=self.snapshot.quota_poll_failed and not fresh,
                account_hash=self._account,
                trend_quota=quota,
            )

    def _quota_trend(self):
        now = datetime.now(timezone.utc).astimezone()
        trends = {}
        for window in ("five_hour", "seven_day"):
            by_group: dict[str, list] = {}
            for s in self._history:
                group, base = split_sample_window(s.window)
                if base == window:
                    by_group.setdefault(group, []).append(
                        (s.observed_at, s.used_percent, s.resets_at)
                    )
            # One group per line: the Gemini group, else the first one seen
            # in the usual order. Mixing groups would draw a false line, and
            # a group seen only yesterday would leave today's chart empty.
            seen_today = {
                name
                for name, series in by_group.items()
                if any(
                    observed is not None
                    and observed.astimezone(now.tzinfo).date() == now.date()
                    for observed, _used, _resets in series
                )
            }
            group = min(
                seen_today or by_group,
                key=lambda name: (
                    GROUP_ORDER.index(name)
                    if name in GROUP_ORDER
                    else len(GROUP_ORDER),
                    name,
                ),
                default=DEFAULT_GROUP,
            )
            trend = remaining_series(
                by_group.get(group, []), now.date(), now.tzinfo, now
            )
            if group != DEFAULT_GROUP:
                trend["group"] = group_label(group)
            trends[window] = trend
        return trends

    def _schedule(self, delay_ms):
        if self._closed or not self.enabled or self.repository is None:
            return
        if not self.timer.isActive() or self.timer.remainingTime() > delay_ms:
            self.timer.start(int(delay_ms))

    def tick(self):
        if self._closed or not self.enabled or self.repository is None:
            return
        deadline = monotonic() + TICK_BUDGET_SECONDS
        changed = False
        try:
            if not self._queue and self._pass is None:
                self._publish_limits()
                self._queue = self._changed_files()
                if not self._queue:
                    self._refresh(ready=True)
                    self._schedule(IDLE_INTERVAL_MS)
                    return
            while monotonic() < deadline and (self._queue or self._pass):
                if self._pass is None:
                    self._begin(*self._queue.pop(0))
                    continue
                if self._pass.read(TICK_BUDGET_BYTES):
                    self._finish_pass()
                    changed = True
        except Exception as error:  # noqa: BLE001
            log_event(
                "usage.antigravity",
                "import_failed",
                logging.WARNING,
                error_code=type(error).__name__,
            )
            self._pass = None
            changed = True
        remaining = len(self._queue) + (self._pass is not None)
        if changed or remaining != self.snapshot.import_remaining:
            self._refresh(ready=not remaining, remaining=remaining)
        self._schedule(BUSY_INTERVAL_MS if remaining else IDLE_INTERVAL_MS)

    def _changed_files(self):
        cutoff = self.repository.cutoff.timestamp()
        work = []
        recent = 0
        for path, session_id, part in transcript_files(self.config_dir):
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime < cutoff:
                continue
            recent += 1
            if recent > MAX_FILES:
                break
            if part == MAIN_PART:
                self._remember_names(path, session_id)
            file_hash = hash_identifier(str(path))
            state = self.repository.file_state(file_hash)
            idle = datetime.now().timestamp() - stat.st_mtime >= RUNNING_IDLE_SECONDS
            if (
                state is not None
                and state.size == stat.st_size
                and state.mtime_ns == stat.st_mtime_ns
                and not (state.open_turn and idle)
            ):
                continue
            work.append((path, session_id, part, file_hash, stat, state))
        return work

    def _begin(self, path, session_id, part, file_hash, stat, state):
        rewritten = state is not None and stat.st_size < state.size
        offset = 0 if state is None or rewritten else state.resume_offset
        self._pass = FilePass(path, session_id, part, offset)
        self._job = (file_hash, stat, rewritten)

    def _finish_pass(self):
        current, self._pass = self._pass, None
        if current is None:
            return
        file_hash, stat, rewritten = self._job
        idle = datetime.now().timestamp() - stat.st_mtime >= RUNNING_IDLE_SECONDS
        parts = current.finish(idle)
        if current.part == MAIN_PART:
            project_hash, _ = self._resolve_session_metadata(
                current.session_id,
                current.session_hash,
                current.path,
                current.title,
                current.project_hash,
                current.project_label,
            )
            if project_hash:
                for part in parts:
                    if not part.project_hash:
                        part.project_hash = project_hash
        open_turn = any(part.outcome == "running" for part in parts)
        self.repository.save_pass(
            file_hash,
            parts,
            FileState(stat.st_size, stat.st_mtime_ns, current.resume_offset, open_turn),
            rewritten=rewritten,
        )

    def _remember_names(self, path, session_id):
        session_hash = hash_identifier(session_id)
        if session_hash in self._named:
            return
        self._named.add(session_hash)
        try:
            size = path.stat().st_size
            head = FilePass(path, session_id, MAIN_PART, 0)
            head.read(min(size, NAME_SCAN_BYTES) or 1)
        except OSError:
            return
        project_hash, _ = self._resolve_session_metadata(
            session_id,
            session_hash,
            path,
            head.title,
            head.project_hash,
            head.project_label,
        )
        if project_hash and self.repository is not None:
            self.repository.backfill_session_project(session_hash, project_hash)

    def _resolve_session_metadata(
        self,
        session_id,
        session_hash,
        path,
        fallback_title,
        project_hash,
        project_label,
    ):
        summary_name, summary_ws = summary_metadata(session_id, self.config_dir, path)
        title = summary_name or fallback_title
        if title:
            self.titles[session_hash] = title
        if not project_hash and summary_ws:
            identity = project_identity(summary_ws)
            project_hash = identity.get("project_ref", "")
            project_label = identity.get("project_label", "")
        if project_hash and project_label:
            self.project_names[project_hash] = project_label
        return project_hash, project_label

    def set_project_query(self, search="", order="recent", offset=0, custom=None):
        del custom
        self._publish(
            project_search=str(search)[:200],
            project_order=order if order in {"recent", "name"} else "recent",
            project_offset=max(0, int(offset)),
        )
        self._refresh()

    def select_usage_project(self, key):
        self._publish(
            selected_project_key=str(key),
            conversation_offset=0,
            selected_thread_hash="",
            recent_tasks=(),
        )
        self._refresh()

    def set_conversation_query(self, search="", order="recent", offset=0):
        self._publish(
            conversation_search=str(search)[:200],
            conversation_order=order if order in {"recent", "top"} else "recent",
            conversation_offset=max(0, int(offset)),
        )
        self._refresh()

    def select_usage_conversation(self, thread_hash):
        self._publish(
            selected_thread_hash=str(thread_hash),
            task_history_search="",
            task_history_order="recent",
            task_history_limit=PAGE_SIZE,
        )
        self._refresh()

    def set_task_query(
        self, search="", order="recent", limit=PAGE_SIZE, thread_hash=None
    ):
        self._publish(
            task_history_search=str(search)[:200],
            task_history_order=order if order in ORDERS else "recent",
            task_history_limit=max(PAGE_SIZE, int(limit)),
            selected_thread_hash=str(thread_hash or self.snapshot.selected_thread_hash),
        )
        self._refresh()

    def clear_history(self):
        if self.repository is None:
            return
        self.repository.clear()
        self._load_limits(self._account)
        self._publish(
            selected_project_key="",
            selected_thread_hash="",
            history_message=t("antigravity.history_cleared"),
        )
        self._refresh()

    def _refresh(self, ready=None, remaining=None):
        if self.repository is None:
            return
        snapshot = self.snapshot
        turns = self.repository.turns()
        projects = self._projects(turns, snapshot.project_search)
        ordered = sort_projects(projects, snapshot.project_order)
        page = ordered[snapshot.project_offset : snapshot.project_offset + PAGE_SIZE]
        selected = snapshot.selected_project_key
        if selected not in {p.project_key for p in ordered}:
            selected = page[0].project_key if page else ""
        search = snapshot.conversation_search or snapshot.project_search
        if (
            not snapshot.conversation_search
            and search.casefold() in self._name(selected).casefold()
        ):
            search = ""
        conversations = self._conversations(
            [turn for turn in turns if (turn.project_hash or "none") == selected],
            search,
            snapshot.conversation_order,
        )
        offset = snapshot.conversation_offset
        tasks = ()
        has_more = False
        if snapshot.selected_thread_hash:
            records = [
                _record(turn)
                for turn in turns
                if turn.session_hash == snapshot.selected_thread_hash
            ]
            if snapshot.task_history_search:
                needle = snapshot.task_history_search.casefold()
                records = [r for r in records if needle in search_text(r)]
            records = _sort_tasks(records, snapshot.task_history_order)
            tasks = tuple(records[: snapshot.task_history_limit])
            has_more = len(records) > snapshot.task_history_limit
        observed = max((s.observed_at for s in self._latest.values()), default=None)
        changes = dict(
            projects=tuple(page),
            project_count=len(ordered),
            projects_has_more=len(ordered) > snapshot.project_offset + PAGE_SIZE,
            selected_project_key=selected,
            conversations=tuple(conversations[offset : offset + PAGE_SIZE]),
            conversations_has_more=len(conversations) > offset + PAGE_SIZE,
            recent_tasks=tasks,
            task_history_has_more=has_more,
            latest_tasks=tuple(_record(turn) for turn in turns[:20]),
            today_hourly_tokens=today_hourly_tokens(turns),
            buckets=bucket(self._latest),
            limits_observed_at=observed,
            account_hash=self._account,
        )
        changes["trend_hours"], changes["daily_tokens"] = trend_values(turns)
        changes["trend_quota"] = self._quota_trend()
        if remaining is not None:
            changes["import_remaining"] = remaining
        if ready is not None:
            changes["availability"] = (
                UsageAvailability("ready", t("antigravity.usage_ready"))
                if ready
                else UsageAvailability("importing", t("antigravity.usage_importing"))
            )
        self._publish(**changes)

    def _projects(self, turns, search):
        groups: dict[str, dict] = {}
        for turn in turns:
            key = turn.project_hash or "none"
            group = groups.setdefault(key, {"sessions": set(), "at": turn.completed_at})
            group["sessions"].add(turn.session_hash)
            group["at"] = max(group["at"], turn.completed_at)
        needle = search.casefold()
        projects = []
        for key, group in groups.items():
            name = self._name(key)
            titles = [
                self.titles.get(s, t("antigravity.default_title"))
                for s in group["sessions"]
            ]
            matched = sum(needle in title.casefold() for title in titles)
            if needle and needle not in name.casefold() and not matched:
                continue
            projects.append(
                ProjectUsageSummary(
                    key, name, len(group["sessions"]), matched, group["at"]
                )
            )
        return projects

    def _conversations(self, turns, search, order):
        groups: dict[str, list] = {}
        for turn in turns:
            groups.setdefault(turn.session_hash, []).append(turn)
        needle = search.casefold()
        rows = []
        for session, items in groups.items():
            title = self.titles.get(session, t("antigravity.default_title"))
            if needle and needle not in title.casefold():
                continue
            project = items[0].project_hash or "none"
            rows.append(
                ConversationUsage(
                    session,
                    title,
                    project,
                    self._name(project),
                    max(turn.completed_at for turn in items),
                    len(items),
                    len(items),
                    0,
                    0,
                    sum(turn.total_tokens for turn in items),
                )
            )
        if order == "top":
            rows.sort(key=lambda r: (-(r.total_tokens or 0), r.thread_hash))
        else:
            rows.sort(key=lambda r: (r.completed_at, r.thread_hash), reverse=True)
        return rows

    def _name(self, project_key):
        if project_key in {"", "none"}:
            return t("antigravity.default_project")
        return self.project_names.get(project_key, t("antigravity.default_project"))

    def _publish(self, **changes):
        self.snapshot = replace(self.snapshot, **changes)
        self.snapshot_changed.emit(self.snapshot)


def _record(turn):
    return TaskUsageRecord(
        completed_at=turn.completed_at,
        account_hash=ACCOUNT_KEY,
        thread_hash=turn.session_hash,
        outcome=turn.outcome,
        input_tokens=turn.input_tokens,
        net_new_input_tokens=turn.net_new_input_tokens,
        cached_input_tokens=turn.cached_input_tokens,
        output_tokens=turn.output_tokens,
        total_tokens=turn.total_tokens,
        model=turn.model,
        data_quality="measured",
        turn_hash=turn.turn_hash,
        quality_reason="antigravity_transcript",
    )
