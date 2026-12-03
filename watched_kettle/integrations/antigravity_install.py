"""Preview and manage the user-global Antigravity hooks without losing settings.

Antigravity reads global lifecycle hooks from ``~/.gemini/config/hooks.json``
(or ``$GEMINI_CONFIG_DIR/config/hooks.json``). Each top-level key is a named
hook group. This installer manages only the ``watched-kettle`` hook group (or
entries carrying ``MANAGED_MARKER``) and leaves other user hooks untouched.
"""

from __future__ import annotations

from watched_kettle.localization import t

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from watched_kettle.integrations.antigravity_transcript import (
    antigravity_detected,
    gemini_config_dir,
)
from watched_kettle.integrations.claude_code_install import (
    bridge_invocation,
    shell_neutral_command,
)
from watched_kettle.integrations.codex_install import (
    MANAGED_MARKER,
    OTHER_COPY_STATE,
    HookApplyResult,
    HookChangePlan,
    HookInstallError,
    StaleHookPlanError,
    _atomic_write_text,
    _backup,
    _fingerprint,
    _read_utf8,
    prune_backups,
)


MANAGED_GROUP_NAME = "watched-kettle"
# Non-intrusive lifecycle hooks; PreToolUse is intentionally omitted so the
# bridge never overrides Antigravity's tool permission decisions.
MANAGED_HOOK_EVENTS = (
    "SessionStart",
    "PreInvocation",
    "PostToolUse",
    "PostInvocation",
    "Stop",
)
GROUPED_HOOK_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
HOOK_TIMEOUT_SECONDS = 5
BRIDGE_FLAG = "--antigravity-hook-bridge"


@dataclass(frozen=True)
class AntigravityHookStatus:
    state: str
    settings_path: Path
    installed_events: int
    expected_events: int
    detected: bool
    settings_valid: bool
    message: str


def build_managed_commands(project_root=None, executable=None):
    """Return the shell-neutral command string for each Antigravity hook event."""
    command, prefix = bridge_invocation(project_root, executable)
    return _commands_for(command, prefix)


def _commands_for(command, prefix):
    return {
        event: shell_neutral_command(
            command,
            *prefix,
            BRIDGE_FLAG,
            "--event",
            event,
            "--managed-id",
            MANAGED_MARKER,
        )
        for event in MANAGED_HOOK_EVENTS
    }


def _handler_entry(command_str):
    return {
        "type": "command",
        "command": command_str,
        "timeout": HOOK_TIMEOUT_SECONDS,
    }


