"""Daily usage summary: per-tool switches, a shared hour, and this PC's totals."""

import sqlite3
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from watched_kettle.app_preferences import ApplicationPreferences
from watched_kettle.application.settings_ui.assistant import summary_controls
from watched_kettle.storage.usage_repository import VolatileUsageRepository
from watched_kettle.usage.notice_policy import UsageNoticePolicy
from watched_kettle.usage.service import CodexUsageService
from watched_kettle.usage.worker import UsageWorkerService
from tests.test_pet_preferences import FakeSettings

LOCAL = timezone(timedelta(hours=9))
TODAY = date(2026, 9, 4)


class DeviceDailySummaryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 9, 4, 10, 0, tzinfo=timezone.utc)  # 19:00 local
        self.codex_notices = []
        self.notices = []
        self.policy = UsageNoticePolicy(
            VolatileUsageRepository(now=lambda: self.now),
            lambda: self.now,
            LOCAL,
            lambda *args: self.codex_notices.append(args),
            lambda error: None,
        )

    def observe(self, today_tokens, ready=True, enabled=True, hour=18, previous=()):
        daily = [(TODAY, today_tokens)]
        daily += [
            (TODAY - timedelta(days=offset), value)
            for offset, value in enumerate(previous, start=1)
        ]
        self.policy.device_daily_summary(
            "device:claude_code",
            "Claude Code",
            tuple(daily),
            ready,
            enabled,
            hour,
            lambda *args: self.notices.append(args),
        )

    def test_first_ready_snapshot_only_sets_the_baseline(self):
        self.observe(500, ready=False)
        self.observe(800)
        self.assertEqual(self.notices, [])

    def test_a_finished_task_sends_one_summary_a_day(self):
        self.observe(800)
        self.observe(1500, previous=(1000, 1000))
        self.assertEqual(len(self.notices), 1)
        message, urgency, _key = self.notices[0]
        self.assertIn("Claude Code", message)
        self.assertIn("1,500", message)
        self.assertIn("50%", message)
        self.assertEqual(urgency, "low")
        self.observe(2000)
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.codex_notices, [])

    def test_hour_and_switch_hold_the_summary(self):
        self.observe(800)
        self.observe(900, hour=20)
        self.observe(1000, enabled=False)
        self.assertEqual(self.notices, [])
        self.observe(1100, hour=19)
        self.assertEqual(len(self.notices), 1)

    def test_reenabled_collection_does_not_count_missed_tasks_as_new(self):
        self.observe(800)
        service = SimpleNamespace(notice_policy=self.policy)
        disabled = SimpleNamespace(availability=SimpleNamespace(state="disabled"))
        CodexUsageService.observe_device_usage(service, "claude_code", disabled)
        # Back on: importing the missed tasks raises today's total at once.
        self.observe(5000)
        self.assertEqual(self.notices, [])
        self.observe(5200)
        self.assertEqual(len(self.notices), 1)

    def test_account_reset_keeps_a_sent_device_summary_without_storage(self):
        def broken(*_args):
            raise sqlite3.OperationalError("disk I/O error")

        self.policy.repository.was_daily_summary_sent = broken
        self.policy.repository.mark_daily_summary_sent = broken
        self.observe(800)
        self.observe(900)
        self.assertEqual(len(self.notices), 1)
        self.policy.reset()  # a Codex account switch
        self.observe(1000)
        self.assertEqual(len(self.notices), 1)

    def test_codex_summary_follows_the_chosen_hour(self):
        snapshot = SimpleNamespace(
            account_hash="",
            daily_buckets=[SimpleNamespace(start_date=TODAY, tokens=500)],
        )
        self.policy.daily_summary(snapshot, True, 20)
        self.assertEqual(self.codex_notices, [])
        self.policy.daily_summary(snapshot, True, 19)
        self.assertEqual(len(self.codex_notices), 1)
        self.assertIn("Codex", self.codex_notices[0][0])


class SummaryPreferenceTests(unittest.TestCase):
    def test_tool_switches_follow_codex_until_chosen(self):
        preferences = ApplicationPreferences(FakeSettings())
        preferences.save_usage_quiet_summary_enabled(False)
        self.assertFalse(preferences.load_usage_daily_summary_claude_code_enabled())
        preferences.save_usage_daily_summary_claude_code_enabled(True)
        self.assertTrue(preferences.load_usage_daily_summary_claude_code_enabled())
        self.assertFalse(preferences.load_usage_daily_summary_antigravity_enabled())

    def test_codex_switch_carries_tool_switches_never_chosen(self):
        preferences = ApplicationPreferences(FakeSettings())
        preferences.save_usage_daily_summary_antigravity_enabled(True)
        sent = []
        worker = SimpleNamespace(
            preferences=preferences,
            quiet_summary_enabled=True,
            claude_code_summary_enabled=True,
            antigravity_summary_enabled=True,
            _send=lambda *args: sent.append(args) or True,
        )
        self.assertTrue(UsageWorkerService.set_quiet_summary_enabled(worker, False))
        self.assertFalse(worker.claude_code_summary_enabled)
        self.assertTrue(worker.antigravity_summary_enabled)
        self.assertEqual(
            sent,
            [
                ("set_quiet_summary_enabled", False),
                ("set_device_summary_enabled", "claude_code", False),
            ],
        )

    def test_hour_defaults_to_evening_and_rejects_invalid_values(self):
        preferences = ApplicationPreferences(FakeSettings())
        self.assertEqual(preferences.load_usage_daily_summary_hour(), 18)
        preferences.save_usage_daily_summary_hour(7)
        self.assertEqual(preferences.load_usage_daily_summary_hour(), 7)
        preferences.settings.setValue("usage/dailySummaryHour", "25")
        self.assertEqual(preferences.load_usage_daily_summary_hour(), 18)


def _vm(**changes):
    values = dict(
        enabled=True,
        claude_code_enabled=True,
        antigravity_enabled=True,
        quiet_summary_enabled=True,
        claude_code_summary_enabled=False,
        antigravity_summary_enabled=False,
        summary_hour=18,
    )
    values.update(changes)
    return SimpleNamespace(**values)


class SummaryControlTests(unittest.TestCase):
    def keys(self, vm):
        return [item["key"] for item in summary_controls(vm)]

    def test_only_connected_tools_show_a_switch(self):
        self.assertEqual(
            self.keys(_vm()),
            [
                "quiet_summary",
                "daily_summary_claude_code",
                "daily_summary_antigravity",
                "daily_summary_hour",
            ],
        )
        self.assertEqual(
            self.keys(_vm(enabled=False, antigravity_enabled=False)),
            ["daily_summary_claude_code", "daily_summary_hour"],
        )
        self.assertEqual(
            self.keys(
                _vm(enabled=False, claude_code_enabled=False, antigravity_enabled=False)
            ),
            [],
        )

    def test_hour_is_disabled_while_every_switch_is_off(self):
        controls = summary_controls(_vm(quiet_summary_enabled=False))
        self.assertTrue(controls[-1]["disabled"])
        self.assertEqual(len(controls[-1]["options"]), 24)
        controls = summary_controls(_vm(claude_code_summary_enabled=True))
        self.assertFalse(controls[-1]["disabled"])


if __name__ == "__main__":
    unittest.main()
