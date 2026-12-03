"""Parse Antigravity statusLine JSON and relay real quota samples safely.

The hook bridge imports this module, so it stays free of Qt, dataclasses,
inspect, babel, and watched_kettle.localization (ADR 0004).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from math import isfinite
import os
from pathlib import Path
import re
import subprocess
import time

from watched_kettle.integrations.agent_quota_rules import (
    default_antigravity_rules,
    load_antigravity_rules,
)
from watched_kettle.integrations.codex_hooks import _safe_id, sanitize_pet_event


STATUS_LINE_EVENT = "rate_limits"
MAX_STATUS_LINE_BYTES = 256 * 1024
_MAX_ANTIGRAVITY_BUCKETS = 12
_FIVE_HOUR_MAX_SECONDS = 6 * 3600
_ORIGINAL_TIMEOUT_SECONDS = 2.0
_FIVE_HOUR_HINTS = frozenset({"5h", "5hour", "five", "hour"})
_SEVEN_DAY_HINTS = frozenset({"7d", "7day", "seven", "week", "weekly"})
_WINDOW_STRIP_TOKENS = frozenset(
    {
        "5h",
        "5hour",
        "five",
        "hour",
        "7d",
        "7day",
        "seven",
        "week",
        "weekly",
        "rolling",
        "daily",
        "limit",
        "quota",
    }
)
_GROUP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_:-]{0,31}$")
_CLAUDE_HINTS = frozenset({"claude", "opus", "sonnet", "haiku", "anthropic"})
_GPT_HINTS = frozenset({"gpt", "openai", "codex", "oss"})
_FAMILY_HINTS = frozenset(
    {
        "gemini",
        "hydrogen",
        "argon",
        "carbon",
        "flash",
        "pro",
        "claude",
        "opus",
        "sonnet",
        "haiku",
        "gpt",
        "codex",
    }
)


def _finite_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except TypeError, ValueError, OverflowError:
        return None
    return number if isfinite(number) else None


def _token_list(text: object) -> list[str]:
    return [part for part in re.split(r"[^a-z0-9]+", str(text or "").lower()) if part]


def _tokens(text: object) -> set[str]:
    return set(_token_list(text))


def _string_list(rules: dict[str, object], field: str) -> list[str]:
    raw = rules.get(field)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str) and item]


def _extract_quota_container(
    payload: dict[str, object],
    rules: dict[str, object],
) -> dict[object, object] | None:
    keys = _string_list(rules, "quotaContainerKeys") or ["quota", "quotas"]
    for key in keys:
        candidate = payload.get(key)
        if isinstance(candidate, dict) and candidate:
            return candidate
    return None


def _parse_reset_epoch(entry, collected_at):
    reset_time = entry.get("reset_time")
    if isinstance(reset_time, (int, float)) and not isinstance(reset_time, bool):
        epoch = _finite_number(reset_time)
        if epoch is not None and epoch > 0:
            return int(epoch)
    elif isinstance(reset_time, str) and reset_time.strip():
        raw = reset_time.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            epoch = int(parsed.timestamp())
            if epoch > 0:
                return epoch

    reset_in = _finite_number(entry.get("reset_in_seconds"))
    if reset_in is not None and reset_in >= 0:
        epoch = int(collected_at + reset_in)
        if epoch > 0:
            return epoch
    return None


def _used_percent(
    entry: dict[object, object],
    rules: dict[str, object] | None = None,
) -> float | None:
    active_rules = rules if rules is not None else default_antigravity_rules()
    for key in _string_list(active_rules, "remainingFractionKeys"):
        fraction = _finite_number(entry.get(key))
        if fraction is not None and 0.0 <= fraction <= 1.0:
            return round((1.0 - fraction) * 100.0, 2)
    for key in _string_list(active_rules, "remainingPercentKeys"):
        remaining = _finite_number(entry.get(key))
        if remaining is not None:
            clamped = min(100.0, max(0.0, remaining))
            return round(100.0 - clamped, 2)
    for key in _string_list(active_rules, "usedPercentKeys"):
        used = _finite_number(entry.get(key))
        if used is not None:
            return round(min(100.0, max(0.0, used)), 2)
    return None


def _window_kind(bucket_id, entry, reset_epoch, collected_at):
    parts = _tokens(bucket_id)
    if (
        parts & _FIVE_HOUR_HINTS
        or "5-hour" in bucket_id.lower()
        or "five_hour" in bucket_id.lower()
    ):
        return "five_hour"
    if (
        parts & _SEVEN_DAY_HINTS
        or "7-day" in bucket_id.lower()
        or "seven_day" in bucket_id.lower()
    ):
        return "seven_day"

    reset_in = _finite_number(entry.get("reset_in_seconds"))
    duration = reset_in if reset_in is not None and reset_in > 0 else None
    if duration is None and reset_epoch is not None and reset_epoch > collected_at:
        duration = float(reset_epoch - collected_at)
    if duration is None:
        return None
    if duration <= _FIVE_HOUR_MAX_SECONDS:
        return "five_hour"
    return "seven_day"


def _active_family_tokens(model):
    if isinstance(model, str):
        return _tokens(model) & _FAMILY_HINTS
    if isinstance(model, dict):
        combined = f"{model.get('id') or ''} {model.get('display_name') or ''}"
        return _tokens(combined) & _FAMILY_HINTS
    return set()


def _resolve_alias(candidate: str, aliases: dict[str, str]) -> str:
    seen: set[str] = set()
    current = candidate
    while current in aliases and current not in seen:
        seen.add(current)
        current = aliases[current]
    return current


def _stripped_model_tokens(token_list: list[str]) -> list[str]:
    remaining: list[str] = []
    total = len(token_list)
    for idx, token in enumerate(token_list):
        if token in _WINDOW_STRIP_TOKENS:
            continue
        next_token = token_list[idx + 1] if idx + 1 < total else ""
        if token == "5" and next_token == "hour":
            continue
        if token == "7" and next_token == "day":
            continue
        remaining.append(token)
    if remaining[:2] == ["gemini", "4"]:
        remaining = remaining[2:]
    elif remaining[:1] == ["4"] and len(remaining) > 1:
        remaining = remaining[1:]
    return remaining


def _classify_bucket_group(
    bucket_id: str,
    rules: dict[str, object] | None = None,
) -> str:
    active_rules = rules if rules is not None else default_antigravity_rules()
    raw_aliases = active_rules.get("groupAliases")
    aliases: dict[str, str] = (
        {
            k: v
            for k, v in raw_aliases.items()
            if isinstance(k, str) and isinstance(v, str)
        }
        if isinstance(raw_aliases, dict)
        else {}
    )
    third_party_hints = _string_list(active_rules, "thirdPartyHints")

    lower = bucket_id.lower()
    token_list = _token_list(bucket_id)
    tokens = set(token_list)
    raw_joined = "_".join(token_list)

    if lower in aliases:
        return _resolve_alias(lower, aliases)
    if raw_joined in aliases:
        return _resolve_alias(raw_joined, aliases)

    stripped = _stripped_model_tokens(token_list)
    stripped_joined = "_".join(stripped)
    if stripped_joined and stripped_joined in aliases:
        return _resolve_alias(stripped_joined, aliases)

    for token in token_list:
        if (
            token not in {"gemini", "4"}
            and token not in _WINDOW_STRIP_TOKENS
            and token in aliases
        ):
            return _resolve_alias(token, aliases)

    if any(
        hint in tokens or (len(hint) > 2 and hint in lower)
        for hint in third_party_hints
    ):
        return _resolve_alias("claude_gpt", aliases)

    if "argon" in tokens or "argon" in lower:
        return _resolve_alias("argon", aliases)
    if "carbon" in tokens or "carbon" in lower:
        return _resolve_alias("carbon", aliases)

    has_claude = bool(tokens & _CLAUDE_HINTS) or any(
        word in lower for word in _CLAUDE_HINTS
    )
    has_gpt = bool(tokens & _GPT_HINTS) or any(word in lower for word in _GPT_HINTS)
    if has_claude and has_gpt:
        return _resolve_alias("claude_gpt", aliases)
    if has_claude:
        return _resolve_alias("claude", aliases)
    if has_gpt:
        return _resolve_alias("gpt", aliases)

    candidate = stripped_joined[:32].strip("_-")
    if not candidate or _GROUP_KEY_RE.fullmatch(candidate) is None:
        candidate = "gemini"
    return _resolve_alias(candidate, aliases)


def _select_grouped_windows(
    quota: dict[object, object],
    model: object,
    collected_at: float,
    rules: dict[str, object] | None = None,
) -> dict[str, dict[str, tuple[float, int | None]]]:
    active_rules = rules if rules is not None else default_antigravity_rules()
    family_tokens = _active_family_tokens(model)
    best: dict[tuple[str, str], tuple[tuple[int, float, str], float, int | None]] = {}
    for bucket_id, entry in quota.items():
        if not isinstance(bucket_id, str) or not isinstance(entry, dict):
            continue
        if entry.get("disabled") is True:
            continue
        used = _used_percent(entry, active_rules)
        if used is None:
            continue
        reset_epoch = _parse_reset_epoch(entry, collected_at)
        kind = _window_kind(bucket_id, entry, reset_epoch, collected_at)
        if kind is None:
            continue
        group = _classify_bucket_group(bucket_id, active_rules)
        bucket_tokens = _tokens(bucket_id) & _FAMILY_HINTS
        matches_model = 0 if (family_tokens and bucket_tokens & family_tokens) else 1
        score = (matches_model, -used, bucket_id)
        key = (group, kind)
        current = best.get(key)
        if current is None or score < current[0]:
            best[key] = (score, used, reset_epoch)

    grouped: dict[str, dict[str, tuple[float, int | None]]] = {}
    for (group, kind), value in best.items():
        grouped.setdefault(group, {})[kind] = (value[1], value[2])
    return grouped


def _ordered_groups(
    grouped: dict[str, dict[str, tuple[float, int | None]]],
    rules: dict[str, object],
) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for group in _string_list(rules, "groupOrder"):
        if group in grouped and group not in seen:
            seen.add(group)
            ordered.append(group)
    for group in sorted(grouped):
        if group not in seen:
            seen.add(group)
            ordered.append(group)
    return ordered[:_MAX_ANTIGRAVITY_BUCKETS]


def normalize_antigravity_status_line(payload, collected_at=None):
    """Extract real Antigravity quota percentages and resets per model group."""
    if not isinstance(payload, dict):
        return None
    rules = load_antigravity_rules()
    quota = _extract_quota_container(payload, rules)
    if quota is None:
        return None
    now = time.time() if collected_at is None else float(collected_at)
    grouped = _select_grouped_windows(quota, payload.get("model"), now, rules)
    if not grouped:
        return None

    session_id = _safe_id(
        payload.get("session_id") or payload.get("conversation_id"),
        fallback="default",
    )
    buckets: dict[str, dict[str, int | float]] = {}
    for group in _ordered_groups(grouped, rules):
        windows = grouped.get(group)
        if not windows:
            continue
        entry: dict[str, int | float] = {}
        for kind in ("five_hour", "seven_day"):
            if kind in windows:
                used, reset_at = windows[kind]
                entry[f"{kind}_percent"] = used
                if reset_at is not None:
                    entry[f"{kind}_resets_at"] = reset_at
        if entry:
            buckets[group] = entry
    while buckets:
        raw = {
            "source": "antigravity",
            "event": STATUS_LINE_EVENT,
            "session_id": session_id,
            "collected_at": now,
            "buckets": dict(buckets),
        }
        sanitized = sanitize_pet_event(raw)
        if sanitized is not None:
            return sanitized
        last_group = next(reversed(buckets))
        del buckets[last_group]
    return None


def read_original_status_line(sidecar_path):
    """Return the preserved user statusLine entry from the sidecar JSON, or None."""
    path = Path(sidecar_path)
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError, UnicodeDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    original = data.get("original")
    if isinstance(original, dict):
        command = original.get("command")
        if isinstance(command, str) and command.strip():
            return original
    if isinstance(original, str) and original.strip():
        return original
    return None


def _system_cmd_path():
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    candidate = Path(root) / "System32" / "cmd.exe"
    return str(candidate) if candidate.is_file() else "cmd.exe"


def run_original_status_line(original, raw_stdin, timeout=_ORIGINAL_TIMEOUT_SECONDS):
    """Forward raw statusLine stdin JSON to a previously configured command."""
    if isinstance(original, dict):
        command = original.get("command")
    elif isinstance(original, str):
        command = original
    else:
        return b""
    if not isinstance(command, str) or not command.strip():
        return b""

    if os.name == "nt":
        args = [_system_cmd_path(), "/d", "/s", "/c", command]
    else:
        args = ["sh", "-c", command]
    try:
        completed = subprocess.run(
            args,
            input=raw_stdin,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return b""
    if completed.returncode != 0:
        return b""
    return completed.stdout or b""
