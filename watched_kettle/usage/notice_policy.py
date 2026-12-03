"""Account notification policy, independent of Qt and transport."""

from watched_kettle.localization import t

import sqlite3
from datetime import timedelta

from watched_kettle.preferences.models import DEFAULT_SUMMARY_HOUR
from watched_kettle.usage.contracts import UsageRepository
from watched_kettle.usage.reset_time import REMAINING, notice_reset_text

ALERT_THRESHOLDS = (70, 90, 100)
SUMMARY_AVERAGE_DAYS = 7


def summary_message(tool, today_tokens, known):
    """``tool`` today's tokens, with the change against the average of ``known``."""
    message = t("usage.daily_summary", tool=tool, tokens=f"{today_tokens:,}")
    known = [value for value in known if value is not None]
    if known:
        average = sum(known) / len(known)
        if average:
            change = (today_tokens - average) / average * 100
            message += t(
                "message.0368",
                value0=f"{abs(change):.0f}",
                value1=t("comparison.more" if change >= 0 else "comparison.less"),
            )
    return message


def _window_label(window):
    minutes = window.window_duration_mins
    if minutes is None or minutes <= 0:
        return ""
    if minutes == 300:
        return t("message.0333")
    if minutes == 10080:
        return t("message.0334")
    if minutes % 1440 == 0:
        return t("message.0425", value0=minutes // 1440)
    if minutes % 60 == 0:
        return t("message.0426", value0=minutes // 60)
    return t("message.0423", value0=minutes)


def _codex_notice_label(bucket, window):
    limit_name = (bucket.limit_name or "").strip()
    if not limit_name or limit_name.casefold() == "codex":
        subject = "Codex"
    elif "codex" in limit_name.casefold():
        subject = limit_name
    else:
        subject = f"Codex · {limit_name}"
    duration = _window_label(window)
    return f"{subject} {duration}" if duration else subject


class UsageNoticePolicy:
    def __init__(self, repository: UsageRepository, now, local_timezone, emit, failure):
        self.repository = repository
        self._now = now
        self._local_timezone = local_timezone
        self._emit_notice = emit
        self._storage_failed = failure
        self._session_markers: set[str] = set()
        self._session_summaries: set[str] = set()
        self._last_used_percent: dict[tuple[str, str], float] = {}
        # This PC's tokens today per tool, as last seen; a rise means a task
        # finished. Not cleared on account changes: these tools have none.
        self._device_baselines: dict[str, tuple] = {}
        self.reset_display = REMAINING

    def reset(self):
        self._session_markers.clear()
        # This PC's tool summaries do not belong to the Codex account.
        self._session_summaries = {
            key for key in self._session_summaries if "|device:" in key
        }
        self._last_used_percent.clear()

    def check_thresholds(self, snapshot, buckets, alert=True):
        account_key = snapshot.account_hash or "session"
        if snapshot.account_hash:
            try:
                markers = set(self.repository.load_threshold_markers(account_key))
            except (OSError, sqlite3.DatabaseError) as error:
                self._storage_failed(error)
                markers = set()
        else:
            markers = set(self._session_markers)
        changed = False
        for bucket in buckets:
            for slot, window in (
                ("primary", bucket.primary),
                ("secondary", bucket.secondary),
            ):
                if window is None or window.used_percent is None:
                    continue
                usage_key = (bucket.limit_id, slot)
                reset_key = (
                    window.resets_at.isoformat() if window.resets_at else "unknown"
                )
                prefix = f"{account_key}|{bucket.limit_id}|{slot}|"
                obsolete = {
                    item
                    for item in markers
                    if item.startswith(prefix)
                    and not item.startswith(f"{prefix}{reset_key}|")
                }
                if obsolete:
                    markers.difference_update(obsolete)
                    changed = True
                previous = self._last_used_percent.get(usage_key)
                if previous is not None and window.used_percent < previous:
                    markers = {item for item in markers if not item.startswith(prefix)}
                    changed = True
                self._last_used_percent[usage_key] = window.used_percent
                for threshold in ALERT_THRESHOLDS:
                    if window.used_percent < threshold:
                        continue
                    marker = f"{account_key}|{bucket.limit_id}|{slot}|{reset_key}|{threshold}"
                    if marker in markers:
                        continue
                    markers.add(marker)
                    changed = True
                    if alert:
                        urgency = "high" if threshold >= 90 else "normal"
                        label = _codex_notice_label(bucket, window)
                        remaining = (
                            100.0 - window.used_percent
                            if window.remaining_percent is None
                            else window.remaining_percent
                        )
                        remaining_percent = max(0, min(100, round(remaining)))
                        text = (
                            t("message.1290", value0=label)
                            if threshold >= 100
                            else t(
                                "message.0369",
                                value0=label,
                                value1=str(remaining_percent),
                            )
                        )
                        # The system zone at conversion time, like the widget:
                        # the service's zone is a fixed offset taken at start
                        # and would be an hour off across a DST change.
                        text += notice_reset_text(
                            window.resets_at, self._now(), self.reset_display
                        )
                        self._emit_notice(text, urgency, marker, f"{prefix}{reset_key}")
        if changed:
            if snapshot.account_hash:
                try:
                    self.repository.replace_threshold_markers(account_key, markers)
                except (OSError, sqlite3.DatabaseError) as error:
                    self._storage_failed(error)
            else:
                self._session_markers = set(markers)

    def _summary_sent(self, key, today_key, session_key):
        try:
            return self.repository.was_daily_summary_sent(key, today_key)
        except (OSError, sqlite3.DatabaseError) as error:
            self._storage_failed(error)
            return session_key in self._session_summaries

    def _mark_summary_sent(self, key, today_key, session_key):
        self._session_summaries.add(session_key)
        try:
            self.repository.mark_daily_summary_sent(key, today_key, self._now())
        except (OSError, sqlite3.DatabaseError) as error:
            self._storage_failed(error)

    def daily_summary(self, snapshot, enabled, hour=DEFAULT_SUMMARY_HOUR):
        if not enabled:
            return
        local_now = self._now().astimezone(self._local_timezone)
        today_key = local_now.date().isoformat()
        summary_key = f"{today_key}|{snapshot.account_hash or 'session'}"
        if snapshot.account_hash:
            try:
                already_sent = self.repository.was_daily_summary_sent(
                    snapshot.account_hash or "session", today_key
                )
            except (OSError, sqlite3.DatabaseError) as error:
                self._storage_failed(error)
                already_sent = False
        else:
            already_sent = summary_key in self._session_summaries
        if local_now.hour < hour or already_sent:
            return
        today = next(
            (
                item
                for item in snapshot.daily_buckets
                if item.start_date == local_now.date()
            ),
            None,
        )
        if today is None or not today.tokens:
            return
        message = summary_message(
            "Codex",
            today.tokens,
            [item.tokens for item in snapshot.daily_buckets[-7:]],
        )
        if snapshot.account_hash:
            try:
                self.repository.mark_daily_summary_sent(
                    snapshot.account_hash or "session", today_key, self._now()
                )
            except (OSError, sqlite3.DatabaseError) as error:
                self._storage_failed(error)
                return
        else:
            self._session_summaries.add(summary_key)
        self._emit_notice(message, "low", f"summary:{summary_key}")

    def forget_device_baseline(self, key):
        self._device_baselines.pop(key, None)

    def device_daily_summary(self, key, tool, daily_tokens, ready, enabled, hour, emit):
        """Summarize this PC's tokens of a tool without account usage.

        ``daily_tokens`` holds (local date, tokens or None) pairs. The first
        ready snapshot only sets the baseline, so starting the app in the
        evening stays quiet until a task of that tool finishes.
        """
        if not ready:
            return
        local_now = self._now().astimezone(self._local_timezone)
        today = local_now.date()
        totals = {day: value for day, value in daily_tokens}
        current = int(totals.get(today) or 0)
        baseline = self._device_baselines.get(key)
        self._device_baselines[key] = (today, current)
        if baseline is None:
            return
        before = baseline[1] if baseline[0] == today else 0
        if current <= before or not enabled or local_now.hour < hour:
            return
        today_key = today.isoformat()
        session_key = f"{today_key}|{key}"
        if self._summary_sent(key, today_key, session_key):
            return
        message = summary_message(
            tool,
            current,
            [
                totals.get(today - timedelta(days=offset))
                for offset in range(1, SUMMARY_AVERAGE_DAYS + 1)
            ],
        )
        # The in-memory mark still keeps a failed write from repeating it today.
        self._mark_summary_sent(key, today_key, session_key)
        emit(message, "low", f"summary:{session_key}")
