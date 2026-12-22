"""Regression tests for Antigravity hooks, transcripts, activity cards, and usage."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from watched_kettle import hook_bridge_entrypoint
from watched_kettle.features.integrations.activation import (
    ToolActivation,
    tool_providers,
)
from watched_kettle.features.notifications.actions import (
    ActionTarget,
    NotificationActionRouter,
)
from watched_kettle.features.project_activity.service import (
    ProjectActivityService,
    row_status_label,
)
from watched_kettle.integrations.antigravity_hooks import (
    antigravity_client,
    normalize_antigravity_hook,
)
from watched_kettle.integrations.antigravity_install import (
    AntigravityHookInstaller,
    build_managed_commands,
)
from watched_kettle.integrations.antigravity_launcher import (
    AntigravityLauncher,
    WindowsAntigravityLauncher,
    installed_antigravity,
    open_antigravity,
    summary_scope,
    transcript_cwd,
)
from watched_kettle.integrations.antigravity_status_line import (
    normalize_antigravity_status_line,
)
from watched_kettle.integrations.antigravity_status_line_install import (
    AntigravityStatusLineInstaller,
    build_antigravity_status_line_command,
    is_managed_antigravity_status_line,
)
from watched_kettle.integrations.antigravity_transcript import (
    AntigravityTranscriptMonitor,
    antigravity_detected,
)
from watched_kettle.integrations.agent_quota_rules import save_cached_rules
from watched_kettle.integrations.codex_hooks import (
    MAX_IPC_EVENT_BYTES,
    sanitize_pet_event,
)
from watched_kettle.storage.antigravity_repository import AntigravityRepository
from watched_kettle.storage.database import DatabaseManager
from watched_kettle.usage.antigravity_limits import (
    LOCAL_ACCOUNT,
    QuotaSample,
    bucket,
    group_label,
    samples_from_payload,
    threshold_notices,
)
from watched_kettle.usage.antigravity_service import AntigravityUsageService
from watched_kettle.usage.models import (
    UsageSnapshot,
    usage_limit_groups,
    usage_limit_options,
)
from watched_kettle.usage.widget_state import widget_state


class AntigravityHooksAndInstallTests(unittest.TestCase):
    def test_normalize_lifecycle_hooks_and_outcomes(self):
        start = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "cwd": "C:/repo/demo",
            }
        )
        self.assertEqual(start["source"], "antigravity")
        self.assertEqual(start["event"], "prompt")
        self.assertEqual(start["session_id"], "conv-1")
        self.assertEqual(start["event_id"], "inv-1")
        self.assertNotIn("turn_id", start)
        self.assertEqual(start["project_label"], "demo")
        self.assertEqual(len(start["project_ref"]), 16)

        ask = normalize_antigravity_hook(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "toolCall": {"id": "c1", "name": "ask_question"},
            }
        )
        self.assertEqual(ask["event"], "question_wait")

        limit = normalize_antigravity_hook(
            {
                "hookEventName": "Stop",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "terminationReason": "MAX_TOKEN_BUDGET_EXCEEDED",
            }
        )
        self.assertEqual(limit["event"], "failed")
        self.assertEqual(limit["outcome_reason"], "usage_limit")

        done_bg = normalize_antigravity_hook(
            {
                "hookEventName": "Stop",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": False,
            }
        )
        self.assertEqual(done_bg["event"], "done")
        self.assertEqual(done_bg["background_count"], 1)

        swarm_park = normalize_antigravity_hook(
            {
                "hookEventName": "Stop",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "terminationReason": "SWARM_WAIT",
                "fullyIdle": False,
            }
        )
        self.assertEqual(swarm_park["event"], "done")
        self.assertEqual(swarm_park["background_count"], 1)

        err = normalize_antigravity_hook(
            {
                "hookEventName": "Stop",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "terminationReason": "ERROR",
            }
        )
        self.assertEqual(err["event"], "failed")
        self.assertEqual(err["outcome_reason"], "provider_error")

        canceled = normalize_antigravity_hook(
            {
                "hookEventName": "Stop",
                "conversationId": "conv-1",
                "invocationNum": 1,
                "terminationReason": "USER_CANCELED",
            }
        )
        self.assertEqual(canceled["event"], "cancelled")

    def test_hook_installer_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            hooks_path = Path(folder) / "config" / "hooks.json"
            commands = build_managed_commands(
                executable=Path("C:/App/WatchedKettleHookBridge.exe")
            )
            installer = AntigravityHookInstaller(
                settings_path=hooks_path,
                commands=commands,
            )
            self.assertEqual(installer.inspect().state, "not_installed")
            plan = installer.preview_install()
            self.assertTrue(plan.can_apply)
            self.assertTrue(plan.has_changes)
            result = installer.apply(plan)
            self.assertEqual(result.status.state, "installed")
            self.assertEqual(result.status.installed_events, 5)

            remove_plan = installer.preview_remove()
            self.assertTrue(remove_plan.can_apply)
            removed = installer.apply(remove_plan)
            self.assertEqual(removed.status.state, "not_installed")

    def test_antigravity_detected_requires_antigravity_artifacts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / ".gemini"
            self.assertFalse(antigravity_detected(root))

            # Gemini CLI files alone or an empty config folder are not Antigravity.
            root.mkdir()
            (root / "settings.json").write_text("{}", encoding="utf-8")
            (root / "tmp").mkdir()
            (root / "config").mkdir()
            self.assertFalse(antigravity_detected(root))

            (root / "config" / "hooks.json").write_text("{}", encoding="utf-8")
            self.assertTrue(antigravity_detected(root))

        for marker in ("antigravity", "antigravity-cli", "antigravity-ide", "brain"):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / marker).mkdir()
                self.assertTrue(antigravity_detected(root), marker)

    def test_antigravity_messages_do_not_mention_claude_code(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            hooks_path = root / "config" / "hooks.json"
            commands = build_managed_commands(
                executable=Path("C:/App/WatchedKettleHookBridge.exe")
            )
            installer = AntigravityHookInstaller(
                settings_path=hooks_path,
                commands=commands,
            )
            install_plan = installer.preview_install()
            for text in (
                install_plan.status_before.message,
                *install_plan.changes,
                *install_plan.warnings,
            ):
                self.assertNotIn("Claude Code", text)

            hooks_path.parent.mkdir(parents=True)
            hooks_path.write_text(
                json.dumps({"watched-kettle": {"enabled": False}}),
                encoding="utf-8",
            )
            self.assertNotIn("Claude Code", installer.inspect().message)
            remove_plan = installer.preview_remove()
            for text in (*remove_plan.changes, *remove_plan.warnings):
                self.assertNotIn("Claude Code", text)

            hooks_path.write_text("{bad json", encoding="utf-8")
            self.assertNotIn("Claude Code", installer.inspect().message)

            status_path = root / "antigravity-cli" / "settings.json"
            sidecar = root / "runtime" / "antigravity-status-line.json"
            sl_installer = AntigravityStatusLineInstaller(
                settings_path=status_path,
                sidecar_path=sidecar,
                command='"C:/App/WatchedKettleHookBridge.exe" --antigravity-status-line',
            )
            sl_plan = sl_installer.preview_install()
            for text in (*sl_plan.changes, *sl_plan.warnings):
                self.assertNotIn("Claude Code", text)
            sl_installer.apply(sl_plan)
            sl_remove = sl_installer.preview_remove()
            for text in (*sl_remove.changes, *sl_remove.warnings):
                self.assertNotIn("Claude Code", text)
            status_path.write_text("{bad json", encoding="utf-8")
            self.assertNotIn("Claude Code", sl_installer.inspect().message)

            class BrokenStatusLine:
                def preview_install(self):
                    raise RuntimeError("boom")

                def preview_remove(self):
                    raise RuntimeError("boom")

            activation = ToolActivation(
                type("Prefs", (), {"settings": None})(),
                {
                    "antigravity": installer,
                    "antigravity_status_line": BrokenStatusLine(),
                },
                switches={"antigravity": lambda _v: None},
            )
            for enabled in (True, False):
                act_plan = activation.preview("antigravity", enabled)
                for text in (*act_plan.changes, *act_plan.warnings):
                    self.assertNotIn("Claude Code", text)

    def test_antigravity_launcher_avoids_pet_forbidden_imports(self):
        from scripts.check_edition_modules import PET_FORBIDDEN
        from tests.test_bubble_architecture import violations

        launcher_path = (
            Path(__file__).resolve().parents[1]
            / "watched_kettle"
            / "integrations"
            / "antigravity_launcher.py"
        )
        links_path = launcher_path.with_name("launcher_links.py")
        for module, path in (
            ("watched_kettle.integrations.antigravity_launcher", launcher_path),
            ("watched_kettle.integrations.launcher_links", links_path),
        ):
            found = violations(path.read_text(encoding="utf-8"), module, PET_FORBIDDEN)
            self.assertEqual(found, [], module)

    def test_quota_trend_draws_one_group_and_names_a_fallback(self):
        from types import SimpleNamespace

        now = datetime.now(timezone.utc)

        def sample(window, minutes, used):
            return SimpleNamespace(
                window=window,
                observed_at=now - timedelta(minutes=minutes),
                used_percent=used,
                resets_at=now + timedelta(hours=3),
            )

        service = SimpleNamespace(
            _history=[
                sample("carbon|five_hour", 30, 50.0),
                sample("argon|five_hour", 20, 10.0),
                sample("argon|five_hour", 10, 20.0),
            ]
        )
        line = AntigravityUsageService._quota_trend(service)["five_hour"]
        self.assertEqual(line["group"], "Gemini 4 Argon")
        self.assertEqual(line["now_remaining"], 80.0)
        self.assertEqual(line["observed"], 2)

        service._history.append(sample("gemini|five_hour", 5, 30.0))
        line = AntigravityUsageService._quota_trend(service)["five_hour"]
        self.assertNotIn("group", line)
        self.assertEqual(line["now_remaining"], 70.0)

        # A group seen only yesterday gives way to one seen today.
        service._history = [
            sample("gemini|five_hour", 26 * 60, 30.0),
            sample("carbon|five_hour", 10, 40.0),
        ]
        line = AntigravityUsageService._quota_trend(service)["five_hour"]
        self.assertEqual(line["group"], "Gemini 4 Carbon")
        self.assertEqual(line["now_remaining"], 60.0)

    def test_internal_scope_marker_from_launching_tool(self):
        payload = {"hookEventName": "PreInvocation", "conversationId": "review-1"}
        internal = normalize_antigravity_hook(
            payload, environ={**os.environ, "WATCHED_KETTLE_AGENT_SCOPE": "internal"}
        )
        self.assertEqual(internal["agent_scope"], "internal")

        child = normalize_antigravity_hook(
            {**payload, "conversationId": "review-2", "parentConversationId": "p-1"},
            environ={**os.environ, "WATCHED_KETTLE_AGENT_SCOPE": "internal"},
        )
        self.assertEqual(child["agent_scope"], "internal")
        self.assertEqual(child["parent_session_id"], "p-1")

        # The marker only hides sessions; it cannot claim any other scope.
        for value in ("main", "subagent", "INTERNAL", ""):
            with self.subTest(value=value):
                event = normalize_antigravity_hook(
                    payload, environ={**os.environ, "WATCHED_KETTLE_AGENT_SCOPE": value}
                )
                self.assertEqual(event["agent_scope"], "main")

    def test_normalize_subagent_from_stdin_and_summary_db(self):
        # 1. Explicit stdin parent/subagent fields.
        by_parent = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "worker-1",
                "parentConversationId": "coord-1",
            }
        )
        self.assertEqual(by_parent["agent_scope"], "subagent")
        self.assertEqual(by_parent["parent_session_id"], "coord-1")

        by_parent_session = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "worker-2",
                "parent_session_id": "coord-2",
            }
        )
        self.assertEqual(by_parent_session["agent_scope"], "subagent")
        self.assertEqual(by_parent_session["parent_session_id"], "coord-2")

        by_depth = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "worker-3",
                "nestingDepth": 1,
            }
        )
        self.assertEqual(by_depth["agent_scope"], "subagent")
        self.assertNotIn("parent_session_id", by_depth)

        by_flag = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "worker-4",
                "isSubagent": True,
            }
        )
        self.assertEqual(by_flag["agent_scope"], "subagent")

        self_parent = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "coord-self",
                "parentConversationId": "coord-self",
            }
        )
        self.assertEqual(self_parent["agent_scope"], "main")
        self.assertNotIn("parent_session_id", self_parent)

        # 2. Read-only conversation_summaries.db lookup across candidate sources.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cli_dir = root / "antigravity-cli"
            ide_dir = root / "antigravity-ide"
            cli_dir.mkdir(parents=True)
            ide_dir.mkdir(parents=True)
            cli_db = cli_dir / "conversation_summaries.db"
            ide_db = ide_dir / "conversation_summaries.db"
            for db_file, rows in (
                (
                    cli_db,
                    [
                        ("main-cli", "", 0),
                        ("sub-cli", "main-cli", 1),
                        ("sub-depth-only", "", 2),
                        ("self-db", "self-db", 0),
                    ],
                ),
                (ide_db, [("sub-ide", "main-ide", 1)]),
            ):
                conn = sqlite3.connect(db_file)
                try:
                    conn.execute(
                        "CREATE TABLE conversation_summaries ("
                        "conversation_id TEXT PRIMARY KEY, "
                        "parent_conversation_id TEXT NOT NULL DEFAULT '', "
                        "nesting_depth INTEGER NOT NULL DEFAULT 0)"
                    )
                    conn.executemany(
                        "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                        rows,
                    )
                    conn.commit()
                finally:
                    conn.close()

            t_path = str(cli_dir / "brain" / "main-cli" / "logs" / "transcript.jsonl")
            main_ev = normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "main-cli",
                    "transcriptPath": t_path,
                }
            )
            self.assertEqual(main_ev["agent_scope"], "main")
            self.assertNotIn("parent_session_id", main_ev)

            sub_transcript = normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "sub-cli",
                    "transcriptPath": str(
                        cli_dir / "brain" / "sub-cli" / "logs" / "transcript.jsonl"
                    ),
                }
            )
            self.assertEqual(sub_transcript["agent_scope"], "subagent")
            self.assertEqual(sub_transcript["parent_session_id"], "main-cli")

            sub_artifact = normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "sub-ide",
                    "artifactDirectoryPath": str(ide_dir / "brain" / "sub-ide"),
                }
            )
            self.assertEqual(sub_artifact["agent_scope"], "subagent")
            self.assertEqual(sub_artifact["parent_session_id"], "main-ide")

            sub_appdata = normalize_antigravity_hook(
                {"hookEventName": "PreInvocation", "conversationId": "sub-depth-only"},
                environ={"ANTIGRAVITY_APP_DATA_DIR": str(cli_dir)},
            )
            self.assertEqual(sub_appdata["agent_scope"], "subagent")
            self.assertNotIn("parent_session_id", sub_appdata)

            sub_gemini = normalize_antigravity_hook(
                {"hookEventName": "PreInvocation", "conversationId": "sub-cli"},
                environ={"GEMINI_CONFIG_DIR": str(root)},
            )
            self.assertEqual(sub_gemini["agent_scope"], "subagent")
            self.assertEqual(sub_gemini["parent_session_id"], "main-cli")

            self_db = normalize_antigravity_hook(
                {"hookEventName": "PreInvocation", "conversationId": "self-db"},
                environ={"GEMINI_CONFIG_DIR": str(root)},
            )
            self.assertEqual(self_db["agent_scope"], "main")
            self.assertNotIn("parent_session_id", self_db)

            # 3. Fail-open on missing, old-schema, corrupt, or locked DB.
            missing = normalize_antigravity_hook(
                {"hookEventName": "PreInvocation", "conversationId": "unknown-id"},
                environ={"GEMINI_CONFIG_DIR": str(root / "missing")},
            )
            self.assertEqual(missing["agent_scope"], "main")

            with patch(
                "watched_kettle.integrations.antigravity_hooks.sqlite3.connect",
                side_effect=sqlite3.OperationalError("database is locked"),
            ):
                locked = normalize_antigravity_hook(
                    {"hookEventName": "PreInvocation", "conversationId": "sub-cli"},
                    environ={"GEMINI_CONFIG_DIR": str(root)},
                )
            self.assertEqual(locked["agent_scope"], "main")

            old_root = root / "old"
            old_cli = old_root / "antigravity-cli"
            old_cli.mkdir(parents=True)
            old_db = old_cli / "conversation_summaries.db"
            conn = sqlite3.connect(old_db)
            try:
                conn.execute(
                    "CREATE TABLE conversation_summaries ("
                    "conversation_id TEXT PRIMARY KEY, title TEXT)"
                )
                conn.execute(
                    "INSERT INTO conversation_summaries VALUES (?, ?)",
                    ("legacy-1", "Old title"),
                )
                conn.commit()
            finally:
                conn.close()
            old_ev = normalize_antigravity_hook(
                {"hookEventName": "PreInvocation", "conversationId": "legacy-1"},
                environ={"GEMINI_CONFIG_DIR": str(old_root)},
            )
            self.assertEqual(old_ev["agent_scope"], "main")

            old_db.write_bytes(b"corrupt-bytes")
            corrupt_ev = normalize_antigravity_hook(
                {"hookEventName": "PreInvocation", "conversationId": "legacy-1"},
                environ={"GEMINI_CONFIG_DIR": str(old_root)},
            )
            self.assertEqual(corrupt_ev["agent_scope"], "main")


class AntigravityTranscriptAndActivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_transcript_monitor_emits_title_and_tool_waits(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            log_dir = (
                root
                / "antigravity-cli"
                / "brain"
                / "conv-42"
                / ".system_generated"
                / "logs"
            )
            log_dir.mkdir(parents=True)
            transcript = log_dir / "transcript.jsonl"
            user_entry = {
                "step_index": 0,
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-17T01:00:00Z",
                "content": "<user_information>\nCommand Working Directory: C:\\repo\\my-app\n</user_information>\n<USER_REQUEST>\nFix the login button\n</USER_REQUEST>",
            }
            transcript.write_text(json.dumps(user_entry) + "\n", encoding="utf-8")
            monitor = AntigravityTranscriptMonitor(config_dir=root)
            titles = []
            events = []
            monitor.title_detected.connect(
                lambda cid, title: titles.append((cid, title))
            )
            monitor.payload_detected.connect(events.append)
            try:
                monitor.observe(
                    {
                        "source": "antigravity",
                        "event": "prompt",
                        "session_id": "conv-42",
                        "turn_id": "inv-1",
                    }
                )
                self.assertEqual(titles, [("conv-42", "Fix the login button")])
                planner_entry = {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-17T01:00:05Z",
                    "tool_calls": [{"id": "call-1", "name": "ask_question"}],
                }
                with transcript.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(planner_entry) + "\n")
                monitor.poll()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["event"], "question_wait")
            finally:
                monitor.close()

    def test_project_activity_cards_for_antigravity(self):
        service = ProjectActivityService(duration=lambda: 10)
        service.set_antigravity_title("conv-7", "Refactor usage service")
        start_event = normalize_antigravity_hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "conv-7",
                "invocationNum": 1,
                "cwd": "C:/repo/watched-kettle",
            }
        )
        service.observe(start_event)
        self.assertEqual(len(service.cards), 1)
        card = service.cards[0]
        self.assertEqual(card.source, "antigravity")
        self.assertEqual(card.label, "watched-kettle")
        self.assertEqual(card.rows[0].title, "Refactor usage service")

        subagent_event = normalize_antigravity_hook(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-7",
                "invocationNum": 1,
                "toolCall": {"id": "sub-1", "name": "invoke_subagent"},
            }
        )
        service.observe(subagent_event)
        self.assertTrue(service.cards[0].rows[0].subagent_waiting)
        self.assertTrue(row_status_label(service.cards[0].rows[0]))

    def test_same_session_shows_bubble_again_after_completion_dismissal(self):
        clock = [100.0]
        service = ProjectActivityService(
            now=lambda: clock[0],
            wall_now=lambda: clock[0],
            duration=8.0,
        )
        for surface, transcript_path in (
            (
                "cli",
                "C:/Users/example/.gemini/antigravity-cli/brain/conv-same/logs/transcript.jsonl",
            ),
            (
                "app",
                "C:/Users/example/.gemini/antigravity/brain/conv-app/logs/transcript.jsonl",
            ),
        ):
            conv_id = f"conv-{surface}"
            with self.subTest(surface=surface):
                for inv in (0, 1, 2):
                    self.assertTrue(
                        service.observe(
                            normalize_antigravity_hook(
                                {
                                    "hookEventName": "PreInvocation",
                                    "conversationId": conv_id,
                                    "invocationNum": inv,
                                    "cwd": "C:/repo/watched-kettle",
                                    "transcriptPath": transcript_path,
                                }
                            )
                        )
                    )
                    row = service.cards[0].rows[0]
                    self.assertEqual(row.state, "running")

                # Transcript-detected ask_question wait is cleared when the next
                # model invocation starts after the user answers.
                service.observe(
                    {
                        "source": "antigravity",
                        "event": "question_wait",
                        "session_id": conv_id,
                        "agent_scope": "main",
                        "event_id": "step-1-0",
                    }
                )
                self.assertEqual(service.cards[0].rows[0].state, "waiting")
                service.observe(
                    normalize_antigravity_hook(
                        {
                            "hookEventName": "PreInvocation",
                            "conversationId": conv_id,
                            "invocationNum": 3,
                            "cwd": "C:/repo/watched-kettle",
                            "transcriptPath": transcript_path,
                        }
                    )
                )
                self.assertEqual(service.cards[0].rows[0].state, "running")

                service.observe(
                    normalize_antigravity_hook(
                        {
                            "hookEventName": "Stop",
                            "conversationId": conv_id,
                            "executionNum": 0,
                            "terminationReason": "NO_TOOL_CALL",
                            "fullyIdle": True,
                            "cwd": "C:/repo/watched-kettle",
                            "transcriptPath": transcript_path,
                        }
                    )
                )
                row = service.cards[0].rows[0]
                self.assertEqual(row.state, "done")
                self.assertTrue(row.completion_id)

                # User clicks X on the completed bubble row, then continues in
                # the same conversation session (both after 8s expiry and immediately).
                clock[0] += 10.0
                service.expire()
                row = service.cards[0].rows[0]
                service.dismiss_rows([row.completion_id])
                self.assertEqual(service.bubble_cards, ())

                for turn_round in ("after_expiry", "within_window"):
                    for inv in (0, 1):
                        service.observe(
                            normalize_antigravity_hook(
                                {
                                    "hookEventName": "PreInvocation",
                                    "conversationId": conv_id,
                                    "invocationNum": inv,
                                    "cwd": "C:/repo/watched-kettle",
                                    "transcriptPath": transcript_path,
                                }
                            )
                        )
                        self.assertEqual(
                            len(service.bubble_cards), 1, (surface, turn_round, inv)
                        )
                        self.assertEqual(
                            service.bubble_cards[0].rows[0].state,
                            "running",
                            (surface, turn_round, inv),
                        )
                    service.observe(
                        normalize_antigravity_hook(
                            {
                                "hookEventName": "Stop",
                                "conversationId": conv_id,
                                "executionNum": 0,
                                "terminationReason": "NO_TOOL_CALL",
                                "fullyIdle": True,
                                "cwd": "C:/repo/watched-kettle",
                                "transcriptPath": transcript_path,
                            }
                        )
                    )
                    done_row = service.bubble_cards[0].rows[0]
                    self.assertEqual(done_row.state, "done")
                    service.dismiss_rows([done_row.completion_id])
                    self.assertEqual(service.bubble_cards, ())
                self.assertEqual(service.rejected_events.get("closed_turn", 0), 0)

    def test_summary_db_title_overrides_first_prompt_and_updates_live(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cli_dir = root / "antigravity-cli"
            log_dir = cli_dir / "brain" / "conv-summary" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            transcript = log_dir / "transcript.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "status": "DONE",
                        "created_at": "2026-11-17T01:00:00Z",
                        "content": "<USER_REQUEST>\n야 잠깐만 답해봐\n</USER_REQUEST>",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            db_path = cli_dir / "conversation_summaries.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "CREATE TABLE conversation_summaries ("
                    "conversation_id TEXT PRIMARY KEY, "
                    "title TEXT NOT NULL DEFAULT '', "
                    "preview TEXT NOT NULL DEFAULT '', "
                    "workspace_uris TEXT NOT NULL DEFAULT '')"
                )
                conn.execute(
                    "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)",
                    (
                        "conv-summary",
                        "",
                        "야 잠깐만 답해봐",
                        '["file:///C:/repo/watched-kettle"]',
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            monitor = AntigravityTranscriptMonitor(config_dir=root)
            titles = []
            monitor.title_detected.connect(
                lambda cid, title: titles.append((cid, title))
            )
            try:
                monitor.observe(
                    {
                        "source": "antigravity",
                        "event": "prompt",
                        "session_id": "conv-summary",
                        "turn_id": "inv-1",
                    }
                )
                self.assertEqual(titles, [("conv-summary", "야 잠깐만 답해봐")])

                conn = sqlite3.connect(db_path)
                try:
                    conn.execute(
                        "UPDATE conversation_summaries SET title = ? WHERE conversation_id = ?",
                        ("Bubble Title Investigation", "conv-summary"),
                    )
                    conn.commit()
                finally:
                    conn.close()

                monitor.poll()
                self.assertEqual(
                    titles,
                    [
                        ("conv-summary", "야 잠깐만 답해봐"),
                        ("conv-summary", "Bubble Title Investigation"),
                    ],
                )
            finally:
                monitor.close()

    def test_client_detection_and_vscode_open_for_antigravity_cli(self):
        self.assertEqual(
            antigravity_client(
                {
                    "transcriptPath": "C:/Users/example/.gemini/antigravity-cli/brain/s1/logs/transcript.jsonl"
                },
                {"TERM_PROGRAM": "vscode"},
            ),
            "vscode-terminal",
        )
        self.assertEqual(
            antigravity_client(
                {},
                {
                    "ANTIGRAVITY_APP_DATA_DIR": "C:/Users/example/.gemini/antigravity-cli",
                    "TERM_PROGRAM": "vscode",
                },
            ),
            "vscode-terminal",
        )
        self.assertEqual(
            antigravity_client(
                {
                    "transcriptPath": "C:/Users/example/.gemini/antigravity-ide/brain/s1/logs/transcript.jsonl"
                },
                {"TERM_PROGRAM": "vscode"},
            ),
            "ide",
        )
        self.assertEqual(antigravity_client({}, {}), "cli")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cli_dir = root / "antigravity-cli"
            log_dir = cli_dir / "brain" / "conv-open" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            (log_dir / "transcript.jsonl").write_text(
                json.dumps(
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "content": "<user_information>\nCommand Working Directory: C:\\repo\\my-app\n</user_information>\n<USER_REQUEST>\nHello\n</USER_REQUEST>",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(transcript_cwd("conv-open", root), "C:\\repo\\my-app")

            opened_urls = []
            app_calls = []
            launcher = AntigravityLauncher(
                app_opener=lambda: (
                    app_calls.append(True) or type("Res", (), {"opened": True})()
                ),
                available=True,
                url_opener=lambda url: opened_urls.append(url.toString()) or True,
                vscode_available=True,
                cwd_reader=lambda sid: transcript_cwd(sid, root),
            )
            self.assertEqual(launcher.label("vscode-terminal"), "창 열기")
            self.assertEqual(launcher.open("conv-open", "vscode-terminal"), (True, ""))
            self.assertEqual(opened_urls, ["vscode://file/C:/repo/my-app"])
            self.assertEqual(app_calls, [])

            # The app only comes forward, so the row does not promise the
            # conversation; the IDE brings its window forward.
            self.assertEqual(launcher.label("app"), "앱 열기")
            self.assertEqual(launcher.label("ide"), "창 열기")
            self.assertEqual(launcher.open("conv-open", "app"), (True, ""))
            self.assertEqual(len(app_calls), 1)
            failing_launcher = AntigravityLauncher(
                app_opener=lambda: type(
                    "Res", (), {"opened": False, "message": "Antigravity failed"}
                )(),
                available=True,
            )
            self.assertEqual(
                failing_launcher.open("conv-open", "app"),
                (False, "Antigravity failed"),
            )

            class FakeAntigravityBackend:
                def __init__(self, installs=(), wins=()):
                    self._installs = tuple(installs)
                    self._wins = tuple(wins)
                    self.activated = []
                    self.started = []

                def installations(self):
                    return self._installs

                def windows(self):
                    return self._wins

                def activate(self, hwnd):
                    self.activated.append(hwnd)
                    return True

                def start(self, inst):
                    self.started.append(inst)
                    return True

            exe = root / "Programs" / "antigravity" / "Antigravity.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")
            from watched_kettle.integrations.windows_apps import AppInstallation

            backend = FakeAntigravityBackend(installs=(AppInstallation(exe),))
            self.assertTrue(installed_antigravity(backend))
            self.assertFalse(installed_antigravity(FakeAntigravityBackend()))
            res = open_antigravity(backend)
            self.assertTrue(res.opened)
            self.assertEqual(res.operation, "started")
            with (
                patch.dict(os.environ, {"LOCALAPPDATA": str(root)}),
                patch.object(
                    WindowsAntigravityLauncher,
                    "registered_executable",
                    return_value=None,
                ),
            ):
                win_launcher = WindowsAntigravityLauncher()
                self.assertEqual(win_launcher.installations(), (AppInstallation(exe),))
            opened_cli, msg_cli = launcher.open("conv-open", "cli")
            self.assertFalse(opened_cli)
            self.assertIn("터미널", msg_cli)

            router_urls = []
            internal = []
            router = NotificationActionRouter(
                opener=lambda url: router_urls.append(url.toString()) or True
            )
            router.internal_open = lambda target: internal.append(target) or True
            router.claude_code_client = {"antigravity:conv-open": "vscode-terminal"}.get
            router.antigravity_launcher._vscode_available = True
            router.antigravity_launcher.cwd_reader = lambda sid: transcript_cwd(
                sid, root
            )
            token = router.register("thread", "antigravity:conv-open")
            self.assertTrue(router.open(token))
            self.assertEqual(router_urls, ["vscode://file/C:/repo/my-app"])
            self.assertEqual(internal, [])
            router.claude_code_client = {"antigravity:conv-cli": "cli"}.get
            cli_token = router.register("thread", "antigravity:conv-cli")
            self.assertTrue(router.open(cli_token))
            self.assertEqual(internal, [ActionTarget("projects")])

    def test_summary_scope_and_transcript_monitor_subagent_isolation(self):
        from watched_kettle.integrations import antigravity_transcript

        self.assertIs(antigravity_transcript.summary_scope, summary_scope)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cli_dir = root / "antigravity-cli"
            log_dir = cli_dir / "brain" / "sub-worker-1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            transcript = log_dir / "transcript.jsonl"
            transcript.write_text("", encoding="utf-8")

            # Missing DB fails open.
            self.assertEqual(
                summary_scope("sub-worker-1", config_dir=root),
                ("", 0),
            )
            self.assertEqual(summary_scope("../bad", config_dir=root), ("", 0))

            monitor = AntigravityTranscriptMonitor(config_dir=root)
            titles = []
            payloads = []
            monitor.title_detected.connect(
                lambda cid, title: titles.append((cid, title))
            )
            monitor.payload_detected.connect(payloads.append)
            try:
                # Incoming subagent/internal payloads are never watched.
                monitor.observe(
                    {
                        "source": "antigravity",
                        "event": "prompt",
                        "session_id": "sub-ignored",
                        "agent_scope": "subagent",
                    }
                )
                monitor.observe(
                    {
                        "source": "antigravity",
                        "event": "prompt",
                        "session_id": "internal-ignored",
                        "agent_scope": "internal",
                    }
                )
                self.assertEqual(monitor.watched_sessions, ())

                # Start watching before summary DB has the row (race window).
                monitor.observe(
                    {
                        "source": "antigravity",
                        "event": "prompt",
                        "session_id": "sub-worker-1",
                        "agent_scope": "main",
                    }
                )
                self.assertEqual(monitor.watched_sessions, ("sub-worker-1",))
                self.assertEqual(titles, [])
                self.assertEqual(payloads, [])

                # Delayed write to conversation_summaries.db + transcript activity.
                db_path = cli_dir / "conversation_summaries.db"
                conn = sqlite3.connect(db_path)
                try:
                    conn.execute(
                        "CREATE TABLE conversation_summaries ("
                        "conversation_id TEXT PRIMARY KEY, "
                        "title TEXT NOT NULL DEFAULT '', "
                        "preview TEXT NOT NULL DEFAULT '', "
                        "workspace_uris TEXT NOT NULL DEFAULT '', "
                        "parent_conversation_id TEXT NOT NULL DEFAULT '', "
                        "nesting_depth INTEGER NOT NULL DEFAULT 0)"
                    )
                    conn.execute(
                        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            "sub-worker-1",
                            "Worker Summary Title",
                            "",
                            '["file:///C:/repo/watched-kettle"]',
                            "coord-main",
                            1,
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()

                self.assertEqual(
                    summary_scope("sub-worker-1", config_dir=root),
                    ("coord-main", 1),
                )
                self.assertEqual(
                    summary_scope("sub-worker-1", transcript_path=transcript),
                    ("coord-main", 1),
                )

                with transcript.open("a", encoding="utf-8") as stream:
                    stream.write(
                        json.dumps(
                            {
                                "step_index": 0,
                                "type": "USER_INPUT",
                                "status": "DONE",
                                "content": "<USER_REQUEST>\nWorker prompt\n</USER_REQUEST>",
                            }
                        )
                        + "\n"
                    )
                    stream.write(
                        json.dumps(
                            {
                                "step_index": 1,
                                "type": "PLANNER_RESPONSE",
                                "status": "DONE",
                                "tool_calls": [{"id": "q1", "name": "ask_question"}],
                            }
                        )
                        + "\n"
                    )

                monitor.poll()
                self.assertEqual(titles, [])
                self.assertEqual(len(payloads), 1)
                self.assertEqual(payloads[0]["source"], "antigravity")
                self.assertEqual(payloads[0]["event"], "heartbeat")
                self.assertEqual(payloads[0]["session_id"], "sub-worker-1")
                self.assertEqual(payloads[0]["agent_scope"], "subagent")
                self.assertEqual(payloads[0]["parent_session_id"], "coord-main")

                # Subsequent polls emit neither duplicate heartbeat nor tool events.
                monitor.poll()
                self.assertEqual(len(payloads), 1)
                self.assertEqual(titles, [])

                # Incoming subagent payload drops any remaining watch.
                monitor.observe(
                    {
                        "source": "antigravity",
                        "event": "heartbeat",
                        "session_id": "sub-worker-1",
                        "agent_scope": "subagent",
                    }
                )
                self.assertEqual(monitor.watched_sessions, ())
            finally:
                monitor.close()

    def test_project_activity_isolates_antigravity_subagents_and_folds_delayed(
        self,
    ):
        clock = [100.0]
        service = ProjectActivityService(
            now=lambda: clock[0],
            wall_now=lambda: clock[0],
            duration=8.0,
        )
        service.set_antigravity_title("coord-main", "Coordinate refactor")
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "coord-main",
                    "invocationNum": 0,
                    "cwd": "C:/repo/watched-kettle",
                }
            )
        )
        self.assertEqual(len(service.bubble_cards), 1)
        self.assertEqual(len(service.bubble_cards[0].rows), 1)

        # 1. Immediate subagent workers never create rows or completion bubbles.
        for idx, worker_id in enumerate(("worker-1", "worker-2"), start=1):
            service.observe(
                normalize_antigravity_hook(
                    {
                        "hookEventName": "PreInvocation",
                        "conversationId": worker_id,
                        "parentConversationId": "coord-main",
                        "invocationNum": 0,
                        "cwd": "C:/repo/watched-kettle",
                    }
                )
            )
            service.observe(
                normalize_antigravity_hook(
                    {
                        "hookEventName": "PreToolUse",
                        "conversationId": worker_id,
                        "parentConversationId": "coord-main",
                        "toolCall": {"id": f"t-{idx}", "name": "read_file"},
                    }
                )
            )
            service.observe(
                normalize_antigravity_hook(
                    {
                        "hookEventName": "Stop",
                        "conversationId": worker_id,
                        "parentConversationId": "coord-main",
                        "terminationReason": "NO_TOOL_CALL",
                    }
                )
            )
        self.assertEqual(len(service.bubble_cards), 1)
        self.assertEqual(
            [row.thread_id for row in service.bubble_cards[0].rows],
            ["antigravity:coord-main"],
        )
        self.assertEqual(service.completions, ())
        self.assertEqual(service.pending_completions, {})

        # 2. Delayed reclassification via heartbeat folds into parent & sticks.
        clock[0] += 1.0
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "worker-late",
                    "invocationNum": 0,
                    "cwd": "C:/repo/watched-kettle",
                }
            )
        )
        self.assertEqual(len(service.bubble_cards[0].rows), 2)

        clock[0] += 1.0
        service.observe(
            {
                "source": "antigravity",
                "event": "heartbeat",
                "session_id": "worker-late",
                "agent_scope": "subagent",
                "parent_session_id": "coord-main",
                "collected_at": clock[0],
            }
        )
        self.assertEqual(
            service.effective_scope("antigravity:worker-late"),
            "subagent",
        )
        self.assertEqual(
            [row.thread_id for row in service.bubble_cards[0].rows],
            ["antigravity:coord-main"],
        )

        # Subsequent main hooks for worker-late stay subagent (sticky scope).
        clock[0] += 1.0
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "worker-late",
                    "invocationNum": 1,
                    "cwd": "C:/repo/watched-kettle",
                }
            )
        )
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "Stop",
                    "conversationId": "worker-late",
                    "terminationReason": "NO_TOOL_CALL",
                }
            )
        )
        self.assertEqual(
            service.effective_scope("antigravity:worker-late", incoming="main"),
            "subagent",
        )
        self.assertEqual(
            [row.thread_id for row in service.bubble_cards[0].rows],
            ["antigravity:coord-main"],
        )
        self.assertEqual(service.completions, ())

        # Coordinator completion produces the only completion notice.
        clock[0] += 1.0
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "Stop",
                    "conversationId": "coord-main",
                    "terminationReason": "NO_TOOL_CALL",
                    "fullyIdle": True,
                }
            )
        )
        self.assertEqual(len(service.completions), 1)
        self.assertEqual(service.completions[0].thread_id, "antigravity:coord-main")

        # A subagent failing after coordinator completion must not turn the
        # parent card into "failed".
        clock[0] += 1.0
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "worker-err",
                    "parentConversationId": "coord-main",
                    "cwd": "C:/repo/watched-kettle",
                }
            )
        )
        clock[0] += 1.0
        service.observe(
            normalize_antigravity_hook(
                {
                    "hookEventName": "Stop",
                    "conversationId": "worker-err",
                    "parentConversationId": "coord-main",
                    "terminationReason": "ERROR",
                }
            )
        )
        self.assertEqual(len(service.cards), 1)
        self.assertEqual(service.cards[0].rows[0].state, "done")


class AntigravityUsageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_usage_service_uses_real_status_line_quota_not_transcript_estimates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = DatabaseManager(root / "state.sqlite3")
            self.assertTrue(db.start().available)
            try:
                repo = AntigravityRepository(db)
                log_dir = (
                    root
                    / "gemini"
                    / "antigravity-cli"
                    / "brain"
                    / "conv-99"
                    / ".system_generated"
                    / "logs"
                )
                log_dir.mkdir(parents=True)
                now = datetime.now(timezone.utc)
                iso = now.isoformat().replace("+00:00", "Z")
                entries = [
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "status": "DONE",
                        "created_at": iso,
                        "content": "<user_information>\nCommand Working Directory: C:\\repo\\kettle\n</user_information>\n<USER_REQUEST>\nCheck usage\n</USER_REQUEST>",
                    },
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "created_at": iso,
                        "model": "gemini-2.5-pro",
                        "input_tokens": 15000,
                        "cache_read_tokens": 50000000,
                        "output_tokens": 5000,
                    },
                ]
                (log_dir / "transcript.jsonl").write_text(
                    "".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8"
                )
                service = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                )
                service.start()
                notices = []
                service.notice_requested.connect(notices.append)
                try:
                    for _ in range(20):
                        service.tick()
                        if service.snapshot.availability.state == "ready":
                            break
                    snap = service.snapshot
                    self.assertEqual(snap.availability.state, "ready")
                    self.assertEqual(len(snap.projects), 1)
                    self.assertEqual(snap.projects[0].name, "kettle")
                    self.assertEqual(len(snap.conversations), 1)
                    self.assertEqual(snap.conversations[0].title, "Check usage")
                    self.assertEqual(snap.conversations[0].total_tokens, 50020000)
                    # Transcript totals never produce synthetic remaining quota.
                    self.assertEqual(snap.buckets, ())

                    future_5h = int((now + timedelta(hours=3)).timestamp())
                    future_7d = (
                        (now + timedelta(days=5))
                        .replace(microsecond=0)
                        .isoformat()
                        .replace("+00:00", "Z")
                    )
                    live = normalize_antigravity_status_line(
                        {
                            "conversation_id": "conv-99",
                            "model": {"id": "gemini-4-hydrogen-high"},
                            "quota": {
                                "gemini-5h": {
                                    "remaining_fraction": 0.50,
                                    "reset_time": future_5h,
                                },
                                "gemini-weekly": {
                                    "remaining_fraction": 0.9378,
                                    "reset_time": future_7d,
                                    "reset_in_seconds": 432000,
                                },
                                "gemini-4-argon-weekly": {
                                    "remaining_fraction": 0.2757,
                                    "reset_time": future_7d,
                                    "reset_in_seconds": 550000,
                                },
                                "claude-gpt-weekly": {
                                    "remaining_fraction": 0.80,
                                    "reset_time": future_7d,
                                    "reset_in_seconds": 550000,
                                },
                            },
                        },
                        collected_at=now.timestamp(),
                    )
                    service.observe_agent_payload(live)
                    snap = service.snapshot
                    self.assertEqual(
                        [b.limit_id for b in snap.buckets],
                        [
                            "antigravity:gemini",
                            "antigravity:argon",
                            "antigravity:claude_gpt",
                        ],
                    )
                    self.assertEqual(snap.buckets[0].primary.remaining_percent, 50.0)
                    self.assertEqual(snap.buckets[0].secondary.remaining_percent, 93.78)
                    self.assertAlmostEqual(
                        snap.buckets[1].secondary.remaining_percent, 27.57, places=2
                    )
                    self.assertEqual(snap.buckets[2].secondary.remaining_percent, 80.0)
                    self.assertIsNotNone(snap.limits_observed_at)
                    self.assertEqual(notices, [])

                    groups = usage_limit_groups(
                        usage_limit_options(snap.buckets),
                        codex_enabled=False,
                        claude_code_enabled=False,
                        antigravity_enabled=True,
                    )
                    self.assertEqual(len(groups), 1)
                    self.assertEqual(groups[0]["key"], "antigravity")
                    self.assertEqual(
                        [item.limit_id for item in groups[0]["limits"]],
                        [
                            "antigravity:gemini",
                            "antigravity:gemini",
                            "antigravity:argon",
                            "antigravity:claude_gpt",
                        ],
                    )

                    # Crossing 70% used emits an Antigravity limit notice.
                    service.observe_agent_payload(
                        normalize_antigravity_status_line(
                            {
                                "conversation_id": "conv-99",
                                "quota": {
                                    "gemini-5h": {
                                        "remaining_fraction": 0.25,
                                        "reset_time": future_5h,
                                    },
                                },
                            },
                            collected_at=(now + timedelta(seconds=10)).timestamp(),
                        )
                    )
                    self.assertEqual(len(notices), 1)
                    self.assertIn("25%", notices[0].message)

                    w_state = widget_state(
                        UsageSnapshot(buckets=service.snapshot.buckets),
                        antigravity_observed_at=service.snapshot.limits_observed_at,
                        today=True,
                        antigravity_hourly=service.snapshot.today_hourly_tokens,
                    )
                    providers = [p["key"] for p in w_state["providers"]]
                    self.assertIn("antigravity", providers)
                finally:
                    service.close()

                # Persisted real samples survive restart without transcript estimates.
                restarted = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                )
                try:
                    restarted.start()
                    self.assertEqual(
                        restarted.snapshot.buckets[0].primary.remaining_percent, 25.0
                    )
                finally:
                    restarted.close()
            finally:
                db.close()

    def test_startup_loads_only_active_buckets_within_30_minutes_while_preserving_history(
        self,
    ):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = DatabaseManager(root / "state.sqlite3")
            self.assertTrue(db.start().available)
            try:
                repo = AntigravityRepository(db)
                now = datetime.now(timezone.utc)
                reset = now + timedelta(days=3)
                repo.append_quota_samples(
                    LOCAL_ACCOUNT,
                    [
                        QuotaSample(
                            "argon|seven_day",
                            now - timedelta(days=2),
                            72.0,
                            reset,
                        ),
                        QuotaSample(
                            "claude_gpt|seven_day",
                            now - timedelta(minutes=15),
                            20.0,
                            reset,
                        ),
                        QuotaSample(
                            "gemini|five_hour",
                            now - timedelta(minutes=10),
                            10.0,
                            reset,
                        ),
                    ],
                )
                service = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                )
                try:
                    service.start()
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        ["antigravity:gemini", "antigravity:claude_gpt"],
                    )
                    self.assertEqual(
                        {s.window for s in service._history},
                        {
                            "argon|seven_day",
                            "claude_gpt|seven_day",
                            "gemini|five_hour",
                        },
                    )
                finally:
                    service.close()
            finally:
                db.close()

    def test_live_observation_prunes_stale_group_after_3_misses_and_5_minutes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = DatabaseManager(root / "state.sqlite3")
            self.assertTrue(db.start().available)
            try:
                repo = AntigravityRepository(db)
                service = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                )
                service.start()
                try:
                    t0 = datetime.now(timezone.utc)
                    reset = int((t0 + timedelta(hours=4)).timestamp())

                    def emit(at_time, *groups):
                        service.observe_agent_payload(
                            {
                                "source": "antigravity",
                                "event": "rate_limits",
                                "collected_at": at_time.timestamp(),
                                "buckets": {
                                    group: {
                                        "five_hour_percent": 20.0,
                                        "five_hour_resets_at": reset,
                                    }
                                    for group in groups
                                },
                            }
                        )

                    emit(t0, "gemini", "argon", "neon")
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        [
                            "antigravity:gemini",
                            "antigravity:argon",
                            "antigravity:neon",
                        ],
                    )

                    # 3 consecutive misses under 5 minutes keep argon and neon alive.
                    emit(t0 + timedelta(minutes=1), "gemini")
                    emit(t0 + timedelta(minutes=2), "gemini")
                    emit(t0 + timedelta(minutes=3), "gemini")
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        [
                            "antigravity:gemini",
                            "antigravity:argon",
                            "antigravity:neon",
                        ],
                    )

                    # Once >= 5 minutes have elapsed with >= 3 misses, stale groups prune.
                    emit(t0 + timedelta(minutes=5), "gemini")
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        ["antigravity:gemini"],
                    )

                    # A single partial payload after >= 5 minutes must not prune, and
                    # re-observing the group resets its miss counter.
                    emit(t0 + timedelta(minutes=6), "gemini", "hydrogen")
                    emit(t0 + timedelta(minutes=12), "gemini")
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        ["antigravity:gemini", "antigravity:hydrogen"],
                    )
                    emit(t0 + timedelta(minutes=13), "gemini", "hydrogen")
                    emit(t0 + timedelta(minutes=19), "gemini")
                    emit(t0 + timedelta(minutes=20), "gemini")
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        ["antigravity:gemini", "antigravity:hydrogen"],
                    )
                    emit(t0 + timedelta(minutes=21), "gemini")
                    self.assertEqual(
                        [b.limit_id for b in service.snapshot.buckets],
                        ["antigravity:gemini"],
                    )
                finally:
                    service.close()
            finally:
                db.close()

    def test_usage_service_groups_by_summary_db_workspace_and_backfills(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = DatabaseManager(root / "state.sqlite3")
            self.assertTrue(db.start().available)
            try:
                repo = AntigravityRepository(db)
                cli_dir = root / "gemini" / "antigravity-cli"
                log_dir = cli_dir / "brain" / "conv-ws" / ".system_generated" / "logs"
                log_dir.mkdir(parents=True)
                now = datetime.now(timezone.utc)
                iso = now.isoformat().replace("+00:00", "Z")
                entries = [
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "status": "DONE",
                        "created_at": iso,
                        "content": "<USER_REQUEST>\nGroup me by project\n</USER_REQUEST>",
                    },
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "created_at": iso,
                        "model": "gemini-2.5-pro",
                        "input_tokens": 100,
                        "cache_read_tokens": 0,
                        "output_tokens": 50,
                    },
                ]
                (log_dir / "transcript.jsonl").write_text(
                    "".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8"
                )

                # First import without summary DB produces empty project_hash.
                first = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                )
                first.start()
                try:
                    for _ in range(10):
                        first.tick()
                        if first.snapshot.availability.state == "ready":
                            break
                    self.assertEqual(len(first.snapshot.projects), 1)
                    self.assertEqual(first.snapshot.projects[0].project_key, "none")
                finally:
                    first.close()

                # Once conversation_summaries.db provides workspace_uris, existing
                # turns are backfilled even when transcript.jsonl did not change.
                summary_db = cli_dir / "conversation_summaries.db"
                conn = sqlite3.connect(summary_db)
                try:
                    conn.execute(
                        "CREATE TABLE conversation_summaries ("
                        "conversation_id TEXT PRIMARY KEY, "
                        "title TEXT NOT NULL DEFAULT '', "
                        "preview TEXT NOT NULL DEFAULT '', "
                        "workspace_uris TEXT NOT NULL DEFAULT '')"
                    )
                    conn.execute(
                        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)",
                        (
                            "conv-ws",
                            "Summary Workspace Title",
                            "",
                            '["file:///C:/repo/alpha-project"]',
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()

                second = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                )
                second.start()
                try:
                    for _ in range(10):
                        second.tick()
                        if second.snapshot.availability.state == "ready":
                            break
                    snap = second.snapshot
                    self.assertEqual(len(snap.projects), 1)
                    self.assertNotEqual(snap.projects[0].project_key, "none")
                    self.assertEqual(snap.projects[0].name, "alpha-project")
                    self.assertEqual(
                        snap.conversations[0].title, "Summary Workspace Title"
                    )
                    self.assertEqual(
                        snap.conversations[0].project_name, "alpha-project"
                    )
                finally:
                    second.close()
            finally:
                db.close()


class AntigravityStatusLineTests(unittest.TestCase):
    def test_quota_normalization_keeps_all_model_groups_in_order_and_ignores_disabled(
        self,
    ):
        now = 1_800_000_000
        payload = {
            "session_id": "secret session",
            "model": {"id": "gemini-3-flash"},
            "quota": {
                "gpt-weekly": {
                    "remaining_fraction": 0.65,
                    "reset_in_seconds": 300000,
                },
                "claude-weekly": {
                    "remaining_fraction": 0.1,
                    "reset_in_seconds": 300000,
                },
                "gemini-4-argon-weekly": {
                    "remaining_fraction": 0.28,
                    "reset_in_seconds": 300000,
                },
                "gemini-weekly": {
                    "remaining_fraction": 0.85,
                    "reset_time": "2027-01-25T10:00:00Z",
                },
                "gemini-5h": {
                    "remaining_fraction": 0.72,
                    "reset_in_seconds": 3600,
                },
                "gemini-disabled": {
                    "remaining_fraction": 0.0,
                    "reset_in_seconds": 3600,
                    "disabled": True,
                },
            },
        }
        event = normalize_antigravity_status_line(payload, collected_at=now)
        self.assertIsNotNone(event)
        self.assertEqual(event["source"], "antigravity")
        self.assertEqual(event["event"], "rate_limits")
        self.assertEqual(
            list(event["buckets"].keys()),
            ["gemini", "argon", "claude", "gpt"],
        )
        self.assertEqual(event["buckets"]["gemini"]["five_hour_percent"], 28.0)
        self.assertEqual(event["buckets"]["gemini"]["seven_day_percent"], 15.0)
        self.assertEqual(event["buckets"]["argon"]["seven_day_percent"], 72.0)
        self.assertEqual(event["buckets"]["claude"]["seven_day_percent"], 90.0)
        self.assertEqual(event["buckets"]["gpt"]["seven_day_percent"], 35.0)
        self.assertEqual(sanitize_pet_event(event), event)
        samples = samples_from_payload(event)
        self.assertEqual(
            [s.window for s in samples],
            [
                "gemini|five_hour",
                "gemini|seven_day",
                "argon|seven_day",
                "claude|seven_day",
                "gpt|seven_day",
            ],
        )

    def test_status_line_installer_lifecycle_and_sidecar_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = root / "antigravity-cli" / "settings.json"
            sidecar = root / "runtime" / "antigravity-status-line.json"
            command = build_antigravity_status_line_command(
                executable=Path("C:/App/WatchedKettleHookBridge.exe")
            )
            installer = AntigravityStatusLineInstaller(
                settings_path=settings,
                sidecar_path=sidecar,
                command=command,
            )
            self.assertEqual(installer.inspect().state, "not_installed")

            plan = installer.preview_install()
            self.assertTrue(plan.can_apply)
            installer.apply(plan)
            saved = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(saved["statusLine"]["command"], command)
            self.assertTrue(saved["statusLine"]["stack_with_default"])
            self.assertTrue(is_managed_antigravity_status_line(saved["statusLine"]))
            self.assertEqual(installer.inspect().state, "installed")
            installer.apply(installer.preview_remove())
            self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), {})

            # Existing user statusLine is preserved and restored.
            original = {"type": "command", "command": "echo mine", "padding": 1}
            settings.write_text(json.dumps({"statusLine": original}), encoding="utf-8")
            installer.apply(installer.preview_install())
            wrapped = json.loads(settings.read_text(encoding="utf-8"))["statusLine"]
            self.assertEqual(wrapped["padding"], 1)
            self.assertNotIn("stack_with_default", wrapped)
            self.assertTrue(installer.inspect().has_original)

            # Repair updates command without losing sidecar.
            drifted_settings = json.loads(settings.read_text(encoding="utf-8"))
            drifted_settings["statusLine"]["command"] = (
                '"old.exe" --antigravity-status-line'
            )
            settings.write_text(json.dumps(drifted_settings), encoding="utf-8")
            self.assertEqual(installer.inspect().state, "drifted")
            installer.apply(installer.preview_repair())
            self.assertEqual(installer.inspect().state, "installed")

            installer.apply(installer.preview_remove())
            self.assertEqual(
                json.loads(settings.read_text(encoding="utf-8")),
                {"statusLine": original},
            )
            self.assertFalse(sidecar.exists())

    def test_hook_bridge_entrypoint_antigravity_status_line_exits_zero(self):
        stdout = io.BytesIO()
        sent = []
        payload = {
            "session_id": "s1",
            "quota": {
                "gemini-weekly": {
                    "remaining_fraction": 0.9378,
                    "reset_in_seconds": 560580,
                }
            },
        }
        with (
            patch.dict(
                os.environ,
                {"WATCHED_KETTLE_ANTIGRAVITY_STATUS_LINE_CONFIG": "missing.json"},
            ),
            patch(
                "watched_kettle.integrations.codex_client.send_pet_event",
                side_effect=lambda event, *args: sent.append(event) or True,
            ),
        ):
            code = hook_bridge_entrypoint.run_antigravity_status_line(
                io.BytesIO(json.dumps(payload).encode("utf-8")),
                stdout,
            )
        self.assertEqual((code, stdout.getvalue()), (0, b""))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["source"], "antigravity")
        self.assertAlmostEqual(
            sent[0]["buckets"]["gemini"]["seven_day_percent"], 6.22, places=2
        )

    def test_tool_providers_and_threshold_notices(self):
        self.assertEqual(
            tool_providers("antigravity", True),
            ("antigravity", "antigravity_status_line"),
        )
        now = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
        reset = now + timedelta(hours=3)
        prev = QuotaSample("gemini|five_hour", now, 65.0, reset)
        curr = QuotaSample("gemini|five_hour", now, 75.0, reset)
        notices = threshold_notices(prev, curr, now=now)
        self.assertEqual(len(notices), 1)
        self.assertEqual(
            notices[0].message,
            "Antigravity Gemini Model 5시간 잔여 25% · 3시간 0분 후 초기화",
        )
        self.assertEqual(notices[0].urgency, "normal")

        long_reset = now + timedelta(days=2, hours=3)
        seven_day_prev = QuotaSample("claude_gpt|seven_day", now, 60.0, long_reset)
        seven_day_curr = QuotaSample("claude_gpt|seven_day", now, 92.0, long_reset)
        seven_day_notices = threshold_notices(seven_day_prev, seven_day_curr, now=now)
        self.assertEqual(len(seven_day_notices), 1)
        self.assertEqual(
            seven_day_notices[0].message,
            "Antigravity Claude · GPT 주간 잔여 8% · 2일 3시간 후 초기화",
        )
        self.assertEqual(seven_day_notices[0].urgency, "high")

        clock_notices = threshold_notices(prev, curr, now=now, reset_display="clock")
        self.assertEqual(len(clock_notices), 1)
        self.assertNotIn("후 초기화", clock_notices[0].message)
        self.assertTrue(clock_notices[0].message.endswith(" 초기화"))

        reached = QuotaSample("gemini|five_hour", now, 100.0, reset)
        reached_notices = threshold_notices(curr, reached, now=now)
        self.assertEqual(len(reached_notices), 1)
        self.assertEqual(
            reached_notices[0].message,
            "Antigravity Gemini Model 5시간 사용량 한도 도달 · 3시간 0분 후 초기화",
        )
        self.assertEqual(reached_notices[0].urgency, "high")

        self.assertEqual(
            bucket({"five_hour": QuotaSample("five_hour", now, 75.0, reset)}, now=now)[
                0
            ].primary.remaining_percent,
            25.0,
        )

    def test_dynamic_groups_in_samples_bucket_and_group_label(self):
        now = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)
        reset_epoch = int((now + timedelta(hours=2)).timestamp())
        payload = {
            "source": "antigravity",
            "event": "rate_limits",
            "collected_at": now.timestamp(),
            "buckets": {
                "neon": {"five_hour_percent": 12.0, "five_hour_resets_at": reset_epoch},
                "gemini": {
                    "five_hour_percent": 30.0,
                    "five_hour_resets_at": reset_epoch,
                },
                "hydrogen": {
                    "seven_day_percent": 40.0,
                    "seven_day_resets_at": reset_epoch,
                },
                "claude_gpt": {
                    "seven_day_percent": 50.0,
                    "seven_day_resets_at": reset_epoch,
                },
                "gemini_pro": {
                    "five_hour_percent": 20.0,
                    "five_hour_resets_at": reset_epoch,
                },
            },
        }
        samples = samples_from_payload(payload)
        self.assertEqual(
            [s.window for s in samples],
            [
                "gemini|five_hour",
                "claude_gpt|seven_day",
                "gemini_pro|five_hour",
                "hydrogen|seven_day",
                "neon|five_hour",
            ],
        )
        latest = {s.window: s for s in samples}
        buckets = bucket(latest, now=now)
        self.assertEqual(
            [b.limit_id for b in buckets],
            [
                "antigravity:gemini",
                "antigravity:claude_gpt",
                "antigravity:gemini_pro",
                "antigravity:hydrogen",
                "antigravity:neon",
            ],
        )
        self.assertEqual(
            [b.limit_name for b in buckets],
            ["Gemini Model", "Claude · GPT", "Gemini Pro", "Hydrogen", "Neon"],
        )
        self.assertEqual(group_label("gpt_oss"), "GPT OSS")

        with tempfile.TemporaryDirectory() as folder:
            rules_path = Path(folder) / "agent-quota-rules.json"
            raw_rules = json.dumps(
                {
                    "schemaVersion": 1,
                    "revision": 2,
                    "antigravity": {
                        "groupOrder": ["neon", "gemini", "claude_gpt"],
                        "groupLabels": {"neon": "Gemini 4 Neon"},
                    },
                }
            ).encode("utf-8")
            self.assertTrue(save_cached_rules(raw_rules, rules_path))
            with patch.dict(
                os.environ, {"WATCHED_KETTLE_QUOTA_RULES_PATH": str(rules_path)}
            ):
                custom_buckets = bucket(latest, now=now)
                self.assertEqual(
                    [b.limit_id for b in custom_buckets],
                    [
                        "antigravity:neon",
                        "antigravity:gemini",
                        "antigravity:claude_gpt",
                        "antigravity:gemini_pro",
                        "antigravity:hydrogen",
                    ],
                )
                self.assertEqual(custom_buckets[0].limit_name, "Gemini 4 Neon")

    def test_end_to_end_dynamic_pipeline_3p_quotas_caps_and_custom_rules(self):
        now = datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc)
        now_epoch = now.timestamp()
        reset_5h = int((now + timedelta(hours=4)).timestamp())
        reset_7d = int((now + timedelta(days=6)).timestamp())

        # 1. End-to-end: quotas container, remaining_amount / remaining_percent,
        # 3p -> claude_gpt, and new dynamic models (neon, gemini_pro).
        payload = {
            "session_id": "conv-e2e",
            "quotas": {
                "3p-5h": {
                    "remaining_amount": 0.75,
                    "reset_time": reset_5h,
                },
                "3p-weekly": {
                    "remaining_percent": 40.0,
                    "reset_time": reset_7d,
                },
                "gemini-4-neon-5h": {
                    "remaining_amount": 500,
                    "remaining_percent": 65.0,
                    "reset_time": reset_5h,
                },
                "gemini-pro-weekly": {
                    "used_percent": 22.5,
                    "reset_time": reset_7d,
                },
            },
        }
        event = normalize_antigravity_status_line(payload, collected_at=now_epoch)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(sanitize_pet_event(event), event)
        self.assertEqual(
            list(event["buckets"].keys()),
            ["claude_gpt", "gemini_pro", "neon"],
        )
        self.assertEqual(event["buckets"]["claude_gpt"]["five_hour_percent"], 25.0)
        self.assertEqual(event["buckets"]["claude_gpt"]["seven_day_percent"], 60.0)
        self.assertEqual(event["buckets"]["neon"]["five_hour_percent"], 35.0)
        self.assertEqual(event["buckets"]["gemini_pro"]["seven_day_percent"], 22.5)

        samples = samples_from_payload(event)
        buckets = bucket({s.window: s for s in samples}, now=now)
        self.assertEqual(
            [b.limit_id for b in buckets],
            [
                "antigravity:claude_gpt",
                "antigravity:gemini_pro",
                "antigravity:neon",
            ],
        )
        self.assertEqual(
            [b.limit_name for b in buckets],
            ["Claude · GPT", "Gemini Pro", "Neon"],
        )
        self.assertEqual(buckets[0].primary.remaining_percent, 75.0)
        self.assertEqual(buckets[0].secondary.remaining_percent, 40.0)
        self.assertEqual(buckets[1].secondary.remaining_percent, 77.5)
        self.assertEqual(buckets[2].primary.remaining_percent, 65.0)

        # 2. 12-bucket cap and 2KB IPC bounding.
        many_payload = {
            "session_id": "conv-cap",
            "quota": {
                f"gemini-4-model_{i:02d}_extra_long_pool-5h": {
                    "remaining_fraction": 0.5,
                    "reset_time": reset_5h,
                }
                for i in range(15)
            },
        }
        for i in range(15):
            key = f"gemini-4-model_{i:02d}_extra_long_pool-weekly"
            many_payload["quota"][key] = {
                "remaining_fraction": 0.8,
                "reset_time": reset_7d,
            }
        bounded = normalize_antigravity_status_line(
            many_payload, collected_at=now_epoch
        )
        self.assertIsNotNone(bounded)
        assert bounded is not None
        self.assertLessEqual(len(bounded["buckets"]), 12)
        raw_json = json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))
        encoded = raw_json.encode("utf-8")
        self.assertLessEqual(len(encoded), MAX_IPC_EVENT_BYTES)
        self.assertEqual(sanitize_pet_event(bounded), bounded)
        bounded_samples = samples_from_payload(bounded)
        bounded_buckets = bucket({s.window: s for s in bounded_samples}, now=now)
        self.assertEqual(len(bounded_buckets), len(bounded["buckets"]))

        # 3. Custom cached rules overlay via WATCHED_KETTLE_QUOTA_RULES_PATH.
        with tempfile.TemporaryDirectory() as folder:
            rules_path = Path(folder) / "agent-quota-rules.json"
            raw_rules = json.dumps(
                {
                    "schemaVersion": 1,
                    "revision": 4,
                    "antigravity": {
                        "quotaContainerKeys": ["custom_quotas"],
                        "groupOrder": ["krypton", "gemini"],
                        "groupAliases": {"xenon": "krypton"},
                        "groupLabels": {"krypton": "Gemini 4 Krypton"},
                    },
                }
            ).encode("utf-8")
            self.assertTrue(save_cached_rules(raw_rules, rules_path))
            custom_payload = {
                "session_id": "conv-overlay",
                "custom_quotas": {
                    "gemini-5h": {"remaining_fraction": 0.9, "reset_time": reset_5h},
                    "gemini-4-xenon-weekly": {
                        "remaining_fraction": 0.4,
                        "reset_time": reset_7d,
                    },
                },
            }
            with patch.dict(
                os.environ, {"WATCHED_KETTLE_QUOTA_RULES_PATH": str(rules_path)}
            ):
                overlay_event = normalize_antigravity_status_line(
                    custom_payload, collected_at=now_epoch
                )
                self.assertIsNotNone(overlay_event)
                assert overlay_event is not None
                self.assertEqual(
                    list(overlay_event["buckets"].keys()), ["krypton", "gemini"]
                )
                overlay_samples = samples_from_payload(overlay_event)
                overlay_buckets = bucket(
                    {s.window: s for s in overlay_samples}, now=now
                )
                self.assertEqual(
                    [b.limit_id for b in overlay_buckets],
                    ["antigravity:krypton", "antigravity:gemini"],
                )
                self.assertEqual(overlay_buckets[0].limit_name, "Gemini 4 Krypton")
                self.assertEqual(overlay_buckets[0].secondary.remaining_percent, 40.0)
                self.assertEqual(overlay_buckets[1].primary.remaining_percent, 90.0)


class AntigravityCliUsageTests(unittest.TestCase):
    def test_fetch_disables_auto_update_only_in_the_usage_process(self):
        from PySide6.QtCore import QProcess

        from watched_kettle.integrations.antigravity_cli_usage import (
            AntigravityCliUsageClient,
        )

        QApplication.instance() or QApplication([])
        key = "AGY_CLI_DISABLE_AUTO_UPDATE"
        process = Mock()
        process.state.return_value = QProcess.ProcessState.NotRunning

        def check_environment():
            process.setArguments.assert_called_once_with(["usage", "--json"])
            env = process.setProcessEnvironment.call_args.args[0]
            self.assertEqual(env.value(key), "true")
            self.assertEqual(env.value("WK_TEST_INHERITED"), "kept")
            self.assertEqual(os.environ[key], "false")

        process.start.side_effect = check_environment

        with patch.dict(os.environ, {key: "false", "WK_TEST_INHERITED": "kept"}):
            client = AntigravityCliUsageClient(
                program="agy.exe", process_factory=lambda parent: process
            )
            try:
                self.assertTrue(client.fetch())
                process.start.assert_called_once_with()
                self.assertEqual(os.environ[key], "false")
            finally:
                client.close()

    def test_parse_antigravity_usage_json_converts_real_cli_payload(self):
        from watched_kettle.integrations.antigravity_cli_usage import (
            parse_antigravity_usage_json,
        )

        now = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
        raw = json.dumps(
            {
                "conversation_id": "",
                "status": "SUCCESS",
                "duration_seconds": 0,
                "num_turns": 0,
                "command": {
                    "name": "usage",
                    "data": {
                        "groups": [
                            {
                                "name": "Gemini Models",
                                "buckets": [
                                    {
                                        "id": "gemini-weekly",
                                        "window": "weekly",
                                        "remaining_fraction": 0.89,
                                        "reset_time": "2026-12-15T03:00:00Z",
                                    },
                                    {
                                        "id": "gemini-5h",
                                        "window": "5h",
                                        "remaining_fraction": 0.88,
                                        "reset_time": "2026-12-11T17:00:00Z",
                                    },
                                ],
                            },
                            {
                                "name": "Claude and GPT models",
                                "buckets": [
                                    {
                                        "id": "3p-weekly",
                                        "window": "weekly",
                                        "remaining_fraction": 1.0,
                                    },
                                    {
                                        "id": "3p-5h",
                                        "window": "5h",
                                        "remaining_fraction": 1.0,
                                    },
                                ],
                            },
                        ]
                    },
                },
            }
        ).encode("utf-8")

        event, error = parse_antigravity_usage_json(raw, collected_at=now.timestamp())
        self.assertEqual(error, "")
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event["source"], "antigravity")
        self.assertEqual(event["event"], "rate_limits")
        self.assertIn("gemini", event["buckets"])
        self.assertIn("claude_gpt", event["buckets"])
        self.assertEqual(event["buckets"]["gemini"]["five_hour_percent"], 12.0)
        self.assertEqual(event["buckets"]["gemini"]["seven_day_percent"], 11.0)
        self.assertEqual(event["buckets"]["claude_gpt"]["five_hour_percent"], 0.0)
        self.assertEqual(event["buckets"]["claude_gpt"]["seven_day_percent"], 0.0)

        bad_event, bad_err = parse_antigravity_usage_json(
            b'{"status": "ERROR"}', collected_at=now.timestamp()
        )
        self.assertIsNone(bad_event)
        self.assertEqual(bad_err, "cli_status_error")

        empty_event, empty_err = parse_antigravity_usage_json(b"")
        self.assertIsNone(empty_event)
        self.assertEqual(empty_err, "empty_output")

        invalid_event, invalid_err = parse_antigravity_usage_json(b"{not-json")
        self.assertIsNone(invalid_event)
        self.assertEqual(invalid_err, "invalid_json")

    def test_find_antigravity_cli_program_honors_explicit_env(self):
        from watched_kettle.integrations.antigravity_cli_usage import (
            find_antigravity_cli_program,
        )

        with tempfile.TemporaryDirectory() as folder:
            fake_cli = Path(folder) / "agy.exe"
            fake_cli.write_bytes(b"")
            self.assertEqual(
                find_antigravity_cli_program(
                    {"ANTIGRAVITY_CLI_EXECUTABLE": str(fake_cli)}
                ),
                str(fake_cli),
            )
            self.assertEqual(
                find_antigravity_cli_program({"ANTIGRAVITY_CLI_EXECUTABLE": ""}),
                "",
            )

    def test_find_antigravity_cli_program_falls_back_to_installer_folder(self):
        from watched_kettle.integrations.antigravity_cli_usage import (
            find_antigravity_cli_program,
        )

        # The official installer puts agy in %LOCALAPPDATA%\agy\bin; an app
        # started before PATH picked it up must still find it there.
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "agy" / "bin" / "agy.exe"
            cli.parent.mkdir(parents=True)
            cli.write_bytes(b"")
            self.assertEqual(
                find_antigravity_cli_program({"LOCALAPPDATA": folder}), str(cli)
            )

    def test_find_antigravity_cli_program_skips_a_cmd_shim_on_path(self):
        from watched_kettle.integrations.antigravity_cli_usage import (
            find_antigravity_cli_program,
        )

        # QProcess cannot start a .cmd directly, so a shim on PATH must not
        # be reported as agy or hide the installer's agy.exe.
        with tempfile.TemporaryDirectory() as folder:
            shims = Path(folder) / "shims"
            shims.mkdir()
            (shims / "agy.cmd").write_text("@echo off", encoding="ascii")
            local = Path(folder) / "local"
            environment = {
                "PATH": str(shims),
                "PATHEXT": ".CMD;.EXE",
                "LOCALAPPDATA": str(local),
            }
            with (
                patch.dict(os.environ, environment),
                patch.object(Path, "home", return_value=Path(folder) / "home"),
            ):
                os.environ.pop("ANTIGRAVITY_CLI_EXECUTABLE", None)
                self.assertEqual(find_antigravity_cli_program(), "")
                cli = local / "agy" / "bin" / "agy.exe"
                cli.parent.mkdir(parents=True)
                cli.write_bytes(b"")
                self.assertEqual(find_antigravity_cli_program(), str(cli))

    def test_quota_failure_is_published_until_fresh_limits_arrive(self):
        QApplication.instance() or QApplication([])
        service = AntigravityUsageService(None)
        self.addCleanup(service.close)
        snapshots = []
        service.snapshot_changed.connect(snapshots.append)
        self.assertFalse(service.snapshot.quota_poll_failed)
        service.cli_client.fetch_failed.emit("cli_exit_error")
        service.cli_client.fetch_failed.emit("timeout")
        self.assertEqual(len(snapshots), 1)
        self.assertTrue(snapshots[-1].quota_poll_failed)
        self.assertFalse(snapshots[-1].buckets)

        payload = {
            "source": "antigravity",
            "event": "rate_limits",
            "collected_at": datetime.now(timezone.utc).timestamp(),
            "buckets": {"gemini": {"five_hour_percent": 15.0}},
        }
        service.cli_client.limits_fetched.emit(payload)
        self.assertFalse(snapshots[-1].quota_poll_failed)
        limits = snapshots[-1].buckets
        self.assertTrue(limits)
        service.cli_client.fetch_failed.emit("timeout")
        self.assertEqual(snapshots[-1].buckets, limits)
        self.assertTrue(snapshots[-1].quota_poll_failed)
        service.observe_agent_payload(payload)
        self.assertFalse(snapshots[-1].quota_poll_failed)

    def test_antigravity_service_polls_on_schedule_completion_and_backoff(self):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])

        class FakeCliClient(QObject):
            limits_fetched = Signal(dict)
            fetch_failed = Signal(str)

            def __init__(self):
                super().__init__()
                self.fetch_count = 0
                self.closed = False

            def fetch(self):
                self.fetch_count += 1
                return True

            def close(self):
                self.closed = True

        clock = [1000.0]

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = DatabaseManager(root / "state.sqlite3")
            self.assertTrue(db.start().available)
            try:
                repo = AntigravityRepository(db)
                cli = FakeCliClient()
                service = AntigravityUsageService(
                    repo,
                    config_dir=root / "gemini",
                    enabled=True,
                    quota_poll_minutes=5,
                    cli_client=cli,
                    now_monotonic=lambda: clock[0],
                )
                try:
                    service.start()
                    self.assertTrue(service.quota_poll_timer.isActive())
                    self.assertEqual(service.quota_poll_timer.interval(), 5 * 60_000)
                    # Startup triggers an initial poll when enabled and > 0.
                    self.assertEqual(cli.fetch_count, 1)

                    now = datetime.now(timezone.utc)
                    cli.limits_fetched.emit(
                        {
                            "source": "antigravity",
                            "event": "rate_limits",
                            "collected_at": now.timestamp(),
                            "buckets": {
                                "gemini": {
                                    "five_hour_percent": 15.0,
                                    "five_hour_resets_at": int(
                                        (now + timedelta(hours=4)).timestamp()
                                    ),
                                }
                            },
                        }
                    )
                    self.assertEqual(
                        service.snapshot.buckets[0].primary.remaining_percent, 85.0
                    )

                    # Within 30s of fresh limits, automatic poll is skipped.
                    clock[0] += 10.0
                    service._on_quota_poll_timer()
                    self.assertEqual(cli.fetch_count, 1)

                    # After 30s, completion hook schedules completion timer and polls.
                    clock[0] += 30.0
                    service.observe_agent_payload(
                        {"source": "antigravity", "event": "done", "session_id": "s1"}
                    )
                    self.assertTrue(service.completion_poll_timer.isActive())
                    service._on_completion_poll_timer()
                    self.assertEqual(cli.fetch_count, 2)

                    # Failure triggers backoff; automatic poll skips during backoff.
                    cli.fetch_failed.emit("executable_not_found")
                    clock[0] += 60.0
                    service._on_quota_poll_timer()
                    self.assertEqual(cli.fetch_count, 2)

                    # Manual refresh resets backoff and fetches immediately.
                    service.refresh_limits()
                    self.assertEqual(cli.fetch_count, 3)

                    # Setting poll minutes to 0 stops timers and skips completion poll.
                    service.set_quota_poll_minutes(0)
                    self.assertFalse(service.quota_poll_timer.isActive())
                    self.assertFalse(service.completion_poll_timer.isActive())
                    service.observe_agent_payload(
                        {"source": "antigravity", "event": "done", "session_id": "s2"}
                    )
                    self.assertFalse(service.completion_poll_timer.isActive())

                    # Re-enabling from 0 restarts timer and polls once (past 30s).
                    clock[0] += 60.0
                    service.set_quota_poll_minutes(10)
                    self.assertTrue(service.quota_poll_timer.isActive())
                    self.assertEqual(service.quota_poll_timer.interval(), 10 * 60_000)
                    self.assertEqual(cli.fetch_count, 4)
                finally:
                    service.close()
                self.assertTrue(cli.closed)
            finally:
                db.close()

    def test_preferences_store_and_clamp_antigravity_quota_poll_minutes(self):
        from PySide6.QtCore import QSettings

        from watched_kettle.app_preferences import ApplicationPreferences

        with tempfile.TemporaryDirectory() as folder:
            ini = Path(folder) / "prefs.ini"
            prefs = ApplicationPreferences(
                QSettings(str(ini), QSettings.Format.IniFormat)
            )
            self.assertEqual(prefs.load_antigravity_quota_poll_minutes(), 5)
            prefs.save_antigravity_quota_poll_minutes(15)
            self.assertEqual(prefs.load_antigravity_quota_poll_minutes(), 15)
            prefs.save_antigravity_quota_poll_minutes(0)
            self.assertEqual(prefs.load_antigravity_quota_poll_minutes(), 0)
            prefs.save_antigravity_quota_poll_minutes(999)
            self.assertEqual(prefs.load_antigravity_quota_poll_minutes(), 60)
            prefs.save_antigravity_quota_poll_minutes(-5)
            self.assertEqual(prefs.load_antigravity_quota_poll_minutes(), 0)


if __name__ == "__main__":
    unittest.main()
