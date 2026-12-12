"""Bounded, content-free diagnostics shared by settings and ZIP export."""

from __future__ import annotations

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from threading import Event
from typing import Any
import tempfile
import json
import os
import platform
import zipfile
from pathlib import Path

from PySide6 import __version__ as PYSIDE_VERSION
from PySide6.QtCore import qVersion

from watched_kettle.application.logging import (
    LOG_BACKUP_COUNT,
    LOG_FILE_NAME,
    MAX_LOG_BYTES,
    logging_status,
    pause_log_writes,
    regular_log,
)
from watched_kettle.application.diagnostic_schema import (
    safe_row,
    safe_snapshot as _safe_snapshot,
)
from watched_kettle.application.log_summary import incidents, report, summary_files
from watched_kettle.branding import APPLICATION_VERSION

LOG_NAMES = (
    LOG_FILE_NAME,
    *(f"{LOG_FILE_NAME}.{i}" for i in range(1, LOG_BACKUP_COUNT + 1)),
)
LINE_LIMIT = 16384


def check_cancelled(cancel):
    if cancel and cancel.is_set():
        raise CancelledError()


def read_logs(root, cancel=None):
    skipped = 0
    logs = {}
    for name in reversed(LOG_NAMES):
        path = root / name
        try:
            info = regular_log(path)
            if info.st_size > MAX_LOG_BYTES:
                skipped += 1
                continue
            with path.open("rb") as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise OSError("log_changed")
                remaining = info.st_size
                rows = []
                while remaining:
                    check_cancelled(cancel)
                    line = stream.readline(min(remaining, LINE_LIMIT))
                    if not line:
                        break
                    remaining -= len(line)
                    if not line.endswith(b"\n"):
                        skipped += 1
                        while remaining and line and not line.endswith(b"\n"):
                            line = stream.readline(min(remaining, LINE_LIMIT))
                            remaining -= len(line)
                        continue
                    try:
                        row = safe_row(json.loads(line.decode("utf-8")))
                    except ValueError, RecursionError, OverflowError:
                        row = None
                    if row is None:
                        skipped += 1
                    else:
                        rows.append(row)
                logs[name] = rows
        except FileNotFoundError:
            continue
        except OSError:
            skipped += 1
    return logs, skipped


def log_state(root):
    signature = []
    size = 0
    unavailable = not root.is_dir()
    for name in LOG_NAMES:
        try:
            info = regular_log(root / name)
            size += info.st_size
            signature.append(
                (name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            )
            unavailable |= info.st_size > MAX_LOG_BYTES
        except FileNotFoundError:
            pass
        except OSError:
            unavailable = True
    return signature, size, unavailable


class DiagnosticsExporter:
    def __init__(self, paths, schema_version: int):
        self.paths = paths
        self.schema_version = int(schema_version)
        self.cancel = Event()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="diagnostics")
        self.pending: Future[Any] | None = None
        self.cache: tuple[Any, Any, int] | None = None
        self.stats = report((None, None, []), 0, 0, False)

    def refresh(self):
        signature, size, unavailable = log_state(self.paths.logs)
        if self.cache is None or self.cache[0] != signature or unavailable:
            logs, excluded = read_logs(self.paths.logs, self.cancel)
            data = incidents(logs)
            unavailable |= set(logs) != {item[0] for item in signature}
            self.cache = None if unavailable else (signature, data, excluded)
        else:
            _, data, excluded = self.cache
        self.stats = report(data, size, excluded, unavailable)
        return self.stats

    def clear(self):
        check_cancelled(self.cancel)
        root = self.paths.logs
        partial = False
        try:
            with pause_log_writes(root / LOG_FILE_NAME):
                for name in LOG_NAMES:
                    path = root / name
                    try:
                        regular_log(path)
                        path.unlink()
                    except FileNotFoundError:
                        continue
                    except OSError:
                        partial = True
        except OSError:
            partial = True
        self.cache = None
        self.refresh()
        return partial

    def snapshot(self):
        return dict(
            **self.stats,
            writeFailed=bool(logging_status()["write_failures"]),
            busy=bool(self.pending and not self.pending.done()),
        )

    def submit(self, job, *args):
        if self.pending is not None and not self.pending.done():
            raise RuntimeError("busy")
        self.pending = self.pool.submit(job, *args)
        return self.pending

    def begin_export(self, target, integration_snapshot, *, detailed=False):
        return self.submit(
            self.export, target, _safe_snapshot(integration_snapshot), detailed
        )

    def shutdown(self):
        self.cancel.set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def export(
        self,
        target: Path,
        integration_snapshot: dict | None = None,
        detailed: bool = False,
    ) -> Path:
        target = Path(target)
        if target.suffix.casefold() != ".zip":
            target = target.with_suffix(".zip")
        target.parent.mkdir(parents=True, exist_ok=True)
        logs, skipped = read_logs(self.paths.logs, self.cancel)
        log_status = logging_status()
        metadata = {
            "application_version": APPLICATION_VERSION,
            "platform": platform.system(),
            "platform_release": platform.release(),
            "python_version": platform.python_version(),
            "pyside_version": PYSIDE_VERSION,
            "qt_version": qVersion(),
            "database_schema_version": self.schema_version,
            "integration": _safe_snapshot(integration_snapshot or {}),
            "logging": log_status,
            "log_schema_version": log_status["schema_version"],
            "run_id": log_status["run_id"],
            "excluded": skipped,
        }
        with tempfile.NamedTemporaryFile(
            dir=target.parent, delete=False, suffix=".tmp"
        ) as file:
            temporary = Path(file.name)
        try:
            self._write_zip(temporary, metadata, logs, detailed=detailed)
            check_cancelled(self.cancel)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return target.resolve()

    def _write_zip(self, target, metadata, logs, *, detailed=False):
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(
                "diagnostics.json", json.dumps(metadata, ensure_ascii=False, indent=2)
            )
            _, size, unavailable = log_state(self.paths.logs)
            summary, plain = summary_files(
                report(incidents(logs), size, metadata["excluded"], unavailable),
                detailed=detailed,
            )
            bundle.writestr(
                "summary.json", json.dumps(summary, ensure_ascii=False, indent=2)
            )
            bundle.writestr("summary.txt", plain)
            for name, rows in logs.items():
                with bundle.open(f"logs/{name}", "w") as stream:
                    for row in rows:
                        check_cancelled(self.cancel)
                        stream.write(
                            (json.dumps(row, separators=(",", ":")) + "\n").encode()
                        )
