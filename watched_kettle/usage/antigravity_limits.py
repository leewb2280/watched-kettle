"""Real Antigravity multi-model quota buckets, rollovers, and notices."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import re

from watched_kettle.integrations.agent_quota_rules import load_antigravity_rules
from watched_kettle.localization import t
from watched_kettle.usage.claude_code_limits import (
    LimitNotice,
    QuotaSample,
    bucket as claude_bucket,
    samples_from_payload as claude_samples_from_payload,
    tray_summary as claude_tray_summary,
)
from watched_kettle.usage.reset_time import REMAINING, notice_reset_text


LIMIT_ID = "antigravity"
LIMIT_NAME = "Antigravity"
LOCAL_ACCOUNT = "antigravity:local"
FIVE_HOUR_WINDOW = "five_hour"
SEVEN_DAY_WINDOW = "seven_day"
DEFAULT_GROUP = "gemini"
GROUP_ORDER = ("gemini", "argon", "carbon", "claude_gpt", "claude", "gpt")
GROUP_LABELS = {
    "gemini": "Gemini Model",
    "argon": "Gemini 4 Argon",
    "carbon": "Gemini 4 Carbon",
    "claude_gpt": "Claude · GPT",
    "claude": "Claude",
    "gpt": "GPT",
}
THRESHOLD_PERCENTS = (70, 90, 100)

__all__ = [
    "DEFAULT_GROUP",
    "FIVE_HOUR_WINDOW",
    "GROUP_LABELS",
    "GROUP_ORDER",
    "LIMIT_ID",
    "LIMIT_NAME",
    "LOCAL_ACCOUNT",
    "LimitNotice",
    "QuotaSample",
    "SEVEN_DAY_WINDOW",
    "THRESHOLD_PERCENTS",
    "bucket",
    "group_label",
    "is_antigravity_limit_id",
    "is_grouped_sample_window",
    "limit_id_for_group",
    "sample_window_key",
    "samples_from_payload",
    "split_sample_window",
    "threshold_notices",
    "tray_summary",
]


_ACRONYM_TOKENS = frozenset({"ai", "gpt", "oss"})


def _group_order(rules=None):
    loaded = load_antigravity_rules() if rules is None else rules
    raw_order = loaded.get("groupOrder") if isinstance(loaded, dict) else None
    if isinstance(raw_order, list):
        ordered = tuple(item for item in raw_order if isinstance(item, str) and item)
        if ordered:
            return ordered
    return GROUP_ORDER


def _format_dynamic_group_label(group):
    parts = [part for part in re.split(r"[_-]+", str(group or "").strip()) if part]
    if not parts:
        return LIMIT_NAME
    formatted = []
    for part in parts:
        lower = part.lower()
        if lower in _ACRONYM_TOKENS:
            formatted.append(lower.upper())
        elif part.isdigit():
            formatted.append(part)
        else:
            formatted.append(lower.capitalize())
    return " ".join(formatted)


def is_antigravity_limit_id(limit_id):
    text = str(limit_id or "")
    return text == LIMIT_ID or text.startswith(f"{LIMIT_ID}:")


def limit_id_for_group(group):
    return f"{LIMIT_ID}:{group}"


def group_label(group):
    rules = load_antigravity_rules()
    raw_labels = rules.get("groupLabels") if isinstance(rules, dict) else None
    if isinstance(raw_labels, dict):
        label = raw_labels.get(group)
        if isinstance(label, str) and label:
            return label
    if group in GROUP_LABELS:
        return GROUP_LABELS[group]
    return _format_dynamic_group_label(group)


def is_grouped_sample_window(window_key):
    return "|" in str(window_key or "")


def sample_window_key(group, window):
    return f"{group}|{window}"


def split_sample_window(window_key):
    text = str(window_key or "")
    if "|" in text:
        group, base = text.split("|", 1)
        return group, base
    return DEFAULT_GROUP, text


def samples_from_payload(payload, now=None):
    """Extract multi-group QuotaSamples from sanitized Antigravity rate_limits."""
    if not isinstance(payload, dict):
        return ()
    raw_buckets = payload.get("buckets")
    if not isinstance(raw_buckets, dict):
        return tuple(
            replace(sample, window=sample_window_key(DEFAULT_GROUP, sample.window))
            for sample in claude_samples_from_payload(payload, now=now)
        )
    collected_at = payload.get("collected_at")
    order = _group_order()
    ordered_groups = list(order) + sorted(
        group
        for group in raw_buckets
        if isinstance(group, str) and group and group not in order
    )
    samples = []
    for group in ordered_groups:
        entry = raw_buckets.get(group)
        if not isinstance(entry, dict):
            continue
        scoped = (
            {**entry, "collected_at": collected_at}
            if collected_at is not None
            else entry
        )
        for sample in claude_samples_from_payload(scoped, now=now):
            samples.append(
                replace(sample, window=sample_window_key(group, sample.window))
            )
    return tuple(samples)


def _window_label(window):
    if window == FIVE_HOUR_WINDOW:
        return t("message.0333")
    if window == SEVEN_DAY_WINDOW:
        return t("message.0334")
    return window


def _same_window(previous, current):
    if previous.window != current.window:
        return False
    if previous.resets_at is None or current.resets_at is None:
        return current.used_percent >= previous.used_percent - 5.0
    return abs((current.resets_at - previous.resets_at).total_seconds()) <= 120


def bucket(latest, now=None):
    """Build ordered Antigravity RateLimitBuckets per model group."""
    now = now or datetime.now(timezone.utc)
    by_group: dict[str, dict[str, QuotaSample]] = {}
    for key, sample in latest.items():
        group, base = split_sample_window(key)
        if base not in {FIVE_HOUR_WINDOW, SEVEN_DAY_WINDOW}:
            continue
        by_group.setdefault(group, {})[base] = replace(sample, window=base)

    buckets = []
    order = _group_order()
    ordered_groups = list(order) + sorted(
        group for group in by_group if group not in order
    )
    for group in ordered_groups:
        group_latest = by_group.get(group)
        if not group_latest:
            continue
        for item in claude_bucket(group_latest, now):
            buckets.append(
                replace(
                    item,
                    limit_id=limit_id_for_group(group),
                    limit_name=group_label(group),
                )
            )
    return tuple(buckets)


def threshold_notices(previous, current, now=None, reset_display=REMAINING):
    """Return a single Notice when real Antigravity usage crosses 70/90/100%."""
    if previous is None:
        return ()
    now = now or datetime.now(timezone.utc)
    if current.resets_at is not None and current.resets_at <= now:
        return ()
    prev_used = previous.used_percent if _same_window(previous, current) else 0.0
    crossed = [
        threshold
        for threshold in THRESHOLD_PERCENTS
        if prev_used < threshold <= current.used_percent
    ]
    if not crossed:
        return ()
    threshold = max(crossed)
    remaining = max(0, min(100, round(100.0 - current.used_percent)))
    reset_epoch = int(current.resets_at.timestamp()) if current.resets_at else 0
    urgency = "high" if threshold >= 90 else "normal"
    group, base_window = split_sample_window(current.window)
    label = f"{group_label(group)} {_window_label(base_window)}"
    if threshold >= 100:
        message = t("antigravity.limit_reached", value0=label)
    else:
        message = t("antigravity.limit_notice", value0=label, value1=str(remaining))
    message += notice_reset_text(current.resets_at, now, reset_display)
    return (
        LimitNotice(
            urgency=urgency,
            message=message,
            deduplication_key=f"antigravity-limit:{current.window}:{reset_epoch}:{threshold}",
            replacement_key=f"antigravity-limit:{current.window}",
        ),
    )


def tray_summary(buckets):
    """Compact tray summary using the primary Gemini bucket when available."""
    items = tuple(buckets or ())
    if not items:
        return claude_tray_summary(())
    preferred = next(
        (
            b
            for b in items
            if b.limit_id in {LIMIT_ID, limit_id_for_group(DEFAULT_GROUP)}
        ),
        items[0],
    )
    return claude_tray_summary((preferred,))
