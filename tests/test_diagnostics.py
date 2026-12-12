import ast
import json
import logging
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from watched_kettle.application.diagnostics import DiagnosticsExporter
from watched_kettle.application.logging import (
    LOGGER_NAME,
    LOG_SCHEMA_VERSION,
    _EVENT_FIELDS,
    _safe_event_fields,
    close_logging,
    configure_logging,
    log_event,
    redact_diagnostic_text,
)
from watched_kettle.application.paths import AppPaths


class DiagnosticLoggingTests(unittest.TestCase):
    def tearDown(self):
        close_logging()

    def test_environment_and_transcript_sources(self):
        from watched_kettle.application.logging import execution_environment
        from watched_kettle.integrations import codex_ipc
        from unittest.mock import Mock

        self.assertEqual(execution_environment(True)["edition"], "pet-only")
        with (
            TemporaryDirectory() as folder,
            patch("sys.frozen", True, create=True),
            patch("sys.executable", str(Path(folder) / "app.exe")),
        ):
            self.assertEqual(execution_environment()["build_profile"], "unknown")
            (Path(folder) / "BUILD_PROFILE.txt").write_text("profile=private-beta")
            self.assertEqual(execution_environment()["build_profile"], "private-beta")
        server = Mock()
        for source in ("claude_code", "antigravity"):
            payload = {"source": source}
            with patch.object(codex_ipc, "sanitize_pet_event", return_value=payload):
                codex_ipc.CodexHookServer._receive_transcript_payload(server, payload)
            server._deliver_payload.assert_called_with(payload, source + "_transcript")

    def test_redaction_removes_email_paths_and_sensitive_fields(self):
        raw = (
            "email=person@example.com "
            "prompt=private request; file_path=C:\\Users\\example\\secret.txt"
        )
        safe = redact_diagnostic_text(raw)
        self.assertNotIn("person@example.com", safe)
        self.assertNotIn("private request", safe)
        self.assertNotIn("C:\\Users", safe)

    def test_structured_events_are_jsonl_with_safe_fields(self):
        with TemporaryDirectory() as directory:
            log_path = configure_logging(Path(directory))
            log_event(
                "usage.service",
                "request_failed",
                "WARNING",
                operation="account/read",
                request_id=4,
                error_code="timeout",
                secret="must_be_ignored",
            )
            logging.getLogger(LOGGER_NAME).info(
                "email=person@example.com prompt=private request"
            )
            close_logging()
            rows = [
                json.loads(line)
                for line in log_path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertGreaterEqual(len(rows), 3)
            event = next(row for row in rows if row["event"] == "request_failed")
            self.assertEqual(event["schema"], LOG_SCHEMA_VERSION)
            self.assertEqual(event["component"], "usage.service")
            self.assertEqual(event["operation"], "account/read")
            self.assertEqual(event["error_code"], "timeout")
            self.assertNotIn("secret", event)
            message = next(row for row in rows if row["event"] == "message")
            self.assertNotIn("person@example.com", message["message"])
            self.assertNotIn("private request", message["message"])

    def test_event_fields_keep_only_identifier_strings(self):
        kept = {
            "operation": "account/rateLimits/read",
            "operation_id": "0f3a9c2e5b7d4e1f8a6c3b2d1e0f9a8b",
            "error_code": "-32600",
            "reason": "missing_start",
            "target_version": "0.15.10",
            "scope": "",
            "duration_ms": 12,
            "ready": True,
        }
        self.assertEqual(_safe_event_fields(kept), kept)

        leaked = {
            "reason": "비밀 프롬프트 내용",
            "operation": "git push --force",
            "result": "/home/user/private.txt",
            "state": "C:/Users/example/secret.txt",
            "phase": "C:\\Users\\example\\secret.txt",
            "error_code": "person@example.com",
            "source": "prompt=hello",
            "thread_ref": "a" * 65,
            "duration_ms": "12",
        }
        self.assertEqual(
            _safe_event_fields(leaked), dict.fromkeys(leaked, "<redacted>")
        )

    def test_every_log_event_field_is_in_the_allowlist(self):
        # An unlisted keyword is dropped silently, so the log looks complete
        # while the field a diagnosis needs never reaches disk.
        package = Path(__file__).resolve().parents[1] / "watched_kettle"
        dropped = []
        for path in sorted(package.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "log_event"
                ):
                    continue
                dropped.extend(
                    f"{path.relative_to(package.parent)}:{node.lineno} {keyword.arg}"
                    for keyword in node.keywords
                    if keyword.arg not in (None, "level")
                    and keyword.arg not in _EVENT_FIELDS
                )
        self.assertEqual(dropped, [])

    def test_existing_text_log_is_preserved_as_legacy(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "app.log"
            path.write_text("old text log\n", encoding="utf-8")
            configure_logging(root)
            log_event("test", "after_migration")
            close_logging()
            self.assertEqual(
                (root / "app.log.legacy").read_text(encoding="utf-8"),
                "old text log\n",
            )
            row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(row["event"], "after_migration")

    def test_rotating_log_is_utf8_bounded_and_redacted(self):
        with TemporaryDirectory() as directory:
            with patch("watched_kettle.application.logging.MAX_LOG_BYTES", 300):
                log_path = configure_logging(Path(directory))
                logger = logging.getLogger(LOGGER_NAME)
                for index in range(20):
                    logger.info("테스트 %s email=person@example.com", index)
            close_logging()
            self.assertTrue(log_path.is_file())
            self.assertTrue(log_path.with_name("app.log.1").is_file())
            combined = "".join(
                path.read_text(encoding="utf-8")
                for path in Path(directory).glob("app.log*")
            )
            self.assertIn("테스트", combined)
            self.assertTrue(
                all(f.stat().st_size <= 300 for f in Path(directory).glob("app.log*"))
            )
            self.assertNotIn("person@example.com", combined)

    def test_export_contains_metadata_and_redacted_logs_but_not_database(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            paths = AppPaths(root / "data")
            paths.logs.mkdir(parents=True)
            paths.database.write_text("private database rows", encoding="utf-8")
            (paths.logs / "app.log").write_text(
                "email=person@example.com path=C:\\Users\\example\\project",
                encoding="utf-8",
            )
            target = DiagnosticsExporter(paths, 1).export(
                root / "diagnostics",
                {
                    "detected": True,
                    "config_path": "C:\\Users\\example\\.codex",
                    "event_count": 4,
                },
            )
            with zipfile.ZipFile(target) as bundle:
                self.assertEqual(
                    set(bundle.namelist()),
                    {"diagnostics.json", "summary.json", "summary.txt", "logs/app.log"},
                )
                metadata = json.loads(bundle.read("diagnostics.json"))
                self.assertEqual(metadata["database_schema_version"], 1)
                self.assertNotIn("config_path", metadata["integration"])
                log = bundle.read("logs/app.log").decode("utf-8")
                self.assertNotIn("person@example.com", log)
                self.assertNotIn("C:\\Users", log)

    def test_snapshot_and_export_never_include_raw_latency_keys_or_arbitrary_text(self):
        from watched_kettle.application.diagnostics import _safe_snapshot
        from watched_kettle.features.project_activity.service import (
            ProjectActivityService,
        )
        from watched_kettle.activity_diagnostics import diagnostic_ref

        activity = ProjectActivityService()
        for source in ("codex", "claude_code", "antigravity"):
            activity.observe(
                dict(
                    source=source,
                    session_id="private-id",
                    event="prompt",
                    agent_scope="main",
                )
            )
        snapshot = {
            "project_activity": activity.diagnostics(),
            "last_error": "private-email@example.org",
            "extra": "private-text",
        }
        safe = _safe_snapshot(snapshot)
        self.assertNotIn("private", json.dumps(safe))
        self.assertEqual(
            set(safe["project_activity"]["latency"]),
            {
                diagnostic_ref(prefix + "private-id")
                for prefix in ("", "claude_code:", "antigravity:")
            },
        )
        with TemporaryDirectory() as tmp:
            paths = AppPaths(Path(tmp))
            path = configure_logging(paths.logs)
            log_event("application.runtime", "started")
            close_logging()
            for name in ("app.log.extra", "app.log.legacy", "app.log.4"):
                (paths.logs / name).write_text("private-text")
            row = json.loads(path.read_text().splitlines()[0])
            with path.open("a") as f:
                f.write("broken private-line\n")
                for change in (
                    {
                        "message": "private-text",
                        "thread_ref": "private-id",
                        "reason": "private-title",
                        "prompt": "private-prompt",
                        "command": "private-command",
                        "path": "C:/private-path",
                    },
                    {"event": "private-event"},
                    {"schema": 2},
                ):
                    f.write(json.dumps(row | change) + "\n")
            with zipfile.ZipFile(
                DiagnosticsExporter(paths, 1).export(Path(tmp) / "sample", snapshot)
            ) as z:
                self.assertNotIn("logs/app.log.legacy", z.namelist())
                self.assertEqual(json.loads(z.read("diagnostics.json"))["excluded"], 3)
                self.assertNotIn(b"private", b"".join(z.read(n) for n in z.namelist()))

    def test_utf8_and_multiline_records_rotate_before_byte_limit(self):
        with TemporaryDirectory() as directory:
            with patch("watched_kettle.application.logging.MAX_LOG_BYTES", 500):
                configure_logging(Path(directory))
                logger = logging.getLogger(LOGGER_NAME)
                for index in range(30):
                    logger.info("%s %s\n%s", index, "가나다라" * 12, "마바사아" * 4)
            close_logging()
            files = list(Path(directory).glob("app.log*"))
            self.assertEqual(len(files), 4)
            for path in files:
                self.assertLessEqual(path.stat().st_size, 500)
                self.assertIn("가나다라", path.read_text(encoding="utf-8"))

    def test_export_rejects_valid_tokens_in_wrong_identifier_fields(self):
        from watched_kettle.application.diagnostic_schema import safe_row

        fields = dict(
            operation_id="started",
            trace_id="unknown",
            source="named_pipe",
            transport="codex",
            version="ok",
            attempt="timeout",
            thread_ref="not-a-hash",
        )
        clean = safe_row(
            dict(
                component="application.app",
                event="started",
                run_id="a" * 32,
                schema=1,
                ts="2026-12-12T00:00:00Z",
                level="INFO",
                **fields,
            )
        )
        self.assertIsNotNone(clean)
        self.assertTrue(fields.keys().isdisjoint(clean))

    def test_serializes_once_and_preserves_previous_zip_on_failure(self):
        from threading import Event
        from concurrent.futures import CancelledError

        with TemporaryDirectory() as tmp:
            paths = AppPaths(Path(tmp))
            configure_logging(paths.logs)
            with patch(
                "watched_kettle.application.logging.json.dumps", wraps=json.dumps
            ) as dumps:
                log_event("application.app", "started")
                self.assertEqual(dumps.call_count, 1)
            close_logging()
            target = Path(tmp) / "prior.zip"
            target.write_bytes(b"prior")
            exporter = DiagnosticsExporter(paths, 1)
            with patch.object(exporter, "_write_zip", side_effect=OSError):
                with self.assertRaises(OSError):
                    exporter.begin_export(target, {}).result(5)
            gate = Event()
            with patch.object(
                exporter, "_write_zip", side_effect=lambda *_, **kw: gate.wait(5)
            ):
                future = exporter.begin_export(target, {})
                with self.assertRaises(RuntimeError):
                    exporter.begin_export(target, {})
                exporter.cancel.set()
                gate.set()
                with self.assertRaises(CancelledError):
                    future.result(5)
            exporter.shutdown()
            self.assertEqual(target.read_bytes(), b"prior")
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_reopen_does_not_write_to_linked_log(self):
        from watched_kettle.application.logging import pause_log_writes, logging_status

        with TemporaryDirectory() as tmp:
            paths = AppPaths(Path(tmp))
            path = configure_logging(paths.logs)
            protected = paths.logs / "other"
            protected.write_bytes(b"preserve")
            try:
                with self.assertRaises(OSError):
                    with pause_log_writes(path):
                        path.unlink()
                        path.hardlink_to(protected)
                service = DiagnosticsExporter(paths, 1)
                self.assertTrue(service.clear())
                self.assertTrue(path.exists())
                log_event("application.app", "started")
                self.assertGreater(logging_status()["write_failures"], 0)
                self.assertEqual(protected.read_bytes(), b"preserve")
                with zipfile.ZipFile(service.export(Path(tmp) / "sample.zip")) as z:
                    self.assertNotIn("logs/app.log", z.namelist())
                path.unlink()
                log_event("application.app", "started")
                self.assertEqual(json.loads(path.read_text())["event"], "started")
                service.shutdown()
            finally:
                close_logging()

    def test_paths_keep_logs_beside_other_user_data(self):
        paths = AppPaths(Path("data-root"))
        self.assertEqual(paths.logs, Path("data-root") / "logs")

    def test_incident_summary_groups_outages_recoveries_refusals_and_window_restores(
        self,
    ):
        from datetime import datetime, timedelta, timezone
        from watched_kettle.application.diagnostics import read_logs
        from watched_kettle.application.log_summary import (
            incidents,
            report,
            summary_files,
        )

        now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
        run_a = "a" * 32
        run_b = "b" * 32
        thread_unknown = "1" * 10
        thread_main = "2" * 10
        op_id = "c" * 32

        def row(minutes_ago, component, event, level="INFO", run_id=run_a, **fields):
            stamp = (
                (now - timedelta(minutes=minutes_ago))
                .isoformat()
                .replace("+00:00", "Z")
            )
            return dict(
                schema=LOG_SCHEMA_VERSION,
                ts=stamp,
                level=level,
                run_id=run_id,
                component=component,
                event=event,
                **fields,
            )

        raw_rows = [
            # Unknown conversation RPC -32600 counts as refusal, not an error.
            row(
                60,
                "features.project_metadata",
                "metadata_target_selected",
                thread_ref=thread_unknown,
                generation=1,
                target_version=1,
                scope="unknown",
            ),
            row(
                59,
                "features.project_metadata",
                "metadata_failed",
                "WARNING",
                thread_ref=thread_unknown,
                generation=1,
                target_version=1,
                rpc_code=-32600,
            ),
            # Repeated metadata failures collapse into 1 error until recovered,
            # and a matching transport timeout on the same trace_id is not double-counted.
            row(
                50,
                "features.project_metadata",
                "metadata_target_selected",
                thread_ref=thread_main,
                generation=1,
                target_version=1,
                scope="main",
            ),
            row(
                49,
                "integrations.codex_app_server",
                "request_timeout",
                "WARNING",
                trace_id="h1-1",
                error_code="timeout",
            ),
            row(
                49,
                "features.project_metadata",
                "metadata_failed",
                "WARNING",
                thread_ref=thread_main,
                generation=1,
                target_version=1,
                trace_id="h1-1",
                error_code="timeout",
            ),
            row(
                48,
                "integrations.codex_app_server",
                "request_timeout",
                "WARNING",
                trace_id="h1-2",
                operation="thread/read",
                thread_ref=thread_main,
                error_code="timeout",
            ),
            row(
                48,
                "features.project_metadata",
                "metadata_failed",
                "WARNING",
                thread_ref=thread_main,
                generation=1,
                target_version=1,
                error_code="timeout",
            ),
            row(
                47,
                "features.project_metadata",
                "metadata_recovered",
                thread_ref=thread_main,
                generation=1,
                target_version=1,
            ),
            # Shutdown-closed metadata lookup is not counted as an outage.
            row(
                46,
                "features.project_metadata",
                "metadata_failed",
                "WARNING",
                thread_ref=thread_main,
                generation=1,
                target_version=1,
                error_code="closed",
            ),
            # Target removal closes the active bucket so a new registration counts separately,
            # and a restart (run_b) does not merge with run_a.
            row(
                40,
                "features.project_metadata",
                "metadata_target_removed",
                thread_ref=thread_main,
                generation=1,
                target_version=1,
            ),
            row(
                35,
                "integrations.antigravity_cli_usage",
                "fetch_failed",
                "WARNING",
                run_id=run_b,
                error_code="timeout",
            ),
            # Probe events with the same operation_id collapse into 1 account outage.
            row(
                30,
                "integrations.account_monitor",
                "probe_request_failed",
                "WARNING",
                operation_id=op_id,
                error_code="timeout",
            ),
            row(
                30,
                "integrations.account_monitor",
                "probe_finished",
                "WARNING",
                operation_id=op_id,
                error_code="timeout",
            ),
            row(
                25,
                "integrations.account_monitor",
                "probe_recovered",
                operation_id="d" * 32,
            ),
            # Quick topmost loss + restore within 2s counts as restore, not warning.
            dict(
                schema=LOG_SCHEMA_VERSION,
                ts=(now - timedelta(minutes=20, seconds=1))
                .isoformat()
                .replace("+00:00", "Z"),
                level="WARNING",
                run_id=run_a,
                component="pet.window",
                event="topmost_lost",
                window="DesktopPet",
            ),
            dict(
                schema=LOG_SCHEMA_VERSION,
                ts=(now - timedelta(minutes=20)).isoformat().replace("+00:00", "Z"),
                level="INFO",
                run_id=run_a,
                component="pet.window",
                event="topmost_restored",
                window="DesktopPet",
            ),
        ]
        with TemporaryDirectory() as tmp:
            paths = AppPaths(Path(tmp))
            paths.logs.mkdir(parents=True)
            (paths.logs / "app.log").write_text(
                "\n".join(json.dumps(item) for item in raw_rows) + "\n",
                encoding="utf-8",
            )
            logs, skipped = read_logs(paths.logs)
            self.assertEqual(skipped, 0)
            stats = report(incidents(logs), 2048, skipped, False, now=now)
            self.assertTrue(stats["day"]["short"])
            self.assertTrue(stats["week"]["short"])
            self.assertEqual(stats["day"]["errors"], 3)
            self.assertEqual(stats["day"]["warnings"], 0)
            self.assertEqual(stats["day"]["recoveries"], 2)
            self.assertEqual(stats["day"]["refusals"], 1)
            self.assertEqual(stats["day"]["restores"], 1)
            self.assertEqual(
                {
                    (g["source"], g["reason"]): g["count"]
                    for g in stats["day"]["groups"]
                },
                {
                    ("codex", "metadata"): 1,
                    ("antigravity", "timeout"): 1,
                    ("codex", "account"): 1,
                },
            )
            summary_json, summary_txt = summary_files(stats, detailed=True)
            self.assertEqual(summary_json["environment"]["mode"], "detailed")
            self.assertIn("mode = detailed", summary_txt)
            self.assertIn("Antigravity", summary_txt)

    def test_exporter_reuses_cache_clears_only_allowed_logs_and_resumes_writes(self):
        with TemporaryDirectory() as tmp:
            paths = AppPaths(Path(tmp))
            log_path = configure_logging(paths.logs)
            assert log_path is not None
            for i in range(5):
                log_event("application.runtime", "started", codex=bool(i % 2))
            (paths.logs / "app.log.1").write_text(
                log_path.read_text(encoding="utf-8"), encoding="utf-8"
            )
            (paths.logs / "app.log.legacy").write_text("keep-legacy", encoding="utf-8")
            (paths.logs / "notes.txt").write_text("keep-notes", encoding="utf-8")
            paths.database.write_text("keep-db", encoding="utf-8")

            exporter = DiagnosticsExporter(paths, 1)
            self.addCleanup(exporter.shutdown)
            with patch(
                "watched_kettle.application.diagnostics.read_logs",
                side_effect=__import__(
                    "watched_kettle.application.diagnostics", fromlist=["read_logs"]
                ).read_logs,
            ) as reader:
                first = exporter.refresh()
                second = exporter.refresh()
                self.assertEqual(reader.call_count, 1)
                self.assertGreater(first["bytes"], 0)
                self.assertEqual(first["bytes"], second["bytes"])

            # Partial failure keeps remaining byte count accurate.
            backup = paths.logs / "app.log.1"
            original_unlink = Path.unlink

            def fail_backup(target_path, *args, **kwargs):
                if target_path == backup:
                    raise PermissionError("locked")
                return original_unlink(target_path, *args, **kwargs)

            with patch.object(Path, "unlink", fail_backup):
                self.assertTrue(exporter.clear())
            self.assertTrue(backup.is_file())
            self.assertEqual(exporter.snapshot()["bytes"], backup.stat().st_size)

            # Full clear removes allowed logs, preserves protected files, and resumes writes.
            self.assertFalse(exporter.clear())
            self.assertFalse(backup.exists())
            self.assertEqual(exporter.snapshot()["bytes"], 0)
            self.assertEqual(
                (paths.logs / "app.log.legacy").read_text(encoding="utf-8"),
                "keep-legacy",
            )
            self.assertEqual(
                (paths.logs / "notes.txt").read_text(encoding="utf-8"), "keep-notes"
            )
            self.assertEqual(paths.database.read_text(encoding="utf-8"), "keep-db")

            log_event("application.runtime", "started", codex=True)
            refreshed = exporter.refresh()
            self.assertGreater(refreshed["bytes"], 0)
            self.assertTrue(refreshed["latest"])
            exporter.shutdown()
            close_logging()


if __name__ == "__main__":
    unittest.main()
