"""Preview and manage Antigravity's statusLine setting without losing user config.

Antigravity CLI reads ``statusLine`` from
``~/.gemini/antigravity-cli/settings.json`` (or
``$GEMINI_CONFIG_DIR/antigravity-cli/settings.json``) and pipes session plus
live backend ``quota`` JSON on stdin. When installed without a prior user
status line, ``stack_with_default: true`` keeps Antigravity's built-in line
visible while Watched Kettle receives real quota samples.
"""

from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from watched_kettle.integrations.antigravity_status_line import (
    read_original_status_line,
)
from watched_kettle.integrations.antigravity_transcript import (
    antigravity_detected,
    gemini_config_dir,
)
from watched_kettle.integrations.claude_code_install import (
    bridge_invocation,
    shell_neutral_command,
)
from watched_kettle.integrations.codex_install import (
    LEGACY_MANAGED_MARKERS,
    MANAGED_MARKER,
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
from watched_kettle.integrations.codex_spool import DEFAULT_USER_RUNTIME_ROOT
from watched_kettle.localization import t


ANTIGRAVITY_STATUS_LINE_FLAG = "--antigravity-status-line"
DEFAULT_ANTIGRAVITY_STATUS_LINE_SIDECAR_PATH = (
    DEFAULT_USER_RUNTIME_ROOT / "antigravity-status-line.json"
)
_REMOVE_SIDECAR = ""


@dataclass(frozen=True)
class AntigravityStatusLineStatus:
    state: str
    settings_path: Path
    sidecar_path: Path
    detected: bool
    settings_valid: bool
    has_original: bool
    message: str

    @property
    def installed_events(self):
        return 1 if self.state == "installed" else 0

    @property
    def expected_events(self):
        return 1


def default_antigravity_cli_settings_path():
    return gemini_config_dir() / "antigravity-cli" / "settings.json"


def build_antigravity_status_line_command(project_root=None, executable=None):
    """Return the shell-neutral command string for Antigravity statusLine."""
    command, prefix = bridge_invocation(project_root, executable)
    return shell_neutral_command(
        command,
        *prefix,
        ANTIGRAVITY_STATUS_LINE_FLAG,
        "--managed-id",
        MANAGED_MARKER,
    )


def _decode_encoded_powershell(command):
    marker = "-EncodedCommand "
    idx = command.find(marker)
    if idx < 0:
        return ""
    encoded = command[idx + len(marker) :].strip().split(" ", 1)[0]
    try:
        raw = base64.b64decode(encoded, validate=True)
        return raw.decode("utf-16-le")
    except ValueError, UnicodeDecodeError:
        return ""


def is_managed_antigravity_status_line(entry):
    """Return True when the statusLine value belongs to Watched Kettle."""
    if isinstance(entry, dict):
        command = entry.get("command")
    elif isinstance(entry, str):
        command = entry
    else:
        return False
    if not isinstance(command, str) or not command:
        return False
    haystacks = [command]
    decoded = _decode_encoded_powershell(command)
    if decoded:
        haystacks.append(decoded)
    return any(
        ANTIGRAVITY_STATUS_LINE_FLAG in text
        or MANAGED_MARKER in text
        or any(legacy in text for legacy in LEGACY_MANAGED_MARKERS)
        for text in haystacks
    )


def _extract_runnable_original(entry):
    if isinstance(entry, dict):
        command = entry.get("command")
        if isinstance(command, str) and command.strip():
            return deepcopy(entry)
    elif isinstance(entry, str) and entry.strip():
        return entry
    return None


def _managed_entry(command_str, existing=None, stack_with_default=False):
    entry: dict[str, object] = {}
    if isinstance(existing, dict):
        for key in ("padding", "enabled", "stack_with_default"):
            if key in existing:
                entry[key] = existing[key]
    entry["type"] = "command"
    entry["command"] = command_str
    if stack_with_default and "stack_with_default" not in entry:
        entry["stack_with_default"] = True
    return entry


class AntigravityStatusLineInstaller:
    """Idempotent lifecycle for Antigravity's statusLine quota bridge."""

    def __init__(
        self,
        settings_path=None,
        sidecar_path=None,
        command=None,
        command_error="",
    ):
        self.settings_path = Path(
            settings_path or default_antigravity_cli_settings_path()
        )
        self.sidecar_path = Path(
            sidecar_path or DEFAULT_ANTIGRAVITY_STATUS_LINE_SIDECAR_PATH
        )
        self.command_error = command_error
        if command is None:
            try:
                command = build_antigravity_status_line_command()
            except ValueError as error:
                command = ""
                self.command_error = str(error)
        self.command = str(command or "")

    @property
    def gemini_root(self):
        parent = self.settings_path.parent
        return parent.parent if parent.name == "antigravity-cli" else parent

    def inspect(self):
        detected = antigravity_detected(self.gemini_root)
        has_original = read_original_status_line(self.sidecar_path) is not None
        payload, error = self._read_settings()
        if error:
            return self._status("invalid", detected, False, has_original, error)
        current = payload.get("statusLine")
        if is_managed_antigravity_status_line(current):
            current_cmd = (
                current.get("command") if isinstance(current, dict) else current
            )
            if (
                self.command
                and current_cmd == self.command
                and isinstance(current, dict)
            ):
                return self._status(
                    "installed",
                    detected,
                    True,
                    has_original,
                    t("antigravity.status_line_installed"),
                )
            return self._status(
                "drifted",
                detected,
                True,
                has_original,
                t("message.0087"),
            )
        if _extract_runnable_original(current) is not None:
            return self._status(
                "not_installed",
                detected,
                True,
                True,
                t("message.0088"),
            )
        return self._status(
            "not_installed",
            detected,
            True,
            has_original,
            t("antigravity.status_line_not_installed"),
        )

    def preview_install(self):
        status = self.inspect()
        if not status.settings_valid:
            return self._blocked_plan("install", status, status.message)
        if self.command_error or not self.command:
            return self._blocked_plan(
                "install", status, self.command_error or t("message.0095")
            )
        payload, _ = self._read_settings()
        merged = deepcopy(payload)
        current = payload.get("statusLine")
        changes = []
        warnings = []
        sidecar_text = None

        if is_managed_antigravity_status_line(current):
            merged["statusLine"] = _managed_entry(
                self.command,
                existing=current,
                stack_with_default=not status.has_original,
            )
            changes.append(t("antigravity.status_line_install_change"))
        else:
            original = _extract_runnable_original(current)
            if original is not None:
                sidecar_text = _dump_json({"original": original})
                merged["statusLine"] = _managed_entry(
                    self.command,
                    existing=original,
                    stack_with_default=False,
                )
                changes.append(t("message.0090"))
            else:
                merged["statusLine"] = _managed_entry(
                    self.command,
                    stack_with_default=True,
                )
                changes.append(t("antigravity.status_line_install_change"))
                warnings.append(t("antigravity.status_line_stack_note"))

        warnings.append(t("antigravity.status_line_keep_settings"))
        settings_text = _dump_json(merged) if merged != payload else None
        return self._plan(
            "install", status, changes, warnings, settings_text, sidecar_text
        )

    def preview_repair(self):
        plan = self.preview_install()
        return HookChangePlan(
            operation="repair",
            status_before=plan.status_before,
            changes=plan.changes,
            warnings=plan.warnings,
            can_apply=plan.can_apply,
            hooks_text=plan.hooks_text,
            config_text=plan.config_text,
            hooks_fingerprint=plan.hooks_fingerprint,
            config_fingerprint=plan.config_fingerprint,
        )

    def preview_remove(self):
        status = self.inspect()
        if not status.settings_valid:
            text, _ = _read_utf8(self.settings_path)
            if text is not None and (
                MANAGED_MARKER in text or ANTIGRAVITY_STATUS_LINE_FLAG in text
            ):
                return self._blocked_plan("remove", status, status.message)
            return self._plan("remove", status, [t("message.0092")], [], None, None)

        payload, _ = self._read_settings()
        current = payload.get("statusLine")
        saved_original = read_original_status_line(self.sidecar_path)
        sidecar_exists = self.sidecar_path.is_file()

        if is_managed_antigravity_status_line(current):
            cleaned = deepcopy(payload)
            changes = []
            if saved_original is not None:
                cleaned["statusLine"] = saved_original
                changes.append(t("message.0098"))
            else:
                cleaned.pop("statusLine", None)
                changes.append(t("message.0099"))
            settings_text = _dump_json(cleaned) if cleaned != payload else None
            sidecar_text = _REMOVE_SIDECAR if sidecar_exists else None
            return self._plan(
                "remove",
                status,
                changes,
                [t("antigravity.status_line_keep_settings")],
                settings_text,
                sidecar_text,
            )

        if sidecar_exists:
            return self._plan(
                "remove",
                status,
                [t("message.0092")],
                [t("message.0100")],
                None,
                _REMOVE_SIDECAR,
            )
        return self._plan("remove", status, [t("message.0092")], [], None, None)

    def apply(self, plan: HookChangePlan):
        if not plan.can_apply:
            raise HookInstallError(t("message.0093"))
        if _fingerprint(self.settings_path) != plan.hooks_fingerprint:
            raise StaleHookPlanError(t("antigravity.status_line_stale"))
        if _fingerprint(self.sidecar_path) != plan.config_fingerprint:
            raise StaleHookPlanError(t("antigravity.status_line_stale"))

        changed_paths = []
        backup_paths = []
        if plan.config_text is not None:
            if plan.config_text == _REMOVE_SIDECAR:
                if self.sidecar_path.is_file():
                    self.sidecar_path.unlink(missing_ok=True)
                    changed_paths.append(self.sidecar_path)
            else:
                _atomic_write_text(self.sidecar_path, plan.config_text)
                changed_paths.append(self.sidecar_path)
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
            if not isinstance(payload, dict):
                raise ValueError("root must be an object")
        except (json.JSONDecodeError, ValueError) as error:
            return None, t("antigravity.status_line_invalid", value0=error)
        return payload, ""

    def _status(self, state, detected, valid, has_original, message):
        return AntigravityStatusLineStatus(
            state=state,
            settings_path=self.settings_path,
            sidecar_path=self.sidecar_path,
            detected=detected,
            settings_valid=valid,
            has_original=has_original,
            message=message,
        )

    def _plan(self, operation, status, changes, warnings, settings_text, sidecar_text):
        return HookChangePlan(
            operation=operation,
            status_before=status,
            changes=tuple(changes),
            warnings=tuple(warnings),
            can_apply=True,
            hooks_text=settings_text,
            config_text=sidecar_text,
            hooks_fingerprint=_fingerprint(self.settings_path),
            config_fingerprint=_fingerprint(self.sidecar_path),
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
            config_fingerprint=_fingerprint(self.sidecar_path),
        )


def _dump_json(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
