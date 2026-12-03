"""Today's device activity per tool, and why local storage stays closed."""

import sqlite3
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from watched_kettle.application.settings_ui.assistant import device_activity
from watched_kettle.localization import t
from watched_kettle.storage.database import DatabaseManager, SCHEMA_VERSION
from watched_kettle.usage.models import (
    usage_duration_label,
    RateLimitBucket,
    UsageWindow,
    usage_limit_options,
)

LOCAL = timezone(timedelta(hours=9))
NOW = datetime(2026, 9, 4, 19, 0, tzinfo=LOCAL)
TODAY = date(2026, 9, 4)


def _codex(tokens=227_268, points=12.0, key="codex|primary", last=None):
    return SimpleNamespace(
        observed_today_tokens=tokens,
        observed_today_percent_points=points,
        selected_quota_key=key,
        last_sample_at=last,
    )


def _tool(tokens, spent=None, finished=()):
    return SimpleNamespace(
        daily_tokens=((TODAY, tokens), (TODAY - timedelta(days=1), 99)),
        trend_quota={"five_hour": {"spent": spent}, "seven_day": {"spent": 1.0}},
        latest_tasks=tuple(SimpleNamespace(completed_at=moment) for moment in finished),
    )


def _vm(codex=True, claude=True, antigravity=True, snapshot=None):
    return SimpleNamespace(
        enabled=codex,
        claude_code_enabled=claude,
        antigravity_enabled=antigravity,
        snapshot=snapshot or _codex(),
    )


LIMITS = usage_limit_options(
    (
        RateLimitBucket(
            "codex",
            primary=UsageWindow(used_percent=10, window_duration_mins=300),
            secondary=UsageWindow(used_percent=5, window_duration_mins=10080),
        ),
    )
)


class DeviceActivityTests(unittest.TestCase):
    def activity(self, vm, claude=None, antigravity=None):
        return device_activity(vm, LIMITS, claude, antigravity, now=NOW)

    def test_connected_tools_follow_a_total(self):
        result = self.activity(
            _vm(), _tool(70_132, spent=8.0), _tool(15_000, spent=3.0)
        )
        columns = result["columns"]
        self.assertEqual(
            [c["key"] for c in columns],
            ["total", "codex", "claude_code", "antigravity"],
        )
        self.assertEqual(columns[0]["tokens"], 312_400)
        self.assertIsNone(columns[0]["decrease"])
        self.assertEqual(columns[1]["window"], usage_duration_label(300))
        self.assertEqual(columns[2]["decrease"], 8.0)
        self.assertEqual(columns[3]["window"], usage_duration_label(300))

    def test_one_tool_has_no_total_and_off_tools_have_no_column(self):
        result = self.activity(
            _vm(codex=False, antigravity=False), _tool(500), _tool(9)
        )
        self.assertEqual([c["key"] for c in result["columns"]], ["claude_code"])
        self.assertEqual(result["columns"][0]["tokens"], 500)
        self.assertEqual(result["columns"][0]["window"], "")

    def test_codex_names_the_widget_limit(self):
        vm = _vm(
            claude=False, antigravity=False, snapshot=_codex(key="codex|secondary")
        )
        column = self.activity(vm)["columns"][0]
        self.assertEqual(column["window"], LIMITS[1].label.split(" · ")[-1])

    def test_yesterday_only_tool_shows_no_tokens_today(self):
        stale = SimpleNamespace(
            daily_tokens=((TODAY - timedelta(days=1), 40),),
            trend_quota=None,
            latest_tasks=(),
        )
        result = self.activity(_vm(codex=False, antigravity=False), stale)
        self.assertIsNone(result["columns"][0]["tokens"])
        self.assertIsNone(result["columns"][0]["decrease"])

    def test_last_time_is_the_latest_record_today(self):
        codex_last = datetime(2026, 9, 4, 8, 0, tzinfo=timezone.utc)  # 17:00 local
        claude_last = datetime(2026, 9, 4, 18, 30, tzinfo=LOCAL)
        yesterday = datetime(2026, 9, 3, 23, 0, tzinfo=LOCAL)
        result = self.activity(
            _vm(snapshot=_codex(last=codex_last)),
            _tool(1, finished=(claude_last, yesterday)),
            _tool(1, finished=(yesterday,)),
        )
        self.assertEqual(result["last_at"], claude_last)
        result = self.activity(
            _vm(claude=False, antigravity=False, snapshot=_codex(last=yesterday))
        )
        self.assertIsNone(result["last_at"])


class StorageOpenFailureTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "usage.db"

    def write_versions(self, *versions):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at_utc TEXT)"
            )
            connection.executemany(
                "INSERT INTO schema_migrations VALUES(?, 'x')",
                [(version,) for version in versions],
            )

    def test_newer_database_says_to_update_and_logs_versions(self):
        newer = SCHEMA_VERSION + 1
        self.write_versions(*range(1, newer + 1))
        with patch("watched_kettle.storage.database.log_event") as logged:
            status = DatabaseManager(self.path).start()
        self.assertFalse(status.available)
        self.assertEqual(status.code, "newer_schema")
        self.assertEqual(status.message, t("storage.newer_version"))
        _component, event, _level = logged.call_args.args
        fields = logged.call_args.kwargs
        self.assertEqual(event, "open_failed")
        self.assertEqual(fields["reason"], "newer_schema")
        self.assertEqual(fields["found_version"], newer)
        self.assertEqual(fields["supported_version"], SCHEMA_VERSION)
        self.assertEqual(fields["error_code"], "UnsupportedSchema")

    def test_gapped_history_keeps_the_preserved_message(self):
        self.write_versions(1, 3)
        with patch("watched_kettle.storage.database.log_event") as logged:
            status = DatabaseManager(self.path).start()
        self.assertEqual(status.code, "incomplete_schema_history")
        self.assertEqual(status.message, t("storage.open_preserved"))
        self.assertEqual(logged.call_args.kwargs["reason"], "incomplete_schema_history")


if __name__ == "__main__":
    unittest.main()
