"""Read-only JSON-RPC client for ``codex app-server``."""

from __future__ import annotations

from watched_kettle.localization import t

from itertools import count
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from watched_kettle.application.logging import log_event
from watched_kettle.activity_diagnostics import diagnostic_ref
from watched_kettle.integrations.windows_paths import find_on_path


_client_ids = count(1)


class RequestTraces:
    """Keep timing only while pending and for the synchronous response callbacks."""

    def __init__(self, prefix):
        self.prefix = prefix
        self.pending: dict[int, tuple[str, float]] = {}
        self.last: tuple[int, dict] | None = None

    def start(self, rid, trace_id=None):
        self.pending[rid] = (trace_id or f"{self.prefix}-{rid}", monotonic())

    def finish(self, rid):
        pending = self.pending.pop(rid, None)
        if pending:
            trace_id, start = pending
            self.last = (
                rid,
                dict(trace_id=trace_id, duration_ms=int((monotonic() - start) * 1000)),
            )

    def fields(self, rid):
        if rid in self.pending:
            return dict(trace_id=self.pending[rid][0])
        if self.last and self.last[0] == rid:
            return self.last[1]
        return {}


def request_fields(client, rid):
    traces = getattr(client, "request_traces", None)
    return traces.fields(rid) if isinstance(traces, RequestTraces) else {}


_SAFE_OPERATIONS = frozenset(
    {
        "thread/read",
        "initialize",
        "account/read",
        "account/rateLimits/read",
        "account/usage/read",
    }
)


def _safe_operation(method):
    method = str(method)
    return method if method in _SAFE_OPERATIONS else "other"


def find_codex_program():
    explicit = os.environ.get("CODEX_EXECUTABLE")
    if explicit and Path(explicit).is_file():
        return explicit
    # Not shutil.which: it looks in the current folder before PATH.
    found = find_on_path("codex")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates = sorted(
            (Path(local) / "OpenAI" / "Codex" / "bin").glob("*/codex.exe"),
            key=lambda item: item.stat().st_mtime_ns if item.exists() else 0,
            reverse=True,
        )
        if candidates:
            return str(candidates[0])
    return ""


MAX_MESSAGE_BYTES = 4 * 1024 * 1024
MAX_PENDING_REQUESTS = 64
MAX_POOLED_TIMERS = 32
# A Windows console shutdown may reach the child before Qt emits aboutToQuit.
EXIT_GRACE_MS = 100


