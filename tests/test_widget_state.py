"""Which providers the usage widget shows and how each limit is described."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from watched_kettle.usage.claude_code_limits import LIMIT_ID, LIMIT_NAME
from watched_kettle.usage.models import (
    HourlyActivityBucket,
    RateLimitBucket,
    UsageAvailability,
    UsageSnapshot,
    UsageWindow,
)
from watched_kettle.usage.reset_time import clock_text
from watched_kettle.usage.widget_state import (
    age_text,
    limit_level,
    today_flow,
    widget_state,
)

NOW = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)


def codex(five_hour=32, seven_day=10):
    return RateLimitBucket(
        "codex",
        primary=UsageWindow(100 - five_hour, five_hour, 300, NOW + timedelta(hours=2)),
        secondary=UsageWindow(
            100 - seven_day, seven_day, 10080, NOW + timedelta(days=2)
        ),
    )


def claude(five_hour=75, seven_day=60):
    return RateLimitBucket(
        LIMIT_ID,
        LIMIT_NAME,
        primary=UsageWindow(100 - five_hour, five_hour, 300, NOW + timedelta(hours=3)),
        secondary=UsageWindow(
            100 - seven_day, seven_day, 10080, NOW + timedelta(days=1)
        ),
    )


def snapshot(*buckets, state="available", account="account", updated=NOW):
    return UsageSnapshot(
        availability=UsageAvailability(state, ""),
        buckets=buckets,
        account_hash=account,
        last_updated_at=updated,
    )


class WidgetStateTests(unittest.TestCase):
    def test_both_providers_show_their_tighter_limit_first(self):
        result = widget_state(
            snapshot(codex(), claude()), claude_code_observed_at=NOW, now=NOW
        )
        codex_row, claude_row = result["providers"]
        self.assertEqual(
            (codex_row["main"]["label"], codex_row["main"]["remaining"]), ("주간", 10)
        )
        self.assertEqual(codex_row["other"]["label"], "5시간")
        self.assertEqual(codex_row["main"]["level"], "low")
        self.assertEqual(claude_row["name"], "Claude Code")
        self.assertEqual(claude_row["main"]["remaining"], 60)
        self.assertFalse(result["empty"])

    def test_emphasis_picks_the_chosen_window_when_it_exists(self):
        row = widget_state(snapshot(codex()), emphasis="five_hour", now=NOW)[
            "providers"
        ][0]
        self.assertEqual(
            (row["main"]["label"], row["other"]["label"]), ("5시간", "주간")
        )
        row = widget_state(snapshot(codex()), emphasis="unknown", now=NOW)["providers"][
            0
        ]
        self.assertEqual(row["main"]["label"], "주간")

    def test_reset_display_words_every_limit_the_same_way(self):
        row = widget_state(snapshot(codex()), emphasis="five_hour", now=NOW)[
            "providers"
        ][0]
        self.assertEqual(row["main"]["resetText"], "2시간 0분 뒤 갱신")
        self.assertNotIn("reset", row["main"])
        row = widget_state(
            snapshot(codex()), emphasis="five_hour", reset_display="clock", now=NOW
        )["providers"][0]
        five_hour = clock_text((NOW + timedelta(hours=2)).astimezone())
        self.assertTrue(row["main"]["resetText"].endswith(five_hour + " 갱신"))
        # The 7-day reset is on another day, so it names the date too.
        self.assertRegex(row["other"]["resetText"], r"^\d+/\d+\(.\) 오[전후] ")

    def test_limit_lines_name_the_week_and_put_left_after_the_percent(self):
        row = widget_state(snapshot(codex()), emphasis="five_hour", now=NOW)[
            "providers"
        ][0]
        self.assertEqual(row["main"]["labelLimitText"], "5시간 한도")
        self.assertEqual(row["other"]["remainingText"], "주간 · 10% 남음")

    def test_low_smaller_limit_carries_its_reset_whichever_window_it_is(self):
        # Weekly under the 5-hour ring: 10% left is low, so its reset shows.
        row = widget_state(snapshot(codex()), emphasis="five_hour", now=NOW)[
            "providers"
        ][0]
        self.assertEqual(row["other"]["lowResetText"], "2일 0시간 뒤 갱신")
        # The 5-hour limit under the weekly ring: low only below 30%.
        row = widget_state(
            snapshot(codex(five_hour=29, seven_day=80)), emphasis="seven_day", now=NOW
        )["providers"][0]
        self.assertEqual(row["other"]["label"], "5시간")
        self.assertEqual(row["other"]["lowResetText"], "2시간 0분 뒤 갱신")
        row = widget_state(
            snapshot(codex(five_hour=30, seven_day=80)), emphasis="seven_day", now=NOW
        )["providers"][0]
        self.assertEqual(row["other"]["lowResetText"], "")
        self.assertEqual(row["other"]["resetText"], "2시간 0분 뒤 갱신")

    def test_unseen_or_disabled_providers_take_no_room(self):
        self.assertTrue(
            widget_state(snapshot(state="offline", account=""), now=NOW)["empty"]
        )
        self.assertTrue(
            widget_state(snapshot(codex(), state="disabled"), now=NOW)["providers"]
            == []
        )
        only_claude = widget_state(
            snapshot(claude(), state="offline", account=""), now=NOW
        )
        self.assertEqual([p["key"] for p in only_claude["providers"]], ["claude_code"])
        disabled_claude = widget_state(
            snapshot(codex(), claude()), claude_code_enabled=False, now=NOW
        )
        self.assertEqual([p["key"] for p in disabled_claude["providers"]], ["codex"])

    def test_states_without_limits_are_named(self):
        def state_of(**kwargs):
            return widget_state(snapshot(**kwargs), now=NOW)["providers"][0]["state"]

        self.assertEqual(state_of(state="checking"), "loading")
        self.assertEqual(state_of(state="offline"), "offline")
        self.assertEqual(state_of(state="signed_out"), "no_account")
        claude_row = widget_state(snapshot(codex()), claude_code_enabled=True, now=NOW)[
            "providers"
        ][1]
        self.assertEqual((claude_row["state"], claude_row["main"]), ("no_limits", None))

    def test_old_values_are_marked_stale(self):
        old = snapshot(codex(), updated=NOW - timedelta(minutes=18))
        row = widget_state(old, now=NOW)["providers"][0]
        self.assertEqual((row["state"], row["age"]), ("stale", "18분 전"))
        fresh = widget_state(replace(old, last_updated_at=NOW), now=NOW)
        self.assertEqual(fresh["providers"][0]["state"], "ok")

    def test_old_claude_code_values_stay_grey_without_their_age(self):
        result = widget_state(
            snapshot(codex(), claude(), updated=NOW - timedelta(minutes=18)),
            claude_code_observed_at=NOW - timedelta(hours=8),
            now=NOW,
        )
        codex_row, claude_row = result["providers"]
        self.assertEqual(
            (codex_row["state"], codex_row["sampleText"]), ("stale", "18분 전 표본")
        )
        self.assertEqual(
            (claude_row["state"], claude_row["age"], claude_row["sampleText"]),
            ("stale", "", ""),
        )

    def test_activity_counts_follow_their_provider(self):
        result = widget_state(
            snapshot(codex(), claude()),
            activity={"claude_code": {"running": 1, "attention": 2}},
            now=NOW,
        )
        counts = [(p["running"], p["attention"]) for p in result["providers"]]
        self.assertEqual(counts, [(0, 0), (1, 2)])

    def test_task_visibility_is_distinct_from_an_empty_activity_report(self):
        activity = {"codex": {"running": 2}, "claude_code": {"attention": 1}}
        for visible in (True, False, True):
            result = widget_state(
                snapshot(codex(), claude()),
                activity=activity,
                tasks_visible=visible,
                now=NOW,
            )
            self.assertEqual(result["tasksVisible"], visible)
            counts = [(p["running"], p["attention"]) for p in result["providers"]]
            self.assertEqual(counts, [(2, 0), (0, 1)] if visible else [(0, 0), (0, 0)])
        self.assertEqual(
            activity, {"codex": {"running": 2}, "claude_code": {"attention": 1}}
        )
        empty = widget_state(snapshot(codex()), activity={}, now=NOW)
        self.assertTrue(empty["tasksVisible"])
        self.assertEqual(empty["providers"][0]["noTasksText"], "표시할 작업 없음")

    def test_today_flow_marks_unobserved_hours_and_respects_the_range(self):
        hours = [None] * 24
        hours[9], hours[10], hours[11] = 0, 500, 1_000
        flow = today_flow(hours, (9, 12))
        self.assertEqual(flow["bars"], [0.0, 0.5, 1.0])
        self.assertEqual(flow["total"], "1.5K")
        self.assertEqual(today_flow(hours, (0, 3))["bars"], [-1, -1, -1])
        self.assertIsNone(today_flow([None] * 24))
        self.assertIsNone(today_flow(()))

    def test_today_flow_is_added_per_provider_only_when_requested(self):
        codex_hours = tuple(
            HourlyActivityBucket(NOW, 100 if hour == 9 else None, 1)
            for hour in range(24)
        )
        data = replace(snapshot(codex(), claude()), hourly_activity=codex_hours)
        claude_hours = tuple(300 if hour == 10 else 0 for hour in range(24))
        rows = widget_state(data, today=True, claude_code_hourly=claude_hours, now=NOW)[
            "providers"
        ]
        self.assertEqual(rows[0]["today"]["total"], "100")
        self.assertEqual(rows[1]["today"]["bars"][10], 1.0)
        self.assertNotIn("today", widget_state(data, now=NOW)["providers"][0])

    def test_text_helpers(self):
        self.assertEqual(
            [limit_level(v) for v in (None, 9, 10, 29, 30)],
            ["unknown", "critical", "low", "low", "ok"],
        )
        self.assertEqual(age_text(NOW - timedelta(hours=2), NOW), ("2시간 전", True))
        self.assertEqual(age_text(NOW, NOW), ("방금", False))

    def test_provider_emphases_and_auto_exclusions_across_multi_model_buckets(self):
        codex_main = codex(five_hour=70, seven_day=80)
        codex_spark = RateLimitBucket(
            "codex-spark",
            limit_name="Codex Spark",
            primary=UsageWindow(75, 25, 300, NOW + timedelta(hours=1)),
        )
        ag_gemini = RateLimitBucket(
            "antigravity:gemini",
            limit_name="Gemini Model",
            primary=UsageWindow(50, 50, 300, NOW + timedelta(hours=2)),
            secondary=UsageWindow(10, 90, 10080, NOW + timedelta(days=4)),
        )
        ag_argon = RateLimitBucket(
            "antigravity:argon",
            limit_name="Gemini 4 Argon",
            secondary=UsageWindow(80, 20, 10080, NOW + timedelta(days=5)),
        )
        ag_carbon = RateLimitBucket(
            "antigravity:carbon",
            limit_name="Gemini 4 Carbon",
            secondary=UsageWindow(90, 10, 10080, NOW + timedelta(days=5)),
        )
        snap = snapshot(codex_main, codex_spark, ag_gemini, ag_argon, ag_carbon)

        # Auto picks tightest overall per provider, excluding Carbon when filtered out.
        auto_state = widget_state(
            snap,
            provider_emphases={"codex": "auto", "antigravity": "auto"},
            provider_auto_excluded={
                "codex": ["codex-spark|primary"],
                "antigravity": ["antigravity:carbon|secondary"],
            },
            antigravity_observed_at=NOW,
            now=NOW,
        )
        by_key = {row["key"]: row for row in auto_state["providers"]}
        self.assertEqual(by_key["codex"]["main"]["remaining"], 70)
        self.assertEqual(by_key["codex"]["main"]["label"], "5시간")
        self.assertEqual(by_key["antigravity"]["main"]["remaining"], 20)
        self.assertEqual(by_key["antigravity"]["main"]["label"], "Argon · 주간")
        self.assertIsNone(by_key["antigravity"]["other"])

        # Explicit bucket|slot picks exact model and keeps sibling window in same bucket.
        explicit_state = widget_state(
            snap,
            provider_emphases={
                "codex": "codex-spark|primary",
                "antigravity": "antigravity:gemini|primary",
            },
            antigravity_observed_at=NOW,
            now=NOW,
        )
        by_key = {row["key"]: row for row in explicit_state["providers"]}
        self.assertEqual(by_key["codex"]["main"]["label"], "Codex Spark · 5시간")
        self.assertEqual(by_key["codex"]["main"]["remaining"], 25)
        self.assertEqual(by_key["antigravity"]["main"]["label"], "Gemini · 5시간")
        self.assertEqual(by_key["antigravity"]["other"]["label"], "주간")

        # Unobserved explicit target falls back cleanly to auto.
        fallback_state = widget_state(
            snap,
            provider_emphases={"antigravity": "antigravity:claude_gpt|secondary"},
            antigravity_observed_at=NOW,
            now=NOW,
        )
        ag_row = next(
            r for r in fallback_state["providers"] if r["key"] == "antigravity"
        )
        self.assertEqual(ag_row["main"]["label"], "Carbon · 주간")
        self.assertEqual(ag_row["main"]["remaining"], 10)

    def test_antigravity_dynamic_short_widget_prefixes(self):
        ag_neon = RateLimitBucket(
            "antigravity:neon",
            limit_name="Gemini 4 Neon",
            primary=UsageWindow(60, 40, 300, NOW + timedelta(hours=2)),
        )
        ag_pro = RateLimitBucket(
            "antigravity:gemini_pro",
            limit_name="Gemini Pro",
            primary=UsageWindow(70, 30, 300, NOW + timedelta(hours=2)),
        )
        ag_long = RateLimitBucket(
            "antigravity:super_ultra",
            limit_name="Gemini 4 SuperUltraModel",
            primary=UsageWindow(80, 20, 300, NOW + timedelta(hours=2)),
        )

        with tempfile.TemporaryDirectory() as tmp:
            rules_path = Path(tmp) / "agent-quota-rules.json"
            with patch.dict(
                os.environ,
                {"WATCHED_KETTLE_QUOTA_RULES_PATH": str(rules_path)},
            ):
                for bucket, expected_prefix in (
                    (ag_neon, "Neon"),
                    (ag_pro, "Gemini Pro"),
                    (ag_long, "SuperUltraMo"),
                ):
                    with self.subTest(limit_id=bucket.limit_id):
                        state = widget_state(
                            snapshot(bucket, state="offline", account=""),
                            antigravity_observed_at=NOW,
                            now=NOW,
                        )
                        ag_row = next(
                            r for r in state["providers"] if r["key"] == "antigravity"
                        )
                        self.assertEqual(
                            ag_row["main"]["label"], f"{expected_prefix} · 5시간"
                        )
                        self.assertLessEqual(len(expected_prefix), 12)

                rules_path.write_text(
                    json.dumps(
                        {
                            "schemaVersion": 1,
                            "revision": 2,
                            "antigravity": {
                                "widgetShortLabels": {"neon": "Neon4"},
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                custom_state = widget_state(
                    snapshot(ag_neon, state="offline", account=""),
                    antigravity_observed_at=NOW,
                    now=NOW,
                )
                custom_ag = next(
                    r for r in custom_state["providers"] if r["key"] == "antigravity"
                )
                self.assertEqual(custom_ag["main"]["label"], "Neon4 · 5시간")


if __name__ == "__main__":
    unittest.main()
