"""Read-only async ``agy usage --json`` client for Antigravity quota polling."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from watched_kettle.application.logging import log_event
from watched_kettle.integrations.antigravity_status_line import (
    normalize_antigravity_status_line,
)
from watched_kettle.integrations.windows_paths import find_on_path


MAX_USAGE_OUTPUT_BYTES = 256 * 1024
DEFAULT_FETCH_TIMEOUT_MS = 15_000


def find_antigravity_cli_program(environ=None):
    """Locate the ``agy`` CLI binary without searching the current directory."""
    env = os.environ if environ is None else environ
    if "ANTIGRAVITY_CLI_EXECUTABLE" in env:
        explicit = str(env.get("ANTIGRAVITY_CLI_EXECUTABLE") or "").strip()
        if not explicit:
            return ""
        try:
            if Path(explicit).is_file():
                return explicit
        except OSError:
            pass
        return ""
    if environ is None:
        # QProcess starts the file directly, so a .cmd/.bat shim on PATH would
        # be "detected" yet fail to run and hide the real agy.exe below.
        found = find_on_path("agy", extensions=[".exe"])
        if found:
            return found
    local = str(env.get("LOCALAPPDATA") or "").strip()
    candidates: list[Path] = []
    if local:
        local_root = Path(local)
        candidates.extend(
            (
                # The official installer's default location (it also adds this to
                # the user PATH, which a running app may not have picked up yet).
                local_root / "agy" / "bin" / "agy.exe",
                local_root / "Programs" / "antigravity-cli" / "agy.exe",
                local_root / "antigravity-cli" / "agy.exe",
            )
        )
    try:
        home = Path.home()
    except OSError, RuntimeError:
        home = None
    if home is not None:
        candidates.extend(
            (
                home / ".gemini" / "antigravity-cli" / "bin" / "agy.exe",
                home / ".antigravity" / "bin" / "agy.exe",
            )
        )
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return ""


def _bucket_id(group_name, entry):
    raw_id = entry.get("id")
    if isinstance(raw_id, str) and raw_id.strip():
        return raw_id.strip()
    window = str(entry.get("window") or entry.get("name") or "").strip()
    prefix = str(group_name or "antigravity").strip()
    combined = f"{prefix}-{window}".strip("-")
    return combined or "antigravity"


def _extract_cli_quota_map(payload):
    if not isinstance(payload, dict):
        return None
    command = payload.get("command")
    data = command.get("data") if isinstance(command, dict) else None
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        raw_quota = payload.get("quota")
        return raw_quota if isinstance(raw_quota, dict) and raw_quota else None

    quota: dict[str, dict[str, object]] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = str(group.get("name") or "")
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        for entry in buckets:
            if not isinstance(entry, dict):
                continue
            bucket_id = _bucket_id(group_name, entry)
            normalized_entry: dict[str, object] = {}
            for key in (
                "remaining_fraction",
                "remaining_percent",
                "used_percent",
                "reset_time",
                "reset_in_seconds",
                "disabled",
            ):
                if key in entry and entry[key] is not None:
                    normalized_entry[key] = entry[key]
            if normalized_entry:
                quota[bucket_id] = normalized_entry
    return quota or None


def parse_antigravity_usage_json(raw_bytes, collected_at=None):
    """Parse ``agy usage --json`` output into a sanitized ``rate_limits`` event."""
    if not raw_bytes:
        return None, "empty_output"
    if len(raw_bytes) > MAX_USAGE_OUTPUT_BYTES:
        return None, "output_too_large"
    try:
        text = bytes(raw_bytes).decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        return None, "invalid_utf8"
    if not text:
        return None, "empty_output"
    try:
        payload = json.loads(text)
    except ValueError:
        return None, "invalid_json"
    if not isinstance(payload, dict):
        return None, "invalid_json"

    status = payload.get("status")
    if isinstance(status, str) and status.strip().upper() != "SUCCESS":
        return None, "cli_status_error"

    quota = _extract_cli_quota_map(payload)
    if not quota:
        return None, "no_quota_buckets"
    normalized = normalize_antigravity_status_line(
        {"quota": quota},
        collected_at=collected_at,
    )
    if normalized is None:
        return None, "no_quota_buckets"
    return normalized, ""


class AntigravityCliUsageClient(QObject):
    """One-shot async ``QProcess`` runner for ``agy usage --json``."""

    limits_fetched = Signal(dict)
    fetch_failed = Signal(str)

    def __init__(
        self,
        parent=None,
        program=None,
        program_finder=find_antigravity_cli_program,
        process_factory=QProcess,
        timeout_ms=DEFAULT_FETCH_TIMEOUT_MS,
    ):
        super().__init__(parent)
        self.program = program
        self.program_finder = program_finder
        self.process_factory = process_factory
        self.timeout_ms = max(1000, int(timeout_ms))
        self.process = None
        self._stdout = bytearray()
        self._closing = False
        self._timeout_timer = QTimer(self)
        self._timeout_timer.setSingleShot(True)
        self._timeout_timer.timeout.connect(self._on_timeout)

    @property
    def is_running(self):
        return (
            self.process is not None
            and self.process.state() != QProcess.ProcessState.NotRunning
        )

    def detect_cli(self):
        return bool(self.program or self.program_finder())

    def fetch(self):
        if self._closing or self.is_running:
            return False
        program = self.program or self.program_finder()
        if not program:
            log_event(
                "integrations.antigravity_cli_usage",
                "fetch_skipped",
                logging.INFO,
                error_code="executable_not_found",
            )
            self.fetch_failed.emit("executable_not_found")
            return False

        self._stdout.clear()
        process = self.process_factory(self)
        self.process = process
        process.readyReadStandardOutput.connect(
            lambda p=process: self._read_stdout() if self.process is p else None
        )
        process.finished.connect(
            lambda *args, p=process: (
                self._process_finished(*args) if self.process is p else None
            )
        )
        process.errorOccurred.connect(
            lambda error, p=process: (
                self._process_error(error) if self.process is p else None
            )
        )
        process.setProgram(program)
        process.setArguments(["usage", "--json"])
        # agy's background updater can open a terminal and steal focus.
        # Skip it only for this quota check, leaving interactive sessions alone.
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("AGY_CLI_DISABLE_AUTO_UPDATE", "true")
        process.setProcessEnvironment(environment)
        # Only stdout is parsed; never let unread stderr fill a pipe.
        process.setStandardErrorFile(QProcess.nullDevice())
        self._timeout_timer.start(self.timeout_ms)
        process.start()
        return True

    def close(self):
        self._closing = True
        self._timeout_timer.stop()
        process = self.process
        self.process = None
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(500)
        if process is not None:
            self._dispose_process(process)
        self._stdout.clear()

    def _read_stdout(self):
        process = self.process
        if process is None:
            return
        chunk = bytes(process.readAllStandardOutput())
        if not chunk:
            return
        if len(self._stdout) <= MAX_USAGE_OUTPUT_BYTES:
            remaining = MAX_USAGE_OUTPUT_BYTES + 1 - len(self._stdout)
            self._stdout.extend(chunk[:remaining])

    def _process_finished(self, exit_code, exit_status):
        self._timeout_timer.stop()
        self._read_stdout()
        process = self.process
        self.process = None
        raw = bytes(self._stdout)
        self._stdout.clear()
        if process is not None:
            self._dispose_process(process)
        if self._closing:
            return
        if exit_status != QProcess.ExitStatus.NormalExit or exit_code != 0:
            log_event(
                "integrations.antigravity_cli_usage",
                "fetch_failed",
                logging.WARNING,
                error_code="cli_exit_error",
                exit_code=int(exit_code),
            )
            self.fetch_failed.emit("cli_exit_error")
            return
        payload, error_code = parse_antigravity_usage_json(raw)
        if payload is None:
            log_event(
                "integrations.antigravity_cli_usage",
                "fetch_failed",
                logging.WARNING,
                error_code=error_code,
            )
            self.fetch_failed.emit(error_code)
            return
        self.limits_fetched.emit(payload)

    def _process_error(self, error):
        if self._closing:
            return
        if error != QProcess.ProcessError.FailedToStart:
            return
        self._timeout_timer.stop()
        process = self.process
        self.process = None
        self._stdout.clear()
        if process is not None:
            self._dispose_process(process)
        log_event(
            "integrations.antigravity_cli_usage",
            "fetch_failed",
            logging.WARNING,
            error_code="process_start_failed",
        )
        self.fetch_failed.emit("process_start_failed")

    def _on_timeout(self):
        process = self.process
        self.process = None
        self._stdout.clear()
        if process is not None:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(500)
            self._dispose_process(process)
        if self._closing:
            return
        log_event(
            "integrations.antigravity_cli_usage",
            "fetch_failed",
            logging.WARNING,
            error_code="timeout",
        )
        self.fetch_failed.emit("timeout")

    def _dispose_process(self, process):
        try:
            process.disconnect()
        except RuntimeError, TypeError:
            pass
        process.deleteLater()
