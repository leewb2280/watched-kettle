"""Built-in and cached agent quota parsing/display rules (ADR 0004 safe).

The hook bridge imports this module on every statusLine refresh, so it uses
only lightweight standard-library modules and never touches Qt, dataclasses,
inspect, babel, localization, or networking.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

SCHEMA_VERSION = 1
MAX_RULES_BYTES = 64 * 1024
RULES_FILENAME = "agent-quota-rules.json"

_APPLICATION_ID = "WatchedKettle"
_MAX_KEY_LIST_ITEMS = 16
_MAX_GROUP_LIST_ITEMS = 32
_MAX_DICT_ITEMS = 64
_MAX_LABEL_LENGTH = 48
_MAX_SHORT_LABEL_LENGTH = 24

_FIELD_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_GROUP_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_UNSAFE_LABEL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f<>]")

_KEY_LIST_FIELDS = (
    "quotaContainerKeys",
    "remainingFractionKeys",
    "remainingPercentKeys",
    "usedPercentKeys",
)
_GROUP_LIST_FIELDS = ("thirdPartyHints", "groupOrder")
_LABEL_DICT_FIELDS = (
    ("groupLabels", _MAX_LABEL_LENGTH),
    ("widgetShortLabels", _MAX_SHORT_LABEL_LENGTH),
)

_DEFAULT_ANTIGRAVITY_RULES: dict[str, object] = {
    "quotaContainerKeys": ["quota", "quotas"],
    "remainingFractionKeys": ["remaining_fraction", "remaining_amount"],
    "remainingPercentKeys": ["remaining_percent", "remaining_percentage"],
    "usedPercentKeys": ["used_percentage", "used_percent"],
    "thirdPartyHints": ["3p", "third_party", "anthropic_openai", "other_models"],
    "groupOrder": ["gemini", "argon", "carbon", "claude_gpt", "claude", "gpt"],
    "groupAliases": {
        "3p": "claude_gpt",
    },
    "groupLabels": {
        "gemini": "Gemini Model",
        "argon": "Gemini 4 Argon",
        "carbon": "Gemini 4 Carbon",
        "claude_gpt": "Claude · GPT",
        "claude": "Claude",
        "gpt": "GPT",
    },
    "widgetShortLabels": {
        "gemini": "Gemini",
        "argon": "Argon",
        "carbon": "Carbon",
        "claude_gpt": "Claude·GPT",
        "claude": "Claude",
        "gpt": "GPT",
    },
}

# Lightweight in-process cache keyed by resolved path string -> (mtime_ns, size, rules).
_RULES_CACHE: dict[str, tuple[int, int, dict[str, object]]] = {}

__all__ = [
    "MAX_RULES_BYTES",
    "RULES_FILENAME",
    "SCHEMA_VERSION",
    "default_antigravity_rules",
    "default_rules_cache_path",
    "load_antigravity_rules",
    "save_cached_rules",
    "validate_rules_payload",
]


def _copy_antigravity_rules(rules: dict[str, object]) -> dict[str, object]:
    copied: dict[str, object] = {}
    for key, value in rules.items():
        if isinstance(value, list):
            copied[key] = list(value)
        elif isinstance(value, dict):
            copied[key] = dict(value)
        else:
            copied[key] = value
    return copied


def default_antigravity_rules() -> dict[str, object]:
    """Return a fresh copy of the built-in Antigravity quota rules."""
    return _copy_antigravity_rules(_DEFAULT_ANTIGRAVITY_RULES)


def default_rules_cache_path() -> Path:
    """Return the local runtime cache path for agent quota rules."""
    override = os.environ.get("WATCHED_KETTLE_QUOTA_RULES_PATH", "").strip()
    if override:
        return Path(override)
    spool = sys.modules.get("watched_kettle.integrations.codex_spool")
    runtime_root = None
    if spool is not None:
        runtime_root = getattr(spool, "DEFAULT_USER_RUNTIME_ROOT", None)
    if runtime_root is not None:
        return Path(runtime_root) / RULES_FILENAME
    local_app_data = os.environ.get("LOCALAPPDATA") or str(
        Path.home() / "AppData" / "Local"
    )
    return Path(local_app_data) / _APPLICATION_ID / "runtime" / RULES_FILENAME


def _validate_string_list(
    value: object,
    pattern: re.Pattern[str],
    max_items: int,
) -> list[str] | None:
    if not isinstance(value, list) or not (1 <= len(value) <= max_items):
        return None
    normalized: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or pattern.fullmatch(item) is None:
            return None
        if item not in seen:
            seen.add(item)
            normalized.append(item)
    return normalized


def _validate_aliases(value: object) -> dict[str, str] | None:
    if not isinstance(value, dict) or len(value) > _MAX_DICT_ITEMS:
        return None
    aliases: dict[str, str] = {}
    for key, target in value.items():
        if not isinstance(key, str) or _GROUP_TOKEN_RE.fullmatch(key) is None:
            return None
        if not isinstance(target, str) or _GROUP_TOKEN_RE.fullmatch(target) is None:
            return None
        aliases[key] = target
    return aliases


def _validate_labels(value: object, max_length: int) -> dict[str, str] | None:
    if not isinstance(value, dict) or len(value) > _MAX_DICT_ITEMS:
        return None
    labels: dict[str, str] = {}
    for key, label in value.items():
        if not isinstance(key, str) or _GROUP_TOKEN_RE.fullmatch(key) is None:
            return None
        if not isinstance(label, str):
            return None
        cleaned = label.strip()
        if not (1 <= len(cleaned) <= max_length):
            return None
        if _UNSAFE_LABEL_CHARS_RE.search(cleaned) is not None:
            return None
        labels[key] = cleaned
    return labels


def validate_rules_payload(raw: object) -> dict[str, object] | None:
    """Validate a raw rules JSON object and merge it with schema v1 defaults."""
    if not isinstance(raw, dict):
        return None
    schema_version = raw.get("schemaVersion")
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != SCHEMA_VERSION
    ):
        return None

    revision = raw.get("revision", 1)
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        return None

    raw_antigravity = raw.get("antigravity")
    if not isinstance(raw_antigravity, dict):
        return None

    merged = default_antigravity_rules()

    for field in _KEY_LIST_FIELDS:
        if field in raw_antigravity:
            validated_list = _validate_string_list(
                raw_antigravity[field],
                _FIELD_KEY_RE,
                _MAX_KEY_LIST_ITEMS,
            )
            if validated_list is None:
                return None
            merged[field] = validated_list

    for field in _GROUP_LIST_FIELDS:
        if field in raw_antigravity:
            validated_list = _validate_string_list(
                raw_antigravity[field],
                _GROUP_TOKEN_RE,
                _MAX_GROUP_LIST_ITEMS,
            )
            if validated_list is None:
                return None
            merged[field] = validated_list

    if "groupAliases" in raw_antigravity:
        validated_aliases = _validate_aliases(raw_antigravity["groupAliases"])
        if validated_aliases is None:
            return None
        base_aliases = merged["groupAliases"]
        if isinstance(base_aliases, dict):
            merged["groupAliases"] = {**base_aliases, **validated_aliases}

    for field, max_length in _LABEL_DICT_FIELDS:
        if field in raw_antigravity:
            validated_labels = _validate_labels(raw_antigravity[field], max_length)
            if validated_labels is None:
                return None
            base_labels = merged[field]
            if isinstance(base_labels, dict):
                merged[field] = {**base_labels, **validated_labels}

    return {
        "schemaVersion": SCHEMA_VERSION,
        "revision": revision,
        "antigravity": merged,
    }


def _reject_json_constant(value: str) -> object:
    raise ValueError(f"unsupported JSON constant: {value}")


def _decode_and_validate_bytes(raw_bytes: bytes) -> dict[str, object] | None:
    if not raw_bytes or len(raw_bytes) > MAX_RULES_BYTES:
        return None
    try:
        decoded = json.loads(
            raw_bytes.decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
    except UnicodeDecodeError, json.JSONDecodeError, ValueError:
        return None
    return validate_rules_payload(decoded)


def load_antigravity_rules(
    cache_path: str | os.PathLike[str] | None = None,
) -> dict[str, object]:
    """Load validated Antigravity rules from cache, failing open to defaults."""
    path = default_rules_cache_path() if cache_path is None else Path(cache_path)
    cache_key = os.path.abspath(path)
    try:
        if not path.is_file():
            _RULES_CACHE.pop(cache_key, None)
            return default_antigravity_rules()
        stat = path.stat()
        if stat.st_size <= 0 or stat.st_size > MAX_RULES_BYTES:
            _RULES_CACHE.pop(cache_key, None)
            return default_antigravity_rules()
        cached = _RULES_CACHE.get(cache_key)
        if (
            cached is not None
            and cached[0] == stat.st_mtime_ns
            and cached[1] == stat.st_size
        ):
            return _copy_antigravity_rules(cached[2])
        with path.open("rb") as stream:
            raw_bytes = stream.read(MAX_RULES_BYTES + 1)
    except OSError:
        _RULES_CACHE.pop(cache_key, None)
        return default_antigravity_rules()

    validated = _decode_and_validate_bytes(raw_bytes)
    if validated is None:
        _RULES_CACHE.pop(cache_key, None)
        return default_antigravity_rules()
    rules = validated["antigravity"]
    assert isinstance(rules, dict)
    _RULES_CACHE[cache_key] = (
        stat.st_mtime_ns,
        stat.st_size,
        _copy_antigravity_rules(rules),
    )
    return _copy_antigravity_rules(rules)


def save_cached_rules(
    raw_bytes: bytes,
    cache_path: str | os.PathLike[str] | None = None,
) -> bool:
    """Validate and atomically write raw rules JSON bytes to the local cache."""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        return False
    payload_bytes = bytes(raw_bytes)
    if _decode_and_validate_bytes(payload_bytes) is None:
        return False

    path = default_rules_cache_path() if cache_path is None else Path(cache_path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(6).hex()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("xb") as stream:
            stream.write(payload_bytes)
        temporary.replace(path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False

    _RULES_CACHE.pop(os.path.abspath(path), None)
    return True
