"""Codex confidence, correlated outcomes and dismissal across actual Qt rows."""

import unittest
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path

from tests import test_bubble_state_regressions as helpers
from tests.test_codex_turn_status import Client
from watched_kettle.features.project_activity.service import ThreadMetadata
from watched_kettle.integrations.activity_recovery import RecoverySnapshot
from watched_kettle.integrations.codex_log import CodexLogMonitor
from watched_kettle.integrations.codex_turn_status import _TurnStatusWorker
from watched_kettle.state.codex_activity import CodexTurnOutcome


class CodexStateProjectionTests(unittest.TestCase):
    setUpClass = classmethod(helpers.BubbleStateRegressions.setUpClass.__func__)
    setUp = helpers.BubbleStateRegressions.setUp
    tearDown = helpers.BubbleStateRegressions.tearDown
    send = helpers.BubbleStateRegressions.send
    start = helpers.BubbleStateRegressions.start
    advance = helpers.BubbleStateRegressions.advance
    row = helpers.BubbleStateRegressions.row
    window = helpers.BubbleStateRegressions.window

    def test_normal_file_analysis_stays_working_and_leaves_no_wait_after_completion(
        self,
    ):
        root = Path(self.directory.name) / "sessions"
        root.mkdir()
        path = root / "rollout-11111111-1111-4111-8111-111111111111.jsonl"
        wall = self.projects.wall_now()
        monitor = CodexLogMonitor(
            root, now=lambda: datetime.fromtimestamp(wall, timezone.utc)
        )
        self.addCleanup(monitor.close)
        self.server.log_monitor = None  # Replace the helper's scope-only stub.
        self.server.attach_log_monitor(monitor)
        monitor.start()

        def record(kind, **payload):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(
                    json.dumps(
                        dict(
                            type=kind,
                            timestamp=datetime.fromtimestamp(
                                wall, timezone.utc
                            ).isoformat(),
                            payload=payload,
                        )
                    )
                    + "\n"
                )
            monitor.poll_now()
            self.controller._render()
            self.app.processEvents()

        record("session_meta", id="t", source="cli")
        record("event_msg", type="task_started", turn_id="1")
        self.projects.set_metadata(
            ThreadMetadata("t", "p", "Project", title="File analysis"),
            self.projects.generation,
        )

        def assert_working():
            self.assertEqual(self.row("t").badge.text(), "작업 중")
            self.assertEqual(self.projects.cards[0].working, 1)
            self.assertEqual(self.projects.cards[0].waiting, 0)
            self.assertEqual(self.pet.agent_controller.aggregate_state.state, "running")
            self.assertIsNone(
                self.pet.agent_controller.current_presentation.persistent_notice
            )

        assert_working()
        for kind in ("function_call", "custom_tool_call"):
            with self.subTest(kind=kind):
                record("response_item", type=kind, name="exec_command", call_id=kind)
                assert_working()
                record("response_item", type=kind + "_output", call_id=kind)
                assert_working()
        record("response_item", type="reasoning")
        assert_working()

        record("event_msg", type="task_complete", turn_id="1")
        self.assertEqual(self.row("t").badge.text(), "종료됨")
        self.assertFalse(self.projects.completions)
        self.send("done", thread="t")
        self.assertEqual(self.row("t").badge.text(), "완료")
        self.assertEqual(len(self.projects.completions), 1)
        item = self.projects.activities["t"]
        self.assertFalse(item.active_tools | item.waits | item.question_waits)
        self.assertFalse(item.permissions)
        self.assertEqual(self.projects.cards[0].working, 0)
        self.assertEqual(self.projects.cards[0].waiting, 0)
        self.assertEqual(self.pet.agent_controller.aggregate_state.state, "idle")
        self.assertIsNone(
            self.pet.agent_controller.current_presentation.persistent_notice
        )

        record("response_item", type="function_call_output", call_id="function_call")
        self.assertEqual(self.row("t").badge.text(), "완료")
        self.advance(301)
        self.assertFalse(self.controller.visible_windows)
        self.assertFalse(self.projects.cards)

    def test_long_reasoning_survives_incomplete_interruptions_and_finishes_once(self):
        worker = _TurnStatusWorker(Client, clock=lambda: self.now)
        worker.outcome.connect(
            lambda _, result: self.activity.observe_turn_outcome(result)
        )

        def read_turn(status, completed_at=None):
            worker.sync(self.projects.codex_turn_targets(), worker.epoch)
            self.assertIsNotNone(worker.pending)
            turn = dict(id="1", status=status, completedAt=completed_at)
            worker.client.response_received.emit(
                worker.pending[0], "thread/turns/list", {}, dict(data=[turn]), None
            )
            self.controller._render()

        self.start()
        self.advance(60)
        for elapsed in range(60, 301, 30):
            with self.subTest(elapsed=elapsed):
                read_turn("interrupted")
                self.assertEqual(self.row().badge.text(), "응답 없음")
                self.assertEqual(self.projects.cards[0].working, 0)
                self.assertEqual(
                    self.pet.agent_controller.current_presentation.active_count, 0
                )
                self.assertFalse(self.projects.completions)
            if elapsed < 300:
                self.advance(30)

        self.advance(7)
        self.send("heartbeat")
        self.assertEqual(self.row().badge.text(), "작업 중")
        self.assertEqual(self.projects.cards[0].working, 1)
        self.advance(6)
        self.send("ended")
        read_turn("completed", 1_797_408_402)
        self.assertEqual(self.row().badge.text(), "완료")
        self.assertEqual(len(self.projects.completions), 1)
        self.send("done")
        self.assertEqual(self.row().badge.text(), "완료")
        self.assertEqual(len(self.projects.completions), 1)
        self.assertEqual(self.projects.cards[0].working, 0)

    def test_uncertain_is_idle_count_free_and_can_be_hidden_until_real_activity(self):
        self.start()
        self.advance(61)
        self.assertEqual(self.pet.current_state, "idle")
        self.assertEqual(self.pet.agent_controller.current_presentation.active_count, 0)
        row = self.row()
        self.assertIn("마지막 확인:", row.badge.toolTip())
        self.assertFalse(row.close_button.isHidden())
        row.close_button.click()
        self.controller._render()
        self.assertFalse(self.controller.visible_windows)
        self.assertIn("a", self.projects.activities)
        self.projects.set_metadata(
            replace(self.projects.metadata["a"], title="new title"), 0
        )
        self.controller._render()
        self.assertFalse(self.controller.visible_windows)
        self.send("heartbeat")
        self.assertEqual(self.row().badge.text(), "작업 중")
        self.assertEqual(self.pet.current_state, "running")

    def test_old_dismissal_cannot_hide_new_activity_or_turn(self):
        self.start()
        self.advance(61)
        token = self.projects.cards[0].rows[0].dismiss_id
        self.send("heartbeat")
        self.projects.dismiss_rows([token])
        self.assertTrue(self.projects.cards)
        self.send("prompt", turn="2")
        self.projects.dismiss_rows([token])
        self.assertTrue(self.projects.cards)

    def test_ended_is_neutral_and_confirmation_keeps_original_deadlines(self):
        self.start()
        self.send("ended", outcome_reason="usage_limit")
        first = self.projects.activities["a"].terminal_at
        self.assertEqual(self.row().badge.text(), "종료됨")
        self.assertFalse(self.projects.completions)
        target = self.projects.codex_turn_targets()[0]
        self.advance(2)
        self.activity.observe_turn_outcome(CodexTurnOutcome(target, "done"))
        self.controller._render()
        self.assertEqual(self.row().badge.text(), "완료")
        self.assertEqual(self.projects.completions[0].highlight_until, first + 15)
        self.assertEqual(self.projects.completions[0].expires_at, first + 300)
        self.assertEqual(self.pet.current_state, "idle")

    def test_failure_reason_only_from_correlated_terminal_evidence(self):
        self.start()
        self.advance(61)
        target = self.projects.codex_turn_targets()[0]
        self.activity.observe_turn_outcome(
            CodexTurnOutcome(target, "failed", "usage_limit")
        )
        self.controller._render()
        self.assertEqual(self.row().badge.text(), "사용량 한도")
        self.assertFalse(self.projects.completions)

    def test_expired_ended_and_new_turn_cannot_be_resurrected(self):
        self.start()
        self.send("ended")
        target = self.projects.codex_turn_targets()[0]
        self.advance(9)
        self.activity.observe_turn_outcome(CodexTurnOutcome(target, "done"))
        self.assertFalse(self.projects.completions)
        self.send("prompt", turn="2")
        self.activity.observe_turn_outcome(CodexTurnOutcome(target, "failed"))
        self.assertEqual(self.projects.activities["a"].state, "running")

    def test_hidden_uncertain_is_not_resurrected_by_a_read_reply(self):
        self.start()
        self.advance(61)
        target = self.projects.codex_turn_targets()[0]
        self.projects.dismiss_rows([self.projects.cards[0].rows[0].dismiss_id])
        self.activity.observe_turn_outcome(
            CodexTurnOutcome(target, "failed", "usage_limit")
        )
        self.assertFalse(self.projects.cards)

    def test_confirmed_recovery_becomes_live_before_later_completion(self):
        self.projects.restore_activity(
            RecoverySnapshot(
                "r",
                "t",
                "main",
                self.projects.wall_now() - 30,
                self.projects.wall_now() - 1,
                self.projects.wall_now(),
            )
        )
        self.send("heartbeat", thread="r", turn="t")
        self.assertFalse(self.projects.activities["r"].recovered)
        self.advance(61)
        target = self.projects.codex_turn_targets()[0]
        self.activity.observe_turn_outcome(CodexTurnOutcome(target, "done"))
        self.assertEqual(len(self.projects.completions), 1)

    def test_explicit_main_success_can_confirm_unknown_scope_ended(self):
        self.send("prompt", agent_scope="unknown")
        self.send("ended", agent_scope="unknown")
        self.assertFalse(self.projects.completions)
        self.send("done", agent_scope="main", transport=helpers.JSONL_TRANSPORT)
        self.assertEqual(len(self.projects.completions), 1)

    def test_heartbeat_refreshes_pet_beyond_twelve_hours(self):
        self.start()
        self.advance(12 * 3600 + 1)
        self.send("heartbeat")
        self.pet.agent_controller.expire_stale_sessions()
        self.assertEqual(self.pet.current_state, "running")
        self.assertEqual(self.pet.agent_controller.current_presentation.active_count, 1)

    def test_stale_children_do_not_mask_or_resurrect_parent_results(self):
        for terminal in ("done", "failed", "cancelled", "ended"):
            with self.subTest(terminal=terminal):
                self.projects.reset()
                self.start()
                self.send(
                    "prompt",
                    thread="child",
                    agent_scope="subagent",
                    parent_session_id="a",
                )
                self.advance(61)
                self.send(terminal)
                self.assertEqual(self.projects.cards[0].rows[0].state, terminal)
                self.advance(301)
                self.assertFalse(self.projects.cards)
                self.send("heartbeat", thread="child", agent_scope="subagent")
                if terminal == "cancelled":
                    # An explicit parent stop freezes the old child turn (stage 5).
                    self.assertFalse(self.projects.cards)
                else:
                    self.assertEqual(self.projects.cards[0].rows[0].state, "running")

    def test_fresh_child_and_human_wait_are_preserved(self):
        self.start()
        self.send(
            "prompt", thread="child", agent_scope="subagent", parent_session_id="a"
        )
        self.send("waiting", thread="child", agent_scope="subagent", event_id="ask")
        self.advance(61)
        self.send("done")
        self.assertEqual(self.projects.cards[0].rows[0].state, "waiting")

    def test_internal_failure_does_not_interrupt_main_work(self):
        self.start()
        self.send("prompt", thread="guardian", agent_scope="internal")
        self.send("failed", thread="guardian", agent_scope="internal")
        self.assertEqual(self.pet.current_state, "running")
        self.assertEqual(self.pet.agent_controller.current_presentation.active_count, 1)
        self.assertIsNone(self.pet.agent_controller.current_presentation.notice)

    def test_recovery_terminal_evidence_drops_row_without_completion(self):
        self.projects.restore_activity(
            RecoverySnapshot(
                "recovered",
                "t",
                "main",
                self.projects.wall_now() - 30,
                self.projects.wall_now() - 1,
                self.projects.wall_now(),
            )
        )
        target = self.projects.codex_turn_targets()[0]
        self.activity.observe_turn_outcome(CodexTurnOutcome(target, "done"))
        self.assertNotIn("recovered", self.projects.activities)
        self.assertFalse(self.projects.completions)
