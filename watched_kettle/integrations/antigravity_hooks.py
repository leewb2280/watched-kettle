"""Filter Antigravity lifecycle hook input into privacy-safe pet events.

The hook bridge imports this module, so it stays free of Qt, dataclasses and
inspect (ADR 0004). Antigravity passes camelCase JSON on stdin.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import time

from watched_kettle.integrations.claude_code_hooks import project_identity
from watched_kettle.integrations.codex_hooks import (
    ANTIGRAVITY_CLIENTS,
    INTERNAL_SESSION_ENV,
    _safe_id,
    sanitize_pet_event,
)


ANTIGRAVITY_HOOK_EVENTS = {
    "SessionStart": "idle",
    "PreInvocation": "prompt",
    "PreToolUse": "tool_start",
    "PostToolUse": "tool_end",
    "PostInvocation": "heartbeat",
    "Stop": "done",
}
_SUBAGENT_TOOLS = frozenset({"invoke_subagent", "swarm", "run_workflow"})
_TIME_WAIT_TOOLS = frozenset({"schedule"})
_QUESTION_TOOLS = frozenset({"ask_question"})
_CANCEL_REASONS = frozenset(
    {"USER_CANCELED", "USER_CANCELLED", "CANCELED", "CANCELLED"}
)
_ERROR_REASONS = frozenset({"ERROR", "MODEL_ERROR", "PROVIDER_ERROR", "INTERNAL_ERROR"})
_PARENT_ID_KEYS = (
    "parentConversationId",
    "parent_conversation_id",
    "parentSessionId",
    "parent_session_id",
)
_DEPTH_KEYS = ("nestingDepth", "nesting_depth")
_SUBAGENT_FLAG_KEYS = ("isSubagent", "is_subagent")
_SUMMARY_PARENTS = ("antigravity-cli", "antigravity-ide", "antigravity", "")


def _surface_from_path(value):
    path = str(value or "").replace("\\", "/").lower().rstrip("/")
    if "/antigravity-ide/" in path or path.endswith("/antigravity-ide"):
        return "ide"
    if "/antigravity-cli/" in path or path.endswith("/antigravity-cli"):
        return "cli"
    if "/antigravity/" in path or path.endswith("/antigravity"):
        return "app"
    return ""


def antigravity_client(payload=None, environ=None):
    """Where the Antigravity session runs, from transcriptPath or environment."""
    payload = payload if isinstance(payload, dict) else {}
    environ = environ or {}
    surface = ""
    for key in ("transcriptPath", "artifactDirectoryPath"):
        surface = _surface_from_path(payload.get(key))
        if surface:
            break
    if not surface:
        surface = _surface_from_path(environ.get("ANTIGRAVITY_APP_DATA_DIR"))
    if surface == "ide":
        return "ide"
    if surface == "app":
        return "app"
    if environ.get("TERM_PROGRAM") == "vscode":
        return "vscode-terminal"
    return "cli"


def _pick_cwd(payload):
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd
    paths = payload.get("workspacePaths")
    if isinstance(paths, list):
        for item in paths:
            if isinstance(item, str) and item.strip():
                return item
    return ""


def _positive_depth(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        try:
            return int(value.strip()) > 0
        except ValueError:
            return False
    return False


def _truthy_flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value > 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return False


def _first_parent_id(payload, conv_id):
    for key in _PARENT_ID_KEYS:
        raw = payload.get(key)
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        safe = _safe_id(cleaned, fallback="parent")
        if safe and safe != conv_id:
            return safe
    return ""


def _add_candidate(seen, path):
    if path not in seen:
        seen.append(path)


def _summary_db_candidates(payload, environ):
    seen: list[Path] = []
    for key in ("transcriptPath", "artifactDirectoryPath"):
        raw = payload.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            parts = Path(raw.strip()).expanduser().parts
        except OSError, ValueError, RuntimeError:
            continue
        for idx, part in enumerate(parts):
            if part == "brain" and idx > 0:
                _add_candidate(seen, Path(*parts[:idx]) / "conversation_summaries.db")
                break
    app_dir = str(environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip()
    if app_dir:
        try:
            _add_candidate(
                seen,
                Path(app_dir).expanduser() / "conversation_summaries.db",
            )
        except OSError, ValueError, RuntimeError:
            pass
    gemini_dir = str(environ.get("GEMINI_CONFIG_DIR") or "").strip()
    try:
        root = Path(gemini_dir).expanduser() if gemini_dir else Path.home() / ".gemini"
    except OSError, ValueError, RuntimeError:
        return tuple(seen)
    for surface in _SUMMARY_PARENTS:
        base = root / surface if surface else root
        _add_candidate(seen, base / "conversation_summaries.db")
    return tuple(seen)


def _lookup_summary_subagent(conv_id, payload, environ):
    if not conv_id:
        return "", False
    for db_path in _summary_db_candidates(payload, environ):
        try:
            if not db_path.is_file():
                continue
            db_uri = Path(os.path.abspath(db_path)).as_uri()
            conn = sqlite3.connect(f"{db_uri}?mode=ro", uri=True, timeout=0.05)
            try:
                row = conn.execute(
                    "SELECT parent_conversation_id, nesting_depth "
                    "FROM conversation_summaries "
                    "WHERE conversation_id = ? LIMIT 1",
                    (conv_id,),
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error, OSError, ValueError:
            continue
        if not row:
            continue
        raw_parent = row[0] if len(row) > 0 else ""
        raw_depth = row[1] if len(row) > 1 else 0
        parent_id = ""
        if isinstance(raw_parent, str) and raw_parent.strip():
            safe = _safe_id(raw_parent.strip(), fallback="parent")
            if safe and safe != conv_id:
                parent_id = safe
        if parent_id or _positive_depth(raw_depth):
            return parent_id, True
    return "", False


def _antigravity_subagent_parent(payload, conv_id, environ=None):
    """Identify subagent scope and parent ID from stdin fields or summary DB."""
    parent_id = _first_parent_id(payload, conv_id)
    stdin_subagent = (
        bool(parent_id)
        or any(_positive_depth(payload.get(key)) for key in _DEPTH_KEYS)
        or any(_truthy_flag(payload.get(key)) for key in _SUBAGENT_FLAG_KEYS)
    )
    if stdin_subagent:
        return parent_id, True
    env = os.environ if environ is None else environ
    return _lookup_summary_subagent(conv_id, payload, env)


def normalize_antigravity_hook(
    payload, hook_name=None, session_id=None, client=None, environ=None
):
    """Return a minimal pet event without prompt, path, command, or output data."""
    if not isinstance(payload, dict):
        payload = {}
    name = payload.get("hookEventName") or payload.get("hook_event_name") or hook_name
    event = ANTIGRAVITY_HOOK_EVENTS.get(str(name or ""))
    if event is None:
        return None

    conv_id = _safe_id(
        payload.get("conversationId") or payload.get("session_id") or session_id,
        fallback="default",
    )
    resolved_client = client or antigravity_client(payload, environ)
    normalized = {
        "source": "antigravity",
        "event": event,
        "session_id": conv_id,
        "agent_scope": "main",
        "collected_at": time.time(),
    }
    parent_id, is_subagent = _antigravity_subagent_parent(payload, conv_id, environ)
    if is_subagent:
        normalized["agent_scope"] = "subagent"
        if parent_id:
            normalized["parent_session_id"] = parent_id
    env = os.environ if environ is None else environ
    if env.get(INTERNAL_SESSION_ENV) == "internal":
        # Another agent launched this agy run for its own second opinion.
        normalized["agent_scope"] = "internal"
    normalized.update(project_identity(_pick_cwd(payload)))
    if resolved_client in ANTIGRAVITY_CLIENTS:
        normalized["client"] = resolved_client

    inv_num = payload.get("invocationNum")
    if (
        name == "PreInvocation"
        and isinstance(inv_num, int)
        and not isinstance(inv_num, bool)
        and inv_num >= 0
    ):
        # invocationNum counts model calls within one turn and resets to 0 on
        # the next turn, so it identifies the step rather than the turn.
        normalized["event_id"] = f"inv-{inv_num}"

    if name in {"PreToolUse", "PostToolUse"}:
        tool_call = payload.get("toolCall")
        tool_call = tool_call if isinstance(tool_call, dict) else {}
        tool_name = str(tool_call.get("name") or "")
        step_idx = payload.get("stepIdx")
        fallback_id = (
            f"step-{step_idx}"
            if isinstance(step_idx, int) and not isinstance(step_idx, bool)
            else "event"
        )
        tool_id = _safe_id(tool_call.get("id"), fallback=fallback_id)
        normalized["event_id"] = tool_id
        if name == "PreToolUse":
            if tool_name in _QUESTION_TOOLS:
                normalized["event"] = "question_wait"
            else:
                normalized["tool_status"] = "started"
                if tool_name in _SUBAGENT_TOOLS:
                    normalized["tool_kind"] = "subagent_wait"
                elif tool_name in _TIME_WAIT_TOOLS:
                    normalized["tool_kind"] = "time_wait"
        else:
            has_error = bool(payload.get("error"))
            if tool_name in _QUESTION_TOOLS and not has_error:
                normalized["event"] = "question_resolved"
            elif has_error:
                normalized["event"] = "tool_failed"
                normalized["success"] = False
                normalized["tool_status"] = "failed"
            else:
                normalized["success"] = True
                normalized["tool_status"] = "succeeded"
    elif name == "Stop":
        reason = str(payload.get("terminationReason") or "NO_TOOL_CALL").strip().upper()
        if reason in _CANCEL_REASONS:
            normalized["event"] = "cancelled"
        elif reason == "MAX_TOKEN_BUDGET_EXCEEDED":
            normalized["event"] = "failed"
            normalized["outcome_reason"] = "usage_limit"
        elif (
            reason in _ERROR_REASONS
            or reason.endswith("_ERROR")
            or reason.endswith("_FAILED")
        ):
            normalized["event"] = "failed"
            normalized["outcome_reason"] = (
                "provider_error" if "ERROR" in reason else "unknown"
            )
        else:
            normalized["event"] = "done"
            if payload.get("fullyIdle") is False:
                normalized["background_count"] = 1

    return sanitize_pet_event(normalized)
