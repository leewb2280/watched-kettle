"""Plain widget state for the Qt Quick usage widget; no Qt types.

The widget shows Codex and Claude Code side by side. Each provider row names
its tighter (or chosen) limit, the other limit, and how fresh the values are.
"""

from __future__ import annotations

from watched_kettle.localization import t

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from watched_kettle.integrations.agent_quota_rules import load_antigravity_rules
from watched_kettle.usage.antigravity_limits import (
    DEFAULT_GROUP as ANTIGRAVITY_DEFAULT_GROUP,
    LIMIT_ID as ANTIGRAVITY_LIMIT_ID,
    is_antigravity_limit_id,
)
from watched_kettle.usage.claude_code_limits import LIMIT_ID as CLAUDE_CODE_LIMIT_ID
from watched_kettle.usage.reset_time import REMAINING, widget_reset_text
from watched_kettle.usage.widget_presentation import compact_token_text

CODEX_LIMIT_ID = "codex"
EMPHASIS_CHOICES = ("auto", "five_hour", "seven_day")
STALE_MINUTES = 15
LOW_PERCENT = 30
CRITICAL_PERCENT = 10
WEEK_MINUTES = 7 * 24 * 60
_EMPHASIS_MINUTES = {"five_hour": 300, "seven_day": WEEK_MINUTES}
_MAX_DYNAMIC_WIDGET_PREFIX_LENGTH = 12
_LOADING = {"starting", "checking"}
_OFFLINE = {"offline", "error"}
_NO_ACCOUNT = {"signed_out", "unsupported_auth"}


@dataclass(frozen=True)
class _LimitCandidate:
    bucket_index: int
    slot_index: int
    is_non_default: int
    bucket: Any
    slot: str
    window: Any
    item: dict


def limit_level(remaining):
    if remaining is None:
        return "unknown"
    if remaining < CRITICAL_PERCENT:
        return "critical"
    if remaining < LOW_PERCENT:
        return "low"
    return "ok"


