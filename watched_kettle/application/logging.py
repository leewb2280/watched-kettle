"""Bounded, privacy-safe application logging."""

from __future__ import annotations

from typing import Any

import json
import logging
import os
import re
import sys
import stat
from contextlib import contextmanager
import uuid
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path


from watched_kettle.branding import APPLICATION_VERSION

LOGGER_NAME = "watched_kettle"
LOG_FILE_NAME = "app.log"
MAX_LOG_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 3
LOG_SCHEMA_VERSION = 1
_LOG_FAILURES = 0
_RUN_ID = uuid.uuid4().hex
_EVENT_FIELDS = frozenset(
    {
        "execution",
        "edition",
        "build_profile",
        "python_version",
        "log_schema",
        "mode",
        "antigravity",
        "omitted",
        "failure_ms",
        "recovery_ms",
        "trace_id",
        "client_role",
        "operation",
        "phase",
        "state",
        "error_code",
        "duration_ms",
        "attempt",
        "request_id",
        "operation_id",
        "exit_code",
        "delay_ms",
        "ready",
        "enabled",
        "refresh_id",
        "queue_size",
        "result",
        # Update download size and partial update file counts (numbers only).
        "bytes",
        "linked",
        "copied",
        "extracted",
        # Activity trace (WATCHED_KETTLE_TRACE_ACTIVITY): hashes and enums only.
        "source",
        "scope",
        "transport",
        "reason",
        "actor",
        "uncertain",
        "thread_ref",
        "turn_ref",
        "call_ref",
        "parent_ref",
        "selected_ref",
        "member_count",
        "project_ref",
        "card_ref",
        "incoming_scope",
        "known_scope",
        "generation",
        "epoch",
        "target_version",
        "request_generation",
        "request_epoch",
        "request_version",
        "rpc_code",
        "project_known",
        "title_present",
        "information_retained",
        "active",
        "completed",
        "compacting",
        "visible",
        "included",
        "project_kind",
        "target_kind",
        "context_available",
        "lookup_result",
        "lookup_error_code",
        "lookup_epoch",
        "lookup_generation",
        "lookup_version",
        "lookup_request_id",
        "fallback_result",
        "fallback_error_code",
        # Topmost guard: window class names (never titles) and input idle time.
        "window",
        "above",
        "hidden",
        "idle_s",
        # App versions, announcement and tool switch states, error counts.
        "version",
        "shown",
        "codex",
        "claude_code",
        "error_count",
        # Extra usage limit reads while Codex works (a count).
        "reads",
        # Why local storage stayed closed: SQLite error name, schema versions.
        "sqlite_error",
        "found_version",
        "supported_version",
    }
)
# Durations and counts; a string here is never a measurement.
_NUMERIC_EVENT_FIELDS = frozenset(
    {
        "omitted",
        "failure_ms",
        "recovery_ms",
        "duration_ms",
        "delay_ms",
        "attempt",
        "queue_size",
        "bytes",
        "linked",
        "copied",
        "extracted",
        "member_count",
        "idle_s",
        "error_count",
        "reads",
        "found_version",
        "supported_version",
    }
)
# String fields carry enums, hashes, exception names and RPC method names
# ("account/usage/read"). Anything else (free text, absolute paths, emails)
# is replaced whole instead of trusting every caller to pass safe values.
_EVENT_TOKEN = re.compile(r"(?:[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)?")
_EVENT_TOKEN_MAX = 64
_REDACTED = "<redacted>"
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])")
_WINDOWS_PATH = re.compile(r"(?i)(?:[A-Z]:\\|\\\\)[^\r\n\t\"<>|]+")
_SENSITIVE_FIELD = re.compile(
    r"(?i)\b(prompt|command|transcript|tool_output|email|file_path|working_directory)\b"
    r"\s*[=:]\s*([^,;\r\n]+)"
)