class CodexAppServerClient(QObject):
    """Small fail-open client that only exposes generic JSON-RPC requests."""

    ready_changed = Signal(bool)
    response_received = Signal(int, str, object, object, object)
    notification_received = Signal(str, object)
    error_changed = Signal(str)

    def __init__(
        self,
        parent=None,
        program=None,
        process_factory=QProcess,
        *,
        server_arguments=None,
        shutdown_event: Event | None = None,
    ):
        super().__init__(parent)
        self.request_traces = RequestTraces(f"p{next(_client_ids)}")
        self.client_role = "shared"
        self.quiet_probe = False
        self.probe_id: str | None = None
        self.program = program
        self.process_factory = process_factory
        self.server_arguments = tuple(
            server_arguments or ("app-server", "--listen", "stdio://")
        )
        self.process = None
        self.ready = False
        self.error = ""
        self._buffer = b""
        self._next_id = 1
        self._pending: dict[int, tuple[str, object, QTimer, *tuple[str, ...]]] = {}
        self._timer_pool: list[QTimer] = []
        self._timer_callbacks: dict[QTimer, Callable[[], None]] = {}
        self._closing = False
        self._shutdown_event = shutdown_event
        self._pending_exit: tuple[float, int | None, bool] | None = None
        self._exit_timer = QTimer(self)
        self._exit_timer.setSingleShot(True)
        self._exit_timer.timeout.connect(self._resolve_exit)
        self._restart_attempt = 0
        self.rejected_messages = 0
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.timeout.connect(self.start)

    def _log(self, component, event, level=logging.INFO, **fields):
        if (
            self.quiet_probe
            and level == logging.INFO
            and event
            in {
                "process_start",
                "initialize_sent",
                "initialize_succeeded",
                "ready_changed",
                "process_finished",
            }
        ):
            return
        fields.update(self.request_traces.fields(fields.get("request_id")))
        log_event(
            component,
            event,
            level,
            client_role=self.client_role,
            operation_id=self.probe_id,
            **fields,
        )

    def _shutting_down(self):
        return self._shutdown_event is not None and self._shutdown_event.is_set()

    def start(self):
        if self._shutting_down():
            return
        self._restart_timer.stop()
        self._exit_timer.stop()
        self._pending_exit = None
        self._closing = False
        if (
            self.process is not None
            and self.process.state() != QProcess.ProcessState.NotRunning
        ):
            return
        program = self.program or find_codex_program()
        if not program:
            self._log(
                "integrations.codex_app_server",
                "process_start_failed",
                logging.WARNING,
                error_code="executable_not_found",
            )
            self._set_error(t("message.0105"))
            self._schedule_restart()
            return
        self._log(
            "integrations.codex_app_server",
            "process_start",
            operation="app-server",
            attempt=self._restart_attempt + 1,
        )
        self._buffer = b""
        process = self.process_factory(self)
        self.process = process
        process.readyReadStandardOutput.connect(
            lambda p=process: self._read_stdout() if self.process is p else None
        )
        process.readyReadStandardError.connect(
            lambda p=process: self._read_stderr() if self.process is p else None
        )
        process.started.connect(
            lambda p=process: (
                self._send_initialize_when_started() if self.process is p else None
            )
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
        process.setArguments(list(self.server_arguments))
        process.start()

    def close(self):
        self._closing = True
        self._exit_timer.stop()
        self._resolve_exit()
        self._restart_timer.stop()
        self._set_ready(False)
        self._fail_pending(t("message.0101"))
        process = self.process
        self.process = None
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            # The server exits within milliseconds at the end of its input
            # (measured 2026-10-29). terminate() posts WM_CLOSE, which a console
            # program never receives on Windows, so it only waited a second.
            process.closeWriteChannel()
            if not process.waitForFinished(500):
                process.kill()
                process.waitForFinished(1000)
        if process is not None:
            self._dispose_process(process)
        self._buffer = b""

    def request(self, method, params=None, timeout_ms=10_000, *, trace_id=None):
        process = self.process
        if process is None or process.state() != QProcess.ProcessState.Running:
            return None
        if len(self._pending) >= MAX_PENDING_REQUESTS:
            self._log(
                "integrations.codex_app_server",
                "request_rejected",
                logging.WARNING,
                operation=_safe_operation(method),
                error_code="pending_limit",
            )
            self._set_error("app_server_request_limit")
            return None
        request_id = self._next_id
        self._next_id += 1
        self.request_traces.start(request_id, trace_id)
        reused_timer = bool(self._timer_pool)
        timer = self._timer_pool.pop() if reused_timer else QTimer(self)
        timer.setSingleShot(True)

        def callback(rid=request_id):
            self._request_timed_out(rid)

        self._timer_callbacks[timer] = callback
        timer.timeout.connect(callback)
        self._pending[request_id] = (str(method), params, timer)
        message = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": str(method),
            "params": {} if params is None else params,
        }
        process.write(
            (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        )
        timer.start(max(1, int(timeout_ms)))
        return request_id

    def _send_initialize_when_started(self):
        process = self.process
        if process is None:
            return
        request_id = self.request(
            "initialize",
            {
                "clientInfo": {"name": "Watched Kettle", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
            10_000,
        )
        if request_id is not None:
            self._log(
                "integrations.codex_app_server",
                "initialize_sent",
                operation="initialize",
                request_id=request_id,
            )
            self._pending[request_id] = (*self._pending[request_id], "initialize")

    def _read_stdout(self):
        process = self.process
        if process is None:
            return
        self.feed_bytes(bytes(process.readAllStandardOutput()))

    def feed_bytes(self, chunk):
        """Parse complete JSONL records; public to enable transport tests."""
        for part in bytes(chunk).splitlines(keepends=True):
            if len(self._buffer) + len(part) > MAX_MESSAGE_BYTES:
                self.rejected_messages += 1
                self._buffer = b""
                self._set_error("app_server_message_limit")
                if self.process is not None:
                    self.process.kill()
                self._fail_pending("app_server_message_limit")
                return
            self._buffer += part
            self._parse_buffer()

    def _parse_buffer(self):
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line.decode("utf-8"))
            except UnicodeDecodeError, ValueError, TypeError:
                self._set_error(t("message.0107"))
                continue
            self._handle_message(message)

    def _handle_message(self, message):
        if not isinstance(message, dict):
            return
        if "id" in message and "method" in message:
            self.rejected_messages += 1
            self._set_error("unsupported_server_request")
            if self.process is not None:
                self.process.write(
                    (
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": message["id"],
                                "error": {
                                    "code": -32601,
                                    "message": "Read-only client: request unsupported",
                                },
                            }
                        )
                        + "\n"
                    ).encode("utf-8")
                )
            return
        if "id" in message:
            if isinstance(message["id"], bool) or not isinstance(message["id"], int):
                return
            try:
                request_id = int(message["id"])
            except TypeError, ValueError:
                return
            pending = self._pending.pop(request_id, None)
            if pending is None:
                return
            method, params, timer, *markers = pending
            self.request_traces.finish(request_id)
            timer.stop()
            self._release_timer(timer)
            result = message.get("result")
            error = message.get("error")
            if markers and markers[-1] == "initialize" and error is None:
                self._log(
                    "integrations.codex_app_server",
                    "initialize_succeeded",
                    operation="initialize",
                    request_id=request_id,
                )
                self._send_notification("initialized", {})
                self._restart_attempt = 0
                self._set_error("")
                self._set_ready(True)
            elif markers and markers[-1] == "initialize":
                self._log(
                    "integrations.codex_app_server",
                    "initialize_failed",
                    logging.WARNING,
                    operation="initialize",
                    request_id=request_id,
                    error_code="server_error",
                )
                self._set_error(t("message.0108"))
                if self.process is not None:
                    self.process.kill()
            self.response_received.emit(request_id, method, params, result, error)
            return
        notification = message.get("method")
        if isinstance(notification, str):
            self.notification_received.emit(notification, message.get("params"))

    def _send_notification(self, method, params=None):
        process = self.process
        if process is None or process.state() != QProcess.ProcessState.Running:
            return
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        process.write(
            (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        )

    def _request_timed_out(self, request_id):
        pending = self._pending.pop(request_id, None)
        if pending is None:
            return
        method, params, timer, *markers = pending
        self.request_traces.finish(request_id)
        timer.stop()
        self._release_timer(timer)
        error = {"code": "timeout", "message": t("message.0102", value0=method)}
        self._log(
            "integrations.codex_app_server",
            "request_timeout",
            logging.WARNING,
            operation=_safe_operation(method),
            request_id=request_id,
            error_code="timeout",
            thread_ref=diagnostic_ref(params.get("threadId"))
            if method == "thread/read"
            and isinstance(params, dict)
            and isinstance(params.get("threadId"), str)
            else None,
        )
        self.response_received.emit(request_id, method, params, None, error)
        self._set_error(error["message"])
        if markers and markers[-1] == "initialize" and self.process is not None:
            self.process.kill()

    def _read_stderr(self):
        process = self.process
        if process is None:
            return
        # App Server writes normal tracing logs to stderr. Consume them without
        # exposing local paths or treating healthy diagnostics as a failure.
        process.readAllStandardError()

    def _process_error(self, _error):
        if self._shutdown_event is not None and _error == QProcess.ProcessError.Crashed:
            # Qt also emits finished(CrashExit). Decide once, with the exit code.
            return
        self._log(
            "integrations.codex_app_server",
            "process_error",
            logging.WARNING,
            error_code=(getattr(_error, "name", None) or "process_error"),
        )
        self._set_error(t("message.0103"))
        if _error == QProcess.ProcessError.FailedToStart:
            self._set_ready(False)
            self._fail_pending(t("message.0106"))
            process, self.process = self.process, None
            if process is not None:
                self._dispose_process(process)
            if not self._closing:
                self._schedule_restart()

    def _process_finished(self, *_args):
        exit_code = _args[0] if _args and isinstance(_args[0], int) else None
        crashed = (
            self._shutdown_event is not None
            and len(_args) > 1
            and _args[1] == QProcess.ExitStatus.CrashExit
        )
        self._pending_exit = (monotonic(), exit_code, crashed)
        self._set_ready(False)
        self._fail_pending(t("message.0104"))
        process, self.process = self.process, None
        if process is not None:
            self._dispose_process(process)
        self._buffer = b""
        # A synchronous listener (e.g. account probe) can close the client.
        if self._pending_exit is None:
            return
        if self._shutdown_event is not None and not self._shutting_down():
            self._exit_timer.start(EXIT_GRACE_MS)
        else:
            self._resolve_exit()

    def _resolve_exit(self):
        if self._pending_exit is None:
            return
        exited, code, crashed = self._pending_exit
        self._pending_exit = None
        stopping = self._closing or self._shutting_down()
        self._log(
            "integrations.codex_app_server",
            "process_finished",
            logging.INFO if stopping else logging.WARNING,
            exit_code=code,
        )
        if stopping:
            return
        if crashed:
            self._log(
                "integrations.codex_app_server",
                "process_error",
                logging.WARNING,
                error_code="Crashed",
            )
            self._set_error(t("message.0103"))
        elapsed = int((monotonic() - exited) * 1000) if self._shutdown_event else 0
        self._schedule_restart(elapsed)

    def _fail_pending(self, message):
        for request_id, pending in tuple(self._pending.items()):
            method, params, timer, *_ = pending
            self.request_traces.finish(request_id)
            timer.stop()
            self._release_timer(timer)
            self.response_received.emit(
                request_id, method, params, None, {"code": "closed", "message": message}
            )
        self._pending.clear()

    @staticmethod
    def _dispose_process(process):
        for signal in (
            process.started,
            process.finished,
            process.errorOccurred,
            process.readyReadStandardOutput,
            process.readyReadStandardError,
        ):
            try:
                signal.disconnect()
            except RuntimeError, TypeError:
                pass
        process.deleteLater()

    def _release_timer(self, timer):
        timer.stop()
        callback = self._timer_callbacks.pop(timer, None)
        if callback is not None:
            timer.timeout.disconnect(callback)
        if len(self._timer_pool) < MAX_POOLED_TIMERS:
            self._timer_pool.append(timer)
        else:
            timer.deleteLater()

    def _schedule_restart(self, elapsed_ms=0):
        if self._closing or self._shutting_down() or self.process is not None:
            return
        delays = (5_000, 15_000, 60_000, 300_000)
        delay = max(0, delays[min(self._restart_attempt, len(delays) - 1)] - elapsed_ms)
        self._restart_attempt += 1
        self._log(
            "integrations.codex_app_server",
            "restart_scheduled",
            logging.WARNING,
            attempt=self._restart_attempt,
            delay_ms=delay,
        )
        self._restart_timer.start(delay)

    def _set_ready(self, ready):
        ready = bool(ready)
        if ready != self.ready:
            self.ready = ready
            self._log(
                "integrations.codex_app_server",
                "ready_changed",
                state="ready" if ready else "offline",
                ready=ready,
            )
            self.ready_changed.emit(ready)

    def _set_error(self, message):
        message = str(message or "")
        if message != self.error:
            self.error = message
            self.error_changed.emit(message)