def duration_label(minutes):
    if minutes is None:
        return t("message.0412")
    if minutes == WEEK_MINUTES:
        return t("message.0334")
    if minutes % 1440 == 0:
        return t("message.0425", value0=minutes // 1440)
    if minutes % 60 == 0:
        return t("message.0426", value0=minutes // 60)
    return t("message.0423", value0=minutes)


def age_text(observed_at, now):
    """Return (text, stale) for when a provider's limits were last seen."""
    if observed_at is None:
        return "", False
    minutes = max(0, int((now - observed_at).total_seconds() // 60))
    if minutes < 2:
        return t("message.0430"), False
    if minutes < 60:
        return t("message.0431", value0=minutes), minutes >= STALE_MINUTES
    return t("message.0429", value0=minutes // 60), True


def _short_antigravity_label(group, limit_name):
    short_labels = load_antigravity_rules().get("widgetShortLabels")
    if isinstance(short_labels, dict):
        mapped = short_labels.get(group)
        if isinstance(mapped, str) and mapped.strip():
            return mapped.strip()
    raw = str(limit_name or "").strip()
    if not raw or raw == "Antigravity":
        raw = group.replace("_", " ").replace("-", " ").strip().title() or group
    if raw.casefold().startswith("gemini 4 "):
        stripped = raw[len("gemini 4 ") :].strip()
        if stripped:
            raw = stripped
    if len(raw) > _MAX_DYNAMIC_WIDGET_PREFIX_LENGTH:
        raw = raw[:_MAX_DYNAMIC_WIDGET_PREFIX_LENGTH].rstrip()
    return raw or group[:_MAX_DYNAMIC_WIDGET_PREFIX_LENGTH]


def _bucket_prefix(provider_key, bucket):
    limit_id = str(getattr(bucket, "limit_id", "") or "")
    if provider_key == "antigravity":
        if limit_id == ANTIGRAVITY_LIMIT_ID:
            return _short_antigravity_label(
                ANTIGRAVITY_DEFAULT_GROUP, getattr(bucket, "limit_name", None)
            )
        if limit_id.startswith(f"{ANTIGRAVITY_LIMIT_ID}:"):
            group = limit_id.split(":", 1)[1]
            return _short_antigravity_label(group, getattr(bucket, "limit_name", None))
        return getattr(bucket, "limit_name", None) or limit_id
    if provider_key == "codex" and limit_id != CODEX_LIMIT_ID:
        return getattr(bucket, "limit_name", None) or limit_id
    if provider_key == "claude_code" and limit_id != CLAUDE_CODE_LIMIT_ID:
        return getattr(bucket, "limit_name", None) or limit_id
    return ""


def _is_default_bucket(provider_key, limit_id):
    if provider_key == "codex":
        return limit_id == CODEX_LIMIT_ID
    if provider_key == "claude_code":
        return limit_id == CLAUDE_CODE_LIMIT_ID
    if provider_key == "antigravity":
        return limit_id in {
            ANTIGRAVITY_LIMIT_ID,
            f"{ANTIGRAVITY_LIMIT_ID}:{ANTIGRAVITY_DEFAULT_GROUP}",
        }
    return False


def _matches_target(provider_key, bucket_limit_id, slot, target):
    if target == f"{bucket_limit_id}|{slot}":
        return True
    if provider_key == "antigravity" and bucket_limit_id == ANTIGRAVITY_LIMIT_ID:
        return target == f"{ANTIGRAVITY_LIMIT_ID}:{ANTIGRAVITY_DEFAULT_GROUP}|{slot}"
    return False


def _limit(window, now, reset_display=REMAINING, prefix=""):
    if window is None or window.remaining_percent is None:
        return None
    remaining = max(0, min(100, round(window.remaining_percent)))
    base_label = duration_label(window.window_duration_mins)
    label = (
        t("widget.emphasis_group_label", group=prefix, label=base_label)
        if prefix
        else base_label
    )
    mark = t("widget.estimated") if window.estimated else ""
    reset_text = widget_reset_text(window.resets_at, now, reset_display)
    level = limit_level(remaining)
    return {
        "label": label,
        "labelLimitText": t("widget.label_remaining", label=label + mark),
        "remainingText": t(
            "widget.remaining_value", label=label, percent=f"{remaining}%{mark}"
        ),
        "resetText": reset_text,
        # The smaller line shows its reset only once that limit runs low.
        "lowResetText": reset_text if level in ("low", "critical") else "",
        "remaining": remaining,
        "level": level,
        "estimated": window.estimated,
        "estimateMark": t("widget.estimated"),
    }


def _choose_limit(provider_key, buckets, emphasis, auto_excluded, now, reset_display):
    candidates: list[_LimitCandidate] = []
    for bucket_index, bucket in enumerate(buckets):
        if bucket is None:
            continue
        prefix = _bucket_prefix(provider_key, bucket)
        non_default = 0 if _is_default_bucket(provider_key, bucket.limit_id) else 1
        for slot_index, (slot, window) in enumerate(
            (("primary", bucket.primary), ("secondary", bucket.secondary))
        ):
            item = _limit(window, now, reset_display, prefix=prefix)
            if item is not None:
                candidates.append(
                    _LimitCandidate(
                        bucket_index=bucket_index,
                        slot_index=slot_index,
                        is_non_default=non_default,
                        bucket=bucket,
                        slot=slot,
                        window=window,
                        item=item,
                    )
                )
    if not candidates:
        return None

    chosen = None
    target = str(emphasis or "auto").strip()
    if "|" in target:
        chosen = next(
            (
                c
                for c in candidates
                if _matches_target(provider_key, c.bucket.limit_id, c.slot, target)
            ),
            None,
        )
    if chosen is None and target in _EMPHASIS_MINUTES:
        wanted = _EMPHASIS_MINUTES[target]
        matching = [c for c in candidates if c.window.window_duration_mins == wanted]
        if matching:
            chosen = min(
                matching,
                key=lambda c: (
                    c.item["remaining"],
                    c.is_non_default,
                    c.bucket_index,
                    c.slot_index,
                ),
            )
    if chosen is None:
        excluded = set(auto_excluded or ())
        pool = [
            c
            for c in candidates
            if not any(
                _matches_target(provider_key, c.bucket.limit_id, c.slot, key)
                for key in excluded
            )
        ]
        if not pool:
            pool = candidates
        chosen = min(
            pool,
            key=lambda c: (
                c.item["remaining"],
                c.is_non_default,
                c.bucket_index,
                c.slot_index,
            ),
        )
    return chosen


def codex_emphasis(preferences):
    """The widget's Codex emphasis mode and auto-excluded limits."""
    providers = getattr(preferences, "load_usage_widget_emphasis_providers", None)
    excluded = getattr(preferences, "load_usage_widget_auto_excluded", None)
    mode = (providers() if providers is not None else {}).get("codex")
    skipped = (excluded() if excluded is not None else {}).get("codex")
    return str(mode or "auto"), tuple(skipped or ())


def emphasized_limit_key(provider_key, buckets, emphasis, auto_excluded=()):
    """The ``limit_id|slot`` the widget emphasizes, or "" without limits.

    The usage page charts the same limit, so both follow this one rule.
    """
    if provider_key == "codex":
        buckets = [
            bucket
            for bucket in buckets
            if not _is_claude_code_limit_id(bucket.limit_id)
            and not is_antigravity_limit_id(bucket.limit_id)
        ]
    chosen = _choose_limit(
        provider_key,
        buckets,
        emphasis,
        auto_excluded,
        datetime.now(timezone.utc),
        REMAINING,
    )
    return f"{chosen.bucket.limit_id}|{chosen.slot}" if chosen is not None else ""


def _ordered_limits(
    provider_key, buckets, emphasis, auto_excluded, now, reset_display=REMAINING
):
    chosen = _choose_limit(
        provider_key, buckets, emphasis, auto_excluded, now, reset_display
    )
    if chosen is None:
        return None, None
    other_window = (
        chosen.bucket.secondary if chosen.slot == "primary" else chosen.bucket.primary
    )
    other = _limit(other_window, now, reset_display)
    return chosen.item, other


def today_flow(hours, hour_range=(0, 24)):
    """Bars for one provider's tokens today; None marks an unobserved hour."""
    hours = list(hours or ())
    if len(hours) != 24 or all(value is None for value in hours):
        return None
    start, end = hour_range
    shown = hours[start:end]
    peak = max((value or 0) for value in shown) or 1
    total = sum(value or 0 for value in hours)
    return {
        "total": compact_token_text(total),
        "bars": [-1 if value is None else round(value / peak, 3) for value in shown],
    }


def _provider(
    key,
    name,
    buckets,
    emphasis,
    auto_excluded,
    now,
    observed_at,
    state,
    activity,
    reset_display=REMAINING,
    show_age=True,
):
    main, other = _ordered_limits(
        key, buckets, emphasis, auto_excluded, now, reset_display
    )
    age, stale = age_text(observed_at, now) if main else ("", False)
    if not show_age:
        age = ""
    if main is None and state == "ok":
        state = "no_limits"
    return {
        "labels": {
            name: t("widget." + name)
            for name in (
                "loading",
                "offline",
                "no_account",
                "no_limits",
                "terminal_limits",
            )
        },
        "noTasksText": t("widget.no_tasks"),
        "workingText": t("widget.working_count", count=int(activity.get("running", 0))),
        "attentionText": t(
            "widget.attention_count", count=int(activity.get("attention", 0))
        ),
        "key": key,
        "name": name,
        "state": "stale" if state == "ok" and stale else state,
        "main": main,
        "other": other,
        "age": age,
        "sampleText": t("widget.sample_age", age=age) if age else "",
        "running": int(activity.get("running", 0)),
        "attention": int(activity.get("attention", 0)),
    }


def _is_claude_code_limit_id(limit_id):
    text = str(limit_id or "")
    return text == CLAUDE_CODE_LIMIT_ID or text.startswith(f"{CLAUDE_CODE_LIMIT_ID}:")


def codex_seen(snapshot):
    """Whether Codex limits or a Codex account were ever seen on this PC."""
    return any(
        not _is_claude_code_limit_id(bucket.limit_id)
        and not is_antigravity_limit_id(bucket.limit_id)
        for bucket in snapshot.buckets
    ) or bool(snapshot.account_hash)


def widget_state(
    snapshot,
    *,
    emphasis="auto",
    provider_emphases=None,
    provider_auto_excluded=None,
    claude_code_enabled=None,
    claude_code_observed_at=None,
    antigravity_enabled=None,
    antigravity_observed_at=None,
    activity=None,
    tasks_visible=True,
    today=False,
    hour_range=(0, 24),
    claude_code_hourly=(),
    antigravity_hourly=(),
    reset_display=REMAINING,
    now=None,
):
    """Describe each provider the widget should show, in display order.

    ``snapshot`` is the usage view model snapshot whose buckets already include
    the Claude Code limits. ``activity`` maps provider keys to running and
    attention counts. ``reset_display`` picks time left or the clock time for
    each reset. ``tasks_visible`` controls activity presentation only;
    hiding it does not reset the source activity. A provider that is off and has
    nothing to show takes no room.
    """
    now = now or datetime.now(timezone.utc)
    emphasis = emphasis if emphasis in EMPHASIS_CHOICES else "auto"
    per_provider = provider_emphases or {}
    excluded_map = provider_auto_excluded or {}
    activity = (activity or {}) if tasks_visible else {}
    providers = []

    availability = getattr(snapshot.availability, "state", "")
    codex_buckets = [
        bucket
        for bucket in snapshot.buckets
        if not _is_claude_code_limit_id(bucket.limit_id)
        and not is_antigravity_limit_id(bucket.limit_id)
    ]
    if availability != "disabled" and codex_seen(snapshot):
        if codex_buckets:
            state = "ok"
        elif availability in _LOADING:
            state = "loading"
        elif availability in _OFFLINE:
            state = "offline"
        elif availability in _NO_ACCOUNT:
            state = "no_account"
        else:
            state = "ok"
        observed = snapshot.last_updated_at or snapshot.last_sample_at
        row = _provider(
            "codex",
            "Codex",
            codex_buckets,
            per_provider.get("codex", emphasis),
            excluded_map.get("codex", ()),
            now,
            observed,
            state,
            activity.get("codex", {}),
            reset_display,
        )
        if today:
            row["today"] = today_flow(
                [bucket.tokens for bucket in snapshot.hourly_activity], hour_range
            )
        providers.append(row)

    claude_buckets = [
        bucket
        for bucket in snapshot.buckets
        if _is_claude_code_limit_id(bucket.limit_id)
    ]
    claude_activity = activity.get("claude_code", {})
    if claude_code_enabled is not False and (claude_buckets or claude_code_enabled):
        # Claude Code limits arrive only while terminal Claude Code runs, so an
        # hours-old sample is normal: old values stay grey, without the age.
        row = _provider(
            "claude_code",
            "Claude Code",
            claude_buckets,
            per_provider.get("claude_code", emphasis),
            excluded_map.get("claude_code", ()),
            now,
            claude_code_observed_at,
            "ok",
            claude_activity,
            reset_display,
            show_age=False,
        )
        if today:
            # Hours with no finished turn are zero, not unobserved: the
            # transcripts cover the whole day.
            row["today"] = today_flow(claude_code_hourly, hour_range)
        providers.append(row)

    ag_buckets = [
        bucket
        for bucket in snapshot.buckets
        if is_antigravity_limit_id(bucket.limit_id)
    ]
    antigravity_activity = activity.get("antigravity", {})
    if antigravity_enabled is not False and (ag_buckets or antigravity_enabled):
        row = _provider(
            "antigravity",
            "Antigravity",
            ag_buckets,
            per_provider.get("antigravity", emphasis),
            excluded_map.get("antigravity", ()),
            now,
            antigravity_observed_at,
            "ok",
            antigravity_activity,
            reset_display,
            show_age=False,
        )
        if today:
            row["today"] = today_flow(antigravity_hourly, hour_range)
        providers.append(row)
    return {
        "providers": providers,
        "empty": not providers,
        "today": bool(today),
        "tasksVisible": bool(tasks_visible),
    }