def execution_environment(pet_only=False):
    packaged = bool(getattr(sys, "frozen", False))
    profile = "unknown"
    if packaged:
        try:
            with (
                Path(sys.executable)
                .with_name("BUILD_PROFILE.txt")
                .open(encoding="utf-8-sig") as stream
            ):
                for line in stream.read(1024).splitlines():
                    if line in ("profile=public", "profile=private-beta"):
                        profile = line.split("=")[1]
        except OSError, UnicodeError:
            pass
    return dict(
        version=APPLICATION_VERSION,
        execution="packaged" if packaged else "source",
        edition="pet-only" if pet_only else "pet-assistant",
        build_profile=profile,
        python_version=".".join(map(str, sys.version_info[:3])),
        log_schema=LOG_SCHEMA_VERSION,
        mode="detailed"
        if not pet_only and os.getenv("WATCHED_KETTLE_TRACE_ACTIVITY") == "1"
        else "minimal",
    )


def redact_diagnostic_text(value: object) -> str:
    """Remove common identity-bearing fields from diagnostic text."""
    text = str(value)
    text = _EMAIL.sub("<redacted-email>", text)
    text = _WINDOWS_PATH.sub("<redacted-path>", text)
    return _SENSITIVE_FIELD.sub(lambda match: f"{match.group(1)}=<redacted>", text)


def _safe_event_fields(fields):
    safe: dict[str, Any] = {}
    for key, value in fields.items():
        key = str(key)
        if key not in _EVENT_FIELDS or value is None:
            continue
        if isinstance(value, (bool, int, float)):
            safe[key] = value
        elif isinstance(value, str):
            safe[key] = (
                value
                if key not in _NUMERIC_EVENT_FIELDS
                and len(value) <= _EVENT_TOKEN_MAX
                and _EVENT_TOKEN.fullmatch(value)
                else _REDACTED
            )
    return safe


def log_event(component, event, level=logging.INFO, **fields):
    """Write one bounded, privacy-safe structured lifecycle event."""
    if isinstance(level, str):
        level = getattr(logging, level.upper(), logging.INFO)
    payload = {
        "component": redact_diagnostic_text(component),
        "event": redact_diagnostic_text(event),
        **_safe_event_fields(fields),
    }
    logging.getLogger(LOGGER_NAME).log(
        int(level),
        str(event),
        extra={"structured_event": payload},
    )