class AntigravityHookInstaller:
    """Idempotent lifecycle for the Watched Kettle Antigravity hooks."""

    def __init__(self, settings_path=None, commands=None, command_error=""):
        self.settings_path = Path(
            settings_path or (gemini_config_dir() / "config" / "hooks.json")
        )
        self.command_error = command_error
        if commands is None:
            try:
                commands = build_managed_commands()
            except ValueError as error:
                commands = {}
                self.command_error = str(error)
        self.commands = dict(commands)

    @property
    def gemini_root(self):
        # ~/.gemini/config/hooks.json -> ~/.gemini
        parent = self.settings_path.parent
        return parent.parent if parent.name == "config" else parent

    def inspect(self):
        detected = antigravity_detected(self.gemini_root)
        expected = len(MANAGED_HOOK_EVENTS)
        payload, error = self._read_settings()
        if error:
            return self._status("invalid", 0, detected, False, error)
        group = payload.get(MANAGED_GROUP_NAME)
        if isinstance(group, dict) and group.get("enabled") is False:
            return self._status(
                "disabled", 0, detected, True, t("antigravity.hooks_disabled")
            )
        installed, markers, exact = self._managed_counts(payload)
        if installed == expected and markers == exact == expected:
            state, message = "installed", t("message.0074")
        elif not installed and self._other_copy_installed(payload):
            state, message = OTHER_COPY_STATE, t("integration.other_copy_status")
            installed = expected
        elif markers:
            state = "partial" if installed else "drifted"
            message = t("message.0075")
        else:
            state, message = "not_installed", t("message.0076")
        return self._status(state, installed, detected, True, message)

    def preview_install(self):
        status = self.inspect()
        if not status.settings_valid:
            return self._blocked_plan("install", status, status.message)
        if self.command_error or not self.commands:
            return self._blocked_plan(
                "install", status, self.command_error or t("message.0071")
            )
        payload, _ = self._read_settings()
        merged = self._merge_managed_hooks(payload)
        changes = []
        warnings = []
        settings_text = None
        if merged != payload:
            settings_text = _dump_settings(merged)
            changes.append(t("message.0064", value0=len(MANAGED_HOOK_EVENTS)))
        else:
            changes.append(t("message.0065"))
        if status.state in {"partial", "drifted"}:
            warnings.append(t("message.0066"))
        if status.state == OTHER_COPY_STATE:
            warnings.append(t("integration.other_copy_repair"))
        warnings.append(t("antigravity.hooks_keep_settings"))
        warnings.append(t("antigravity.hooks_restart_note"))
        return self._plan("install", status, changes, warnings, settings_text)

    def preview_repair(self):
        plan = self.preview_install()
        return HookChangePlan(
            operation="repair",
            status_before=plan.status_before,
            changes=plan.changes,
            warnings=plan.warnings,
            can_apply=plan.can_apply,
            hooks_text=plan.hooks_text,
            config_text=None,
            hooks_fingerprint=plan.hooks_fingerprint,
            config_fingerprint=None,
        )

    def preview_remove(self):
        status = self.inspect()
        if not status.settings_valid:
            text, _ = _read_utf8(self.settings_path)
            if text is not None and MANAGED_MARKER in text:
                return self._blocked_plan("remove", status, status.message)
            return self._plan("remove", status, [t("message.0068")], [], None)
        payload, _ = self._read_settings()
        cleaned = self._remove_managed_hooks(payload)
        settings_text = _dump_settings(cleaned) if cleaned != payload else None
        changes = (
            [t("message.0067")] if settings_text is not None else [t("message.0068")]
        )
        return self._plan(
            "remove",
            status,
            changes,
            [t("antigravity.hooks_keep_settings")],
            settings_text,
        )

    def apply(self, plan: HookChangePlan):
        if not plan.can_apply:
            raise HookInstallError(t("message.0069"))
        if _fingerprint(self.settings_path) != plan.hooks_fingerprint:
            raise StaleHookPlanError(t("antigravity.hooks_stale"))
        changed_paths = []
        backup_paths = []
        if plan.hooks_text is not None:
            backup = _backup(self.settings_path)
            if backup is not None:
                backup_paths.append(backup)
            _atomic_write_text(self.settings_path, plan.hooks_text)
            changed_paths.append(self.settings_path)
        self.prune_backups()
        return HookApplyResult(
            operation=plan.operation,
            changed_paths=tuple(changed_paths),
            backup_paths=tuple(backup_paths),
            status=self.inspect(),
        )

    def prune_backups(self):
        prune_backups(self.settings_path)

    def _read_settings(self):
        text, error = _read_utf8(self.settings_path)
        if error:
            return None, error
        if text is None or not text.strip():
            return {}, ""
        try:
            payload = json.loads(text)
            _validate_hooks_file(payload)
        except (json.JSONDecodeError, ValueError) as error:
            return None, t("antigravity.hooks_invalid", value0=error)
        return payload, ""

    def _merge_managed_hooks(self, payload):
        merged = self._remove_managed_hooks(payload)
        block: dict[str, object] = {}
        for event in MANAGED_HOOK_EVENTS:
            handler = _handler_entry(self.commands[event])
            if event in GROUPED_HOOK_EVENTS:
                block[event] = [{"matcher": "*", "hooks": [handler]}]
            else:
                block[event] = [handler]
        merged[MANAGED_GROUP_NAME] = block
        return merged

    @staticmethod
    def _remove_managed_hooks(payload):
        cleaned = deepcopy(payload)
        cleaned.pop(MANAGED_GROUP_NAME, None)
        for group_name in tuple(cleaned):
            group = cleaned.get(group_name)
            if not isinstance(group, dict):
                continue
            for event in tuple(group):
                if event == "enabled":
                    continue
                entries = group.get(event)
                if not isinstance(entries, list):
                    continue
                if event in GROUPED_HOOK_EVENTS:
                    kept_groups = []
                    for item in entries:
                        if not isinstance(item, dict) or not isinstance(
                            item.get("hooks"), list
                        ):
                            kept_groups.append(item)
                            continue
                        remaining = [
                            h for h in item["hooks"] if not _is_managed_handler(h)
                        ]
                        if remaining:
                            kept_groups.append({**item, "hooks": remaining})
                    if kept_groups:
                        group[event] = kept_groups
                    else:
                        group.pop(event, None)
                else:
                    remaining = [h for h in entries if not _is_managed_handler(h)]
                    if remaining:
                        group[event] = remaining
                    else:
                        group.pop(event, None)
            if not any(k != "enabled" for k in group):
                cleaned.pop(group_name, None)
        return cleaned

    def _managed_counts(self, payload):
        installed = markers = exact = 0
        for group in payload.values():
            if not isinstance(group, dict):
                continue
            for event, entries in group.items():
                if event == "enabled" or not isinstance(entries, list):
                    continue
                for handler in _iter_handlers(event, entries):
                    if not _is_managed_handler(handler):
                        continue
                    markers += 1
                    if event in self.commands and handler == _handler_entry(
                        self.commands[event]
                    ):
                        exact += 1
                        installed += 1
        return installed, markers, exact

    def _other_copy_installed(self, payload):
        found = {}
        for group in payload.values():
            if not isinstance(group, dict):
                continue
            for event, entries in group.items():
                if event == "enabled" or not isinstance(entries, list):
                    continue
                for handler in _iter_handlers(event, entries):
                    if _is_managed_handler(handler):
                        if event in found:
                            return False
                        found[event] = handler
        if set(found) != set(MANAGED_HOOK_EVENTS):
            return False
        return all(
            isinstance(handler.get("command"), str)
            and BRIDGE_FLAG in handler["command"]
            and handler != _handler_entry(self.commands[event])
            for event, handler in found.items()
        )

    def _status(self, state, installed, detected, valid, message):
        return AntigravityHookStatus(
            state=state,
            settings_path=self.settings_path,
            installed_events=installed,
            expected_events=len(MANAGED_HOOK_EVENTS),
            detected=detected,
            settings_valid=valid,
            message=message,
        )

    def _plan(self, operation, status, changes, warnings, settings_text):
        return HookChangePlan(
            operation=operation,
            status_before=status,
            changes=tuple(changes),
            warnings=tuple(warnings),
            can_apply=True,
            hooks_text=settings_text,
            config_text=None,
            hooks_fingerprint=_fingerprint(self.settings_path),
            config_fingerprint=None,
        )

    def _blocked_plan(self, operation, status, warning):
        return HookChangePlan(
            operation=operation,
            status_before=status,
            changes=(),
            warnings=(warning,),
            can_apply=False,
            hooks_text=None,
            config_text=None,
            hooks_fingerprint=_fingerprint(self.settings_path),
            config_fingerprint=None,
        )


def _iter_handlers(event, entries):
    if event in GROUPED_HOOK_EVENTS:
        for item in entries:
            if isinstance(item, dict) and isinstance(item.get("hooks"), list):
                for handler in item["hooks"]:
                    if isinstance(handler, dict):
                        yield handler
    else:
        for handler in entries:
            if isinstance(handler, dict):
                yield handler


def _validate_hooks_file(payload):
    if not isinstance(payload, dict):
        raise ValueError("root must be an object")
    for group_name, group in payload.items():
        if not isinstance(group_name, str) or not isinstance(group, dict):
            raise ValueError("each named hook group must be an object")
        for event, value in group.items():
            if event == "enabled":
                if not isinstance(value, bool):
                    raise ValueError("enabled must be a boolean")
                continue
            if not isinstance(value, list):
                raise ValueError("hook event handlers must be a list")


def _is_managed_handler(handler):
    if not isinstance(handler, dict):
        return False
    command = handler.get("command")
    return isinstance(command, str) and (
        MANAGED_MARKER in command or BRIDGE_FLAG in command
    )


def _dump_settings(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