class PrivacyFilter(logging.Filter):
    """Apply a final redaction layer before a record reaches disk."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_diagnostic_text(record.getMessage())
        record.args = ()
        return True


class PrivacyFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # Exception text may be arbitrary user content; retain types only.
        error = exc_info[1]
        names: list[str] = []
        seen = set()
        while error is not None and id(error) not in seen and len(names) < 8:
            seen.add(id(error))
            names.append(type(error).__name__)
            error = error.__cause__ or error.__context__
        return "exception_types=" + ",".join(names)

    def formatStack(self, stack_info):
        return "stack_omitted"

    def format(self, record):
        event = getattr(record, "structured_event", None)
        payload = {
            "schema": LOG_SCHEMA_VERSION,
            "ts": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "run_id": _RUN_ID,
        }
        if isinstance(event, dict):
            payload.update(event)
        else:
            payload.update(
                {
                    "component": record.name,
                    "event": "message",
                    "message": redact_diagnostic_text(record.getMessage()),
                }
            )
        if record.exc_info:
            payload["exception_types"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def regular_log(path):
    parent = path.parent.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or getattr(parent, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise OSError("unsafe_log_directory")
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise OSError("unsafe_log")
    return info


def _check_log_target(path):
    try:
        regular_log(path)
    except FileNotFoundError:
        pass


class SafeRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        path = Path(self.baseFilename)
        _check_log_target(path)
        stream = super()._open()
        try:
            if not os.path.samestat(regular_log(path), os.fstat(stream.fileno())):
                raise OSError("log_changed")
        except Exception:
            stream.close()
            raise
        return stream

    def doRollover(self):
        for index in range(1, self.backupCount + 1):
            _check_log_target(Path(f"{self.baseFilename}.{index}"))
        _check_log_target(Path(self.baseFilename))
        super().doRollover()

    def emit(self, record):
        # BaseRotatingHandler formats once for rollover and again for writing.
        try:
            line = self.format(record) + self.terminator
            size = len(
                line.replace("\n", os.linesep).encode(
                    self.encoding or "utf-8", errors=self.errors or "strict"
                )
            )
            if self.maxBytes > 0 and size > self.maxBytes:
                self.handleError(record)
                return
            if self.stream is None or self.stream.closed:
                self.stream = self._open()
            self.stream.seek(0, 2)
            if self.maxBytes > 0 and self.stream.tell() + size >= self.maxBytes:
                self.doRollover()
                if self.stream is None:
                    self.stream = self._open()
            self.stream.write(line)
            self.flush()
        except Exception:
            self.handleError(record)

    def handleError(self, record):
        global _LOG_FAILURES
        _LOG_FAILURES += 1
        # Never let logging print an unredacted record/traceback to stderr.


def logging_status():
    return {
        "write_failures": _LOG_FAILURES,
        "code": "logging_unavailable" if _LOG_FAILURES else "ok",
        "schema_version": LOG_SCHEMA_VERSION,
        "run_id": _RUN_ID,
    }


def _archive_legacy_log(log_path: Path):
    if not log_path.is_file() or log_path.stat().st_size == 0:
        return
    try:
        with log_path.open("rb") as stream:
            first = stream.readline(16384)
        if len(first) == 16384 and not first.endswith(b"\n"):
            return
        parsed = json.loads(first)
        if isinstance(parsed, dict) and parsed.get("schema") == LOG_SCHEMA_VERSION:
            return
    except OSError, IndexError, ValueError, TypeError:
        pass
    target = log_path.with_name(f"{log_path.name}.legacy")
    index = 1
    while target.exists():
        target = log_path.with_name(f"{log_path.name}.legacy.{index}")
        index += 1
    log_path.replace(target)


def configure_logging(log_directory: Path) -> Path | None:
    """A failed file log must never prevent the desktop pet from starting."""
    global _LOG_FAILURES, _RUN_ID
    close_logging()
    _RUN_ID = uuid.uuid4().hex
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        directory = Path(log_directory)
        directory.mkdir(parents=True, exist_ok=True)
        log_path = directory / LOG_FILE_NAME
        _check_log_target(log_path)
        _archive_legacy_log(log_path)
        handler: logging.Handler = SafeRotatingFileHandler(
            log_path,
            maxBytes=MAX_LOG_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError, ValueError:
        _LOG_FAILURES += 1
        handler = logging.NullHandler()
        log_path = None
    # A marker attribute logging.Handler does not declare; setattr keeps the
    # type checker quiet about it.
    setattr(handler, "_watched_kettle_handler", True)  # noqa: B010
    handler.addFilter(PrivacyFilter())
    handler.setFormatter(
        PrivacyFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logger.addHandler(handler)
    log_event("application.logging", "configured")
    return log_path


@contextmanager
def pause_log_writes(path):
    handler = next(
        (
            h
            for h in logging.getLogger(LOGGER_NAME).handlers
            if isinstance(h, SafeRotatingFileHandler)
            and Path(h.baseFilename) == path.absolute()
        ),
        None,
    )
    if handler is None:
        yield
        return
    handler.acquire()
    try:
        if handler.stream is not None and not handler.stream.closed:
            handler.stream.close()
        try:
            yield
        finally:
            handler.stream = handler._open()
    finally:
        handler.release()


def close_logging() -> None:
    """Flush and close application-owned handlers, primarily for tests."""
    logger = logging.getLogger(LOGGER_NAME)
    for handler in tuple(logger.handlers):
        if getattr(handler, "_watched_kettle_handler", False):
            logger.removeHandler(handler)
            handler.close()
