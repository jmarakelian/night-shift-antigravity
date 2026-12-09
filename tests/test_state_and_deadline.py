import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import night_shift_state  # noqa: E402


class TestNightShiftState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_stop_time_overnight_rollover(self):
        tz = ZoneInfo("America/New_York")
        now = datetime(2026, 12, 8, 23, 15, tzinfo=tz)
        stop_dt = night_shift_state.parse_stop_time("6:30 AM", "America/New_York", now=now)
        self.assertEqual(stop_dt.day, 9)
        self.assertEqual(stop_dt.hour, 6)
        self.assertEqual(stop_dt.minute, 30)

    def test_deadline_and_buffer_and_90_percent_quota(self):
        tz = ZoneInfo("America/New_York")
        now = datetime(2026, 12, 8, 23, 0, tzinfo=tz)
        state = night_shift_state.init_session(
            self.ws,
            slug="demo",
            pieces=[{"id": "p1", "title": "Piece 1"}],
            stop_time_str="2026-12-09T06:30:00-05:00",
            tz_name="America/New_York",
            wrap_up_buffer_minutes=10,
            max_agent_calls=100,
        )
        # Before buffer (06:19) -> keep going
        res_before = night_shift_state.check_deadline(
            state, now=datetime(2026, 12, 9, 6, 19, tzinfo=tz)
        )
        self.assertFalse(res_before["should_stop"])

        # Inside 10-minute buffer (06:20) -> stop
        res_at = night_shift_state.check_deadline(
            state, now=datetime(2026, 12, 9, 6, 20, tzinfo=tz)
        )
        self.assertTrue(res_at["should_stop"])
        self.assertEqual(res_at["reason"], "deadline_reached")

        # 90% quota guard -> stop even before deadline
        state["agent_calls_used"] = 90
        res_quota = night_shift_state.check_deadline(state, now=now)
        self.assertTrue(res_quota["should_stop"])
        self.assertEqual(res_quota["reason"], "quota_90_percent")

    def test_dag_blocking_only_pauses_transitive_dependents(self):
        pieces = [
            {"id": "p1", "title": "Stripe webhook", "depends_on": []},
            {"id": "p2", "title": "Dunning emails", "depends_on": ["p1"]},
            {"id": "p3", "title": "Analytics summary", "depends_on": ["p2"]},
            {"id": "p4", "title": "Search bar UI", "depends_on": []},
        ]
        state = night_shift_state.init_session(
            self.ws, slug="dag-test", pieces=pieces, stop_time_str="06:30", tz_name="UTC"
        )
        blocked = night_shift_state.block_piece_and_dependents(
            state, "p1", status="blocked_on_decision", question="Retry 3x or 1x?"
        )
        self.assertEqual(blocked, ["p2", "p3"])

        # p4 is independent and MUST remain ready!
        nxt = night_shift_state.next_ready_piece(state)
        self.assertIsNotNone(nxt)
        self.assertEqual(nxt["id"], "p4")

    def test_scoped_resume_locks_scope_and_removes_time_limit(self):
        pieces = [
            {"id": "p1", "title": "Done piece", "depends_on": []},
            {"id": "p2", "title": "Decision piece", "depends_on": []},
            {"id": "p3", "title": "Dependent piece", "depends_on": ["p2"]},
            {"id": "p4", "title": "Unfinished piece", "depends_on": []},
        ]
        state = night_shift_state.init_session(
            self.ws, slug="resume-test", pieces=pieces, stop_time_str="06:30", tz_name="UTC"
        )
        state["pieces"][0]["status"] = "completed"
        state["agent_calls_used"] = 55
        night_shift_state.block_piece_and_dependents(
            state, "p2", status="blocked_on_decision", question="Pick plan?"
        )
        night_shift_state.save_state(self.ws, state)

        resumed = night_shift_state.init_resume_scoped(self.ws, resolve_ids=["p2"])
        self.assertEqual(resumed["mode"], "resume_scoped")
        self.assertIsNone(resumed["stop_time_iso"])
        self.assertEqual(resumed["agent_calls_used"], 0)
        self.assertEqual(resumed["locked_scope_ids"], ["p2", "p3", "p4"])

        # Out-of-scope piece must raise
        with self.assertRaises(ValueError):
            night_shift_state.validate_scope(resumed, "p999")

        # Deadline check in resume_scoped never stops for time
        dl = night_shift_state.check_deadline(resumed)
        self.assertFalse(dl["should_stop"])

    def test_deterministic_wrap_up_writes_handoff_report_and_audit(self):
        subprocess.run(["git", "init"], cwd=self.ws, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.ws, check=True)
        subprocess.run(["git", "config", "user.name", "Tester"], cwd=self.ws, check=True)
        (self.ws / "README.md").write_text("init\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.ws, check=True, capture_output=True)
        subprocess.run(["git", "branch", "-M", "main"], cwd=self.ws, check=True)
        subprocess.run(["git", "checkout", "-b", "night-shift/demo"], cwd=self.ws, check=True, capture_output=True)

        state = night_shift_state.init_session(
            self.ws,
            slug="demo",
            pieces=[
                {"id": "p1", "title": "Auth", "depends_on": []},
                {"id": "p2", "title": "Billing", "depends_on": []},
            ],
            stop_time_str="06:30",
            tz_name="UTC",
            base_branch="main",
        )
        state["pieces"][0]["status"] = "completed"
        state["pieces"][0]["tests_passed"] = 5
        state["pieces"][1]["status"] = "in_progress"
        night_shift_state.save_state(self.ws, state)

        # Simulate dirty partial edit on p2
        (self.ws / "partial.txt").write_text("wip\n", encoding="utf-8")
        res = night_shift_state.wrap_up(self.ws, "deadline_reached", active_piece_id="p2")

        self.assertEqual(res["wip_branch"], "night-shift/wip-p2")
        self.assertTrue((self.ws / "NIGHT_SHIFT_HANDOFF.md").exists())
        self.assertTrue((self.ws / "NIGHT_SHIFT_REPORT.md").exists())
        self.assertTrue((self.ws / ".night-shift" / "audit.jsonl").exists())
        # Worktree must be clean of partial.txt after quarantine
        rc, status = night_shift_state._run_git(self.ws, ["status", "--porcelain"])
        self.assertEqual(rc, 0)
        self.assertNotIn("partial.txt", status)
        rc_b, branches = night_shift_state._run_git(self.ws, ["branch"])
        self.assertEqual(rc_b, 0)
        self.assertIn("night-shift/wip-p2", branches)

    def test_evaluate_live_quota_pause_vs_wrap_up(self):
        state = night_shift_state.init_session(
            self.ws,
            slug="quota-test",
            pieces=[{"id": "p1", "title": "P1"}],
            stop_time_str="2026-12-09T06:30:00-05:00",
            tz_name="America/New_York",
            wrap_up_buffer_minutes=10,
        )
        # 5h at 8% remaining (<10%), resets at 04:00 EST (before 06:20 cutoff) -> pause_until_reset
        usage_pause = {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "buckets": [
                                {"window": "weekly", "remaining_fraction": 0.80, "reset_time": "2026-12-14T03:00:00Z"},
                                {"window": "5h", "remaining_fraction": 0.08, "reset_time": "2026-12-09T09:00:00Z"},
                            ]
                        }
                    ]
                }
            },
        }
        res_pause = night_shift_state.evaluate_live_quota(usage_pause, state)
        self.assertEqual(res_pause["action"], "pause_until_reset")

        # 5h resets at 07:00 EST (12:00Z, after 06:20 cutoff) -> wrap_up
        usage_late = {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "buckets": [
                                {"window": "weekly", "remaining_fraction": 0.80, "reset_time": "2026-12-14T03:00:00Z"},
                                {"window": "5h", "remaining_fraction": 0.08, "reset_time": "2026-12-09T12:00:00Z"},
                            ]
                        }
                    ]
                }
            },
        }
        res_late = night_shift_state.evaluate_live_quota(usage_late, state)
        self.assertEqual(res_late["action"], "wrap_up")

        # Weekly at 9% remaining -> wrap_up immediately regardless of 5h
        usage_weekly = {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "buckets": [
                                {"window": "weekly", "remaining_fraction": 0.09, "reset_time": "2026-12-14T03:00:00Z"},
                                {"window": "5h", "remaining_fraction": 0.50, "reset_time": "2026-12-09T09:00:00Z"},
                            ]
                        }
                    ]
                }
            },
        }
        res_weekly = night_shift_state.evaluate_live_quota(usage_weekly, state)
        self.assertEqual(res_weekly["action"], "wrap_up")
        self.assertEqual(res_weekly["reason"], "weekly_quota_90_percent")

    def test_relative_weekly_budget_cap(self):
        state = night_shift_state.init_session(
            self.ws,
            slug="rel-budget",
            pieces=[{"id": "p1", "title": "P1"}],
            stop_time_str="06:30",
            tz_name="UTC",
            max_weekly_spend_fraction=0.20,
            starting_weekly_fraction=0.80,
        )
        # Used 15% (0.80 -> 0.65) -> continue
        usage_ok = {
            "status": "SUCCESS",
            "command": {"data": {"groups": [{"buckets": [{"window": "weekly", "remaining_fraction": 0.65}]}]}},
        }
        self.assertEqual(night_shift_state.evaluate_live_quota(usage_ok, state)["action"], "continue")

        # Used 21% (0.80 -> 0.59) >= 20% budget -> wrap_up
        usage_over = {
            "status": "SUCCESS",
            "command": {"data": {"groups": [{"buckets": [{"window": "weekly", "remaining_fraction": 0.59}]}]}},
        }
        res_over = night_shift_state.evaluate_live_quota(usage_over, state)
        self.assertEqual(res_over["action"], "wrap_up")
        self.assertEqual(res_over["reason"], "relative_weekly_budget_reached")

    def test_report_uses_latest_suite_count_and_gitignore_includes_venture_studio(self):
        night_shift_state.ensure_gitignore(self.ws)
        gi_lines = (self.ws / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".night-shift/", gi_lines)
        self.assertIn(".venture-studio/", gi_lines)
        self.assertIn(".DS_Store", gi_lines)

        state = {
            "slug": "vault",
            "status": "wrapped_up",
            "base_branch": "dev",
            "branch_name": "night-shift/vault",
            "pieces": [
                {"id": "p1", "title": "Scaffold", "status": "completed", "tests_passed": 7, "review_rounds": 2},
                {"id": "p4", "title": "Dashboard", "status": "completed", "tests_passed": 13, "review_rounds": 2},
            ],
        }
        report = night_shift_state.render_report_md(state, "1 file changed", "abc1234")
        self.assertIn("Latest full test suite passing: `13`", report)
        self.assertNotIn("`20`", report)

    def test_wrap_up_records_ending_quota_telemetry(self):
        subprocess.run(["git", "init"], cwd=self.ws, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.ws, check=True)
        subprocess.run(["git", "config", "user.name", "Tester"], cwd=self.ws, check=True)
        (self.ws / "README.md").write_text("init\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.ws, check=True, capture_output=True)
        subprocess.run(["git", "branch", "-M", "main"], cwd=self.ws, check=True)

        state = night_shift_state.init_session(
            self.ws,
            slug="telemetry",
            pieces=[{"id": "p1", "title": "Init"}],
            stop_time_str="06:30",
            tz_name="UTC",
            max_weekly_spend_fraction=0.10,
            starting_weekly_fraction=0.78,
        )
        state["pieces"][0]["status"] = "completed"
        state["pieces"][0]["tests_passed"] = 5
        night_shift_state.save_state(self.ws, state)

        mock_usage = {
            "status": "SUCCESS",
            "command": {"data": {"groups": [{"buckets": [{"window": "weekly", "remaining_fraction": 0.75}]}]}},
        }
        with patch.object(night_shift_state, "fetch_agy_usage", return_value=mock_usage):
            night_shift_state.wrap_up(self.ws, "all_ready_pieces_processed")

        saved = night_shift_state.load_state(self.ws)
        self.assertEqual(saved["ending_weekly_fraction"], 0.75)
        self.assertEqual(saved["weekly_spend_fraction"], 0.03)
        handoff = (self.ws / "NIGHT_SHIFT_HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("Weekly Quota Used", handoff)
        self.assertIn("3.00%", handoff)

    def test_scoped_resume_refreshes_starting_weekly_fraction(self):
        state = night_shift_state.init_session(
            self.ws,
            slug="resume-quota",
            pieces=[{"id": "p1", "title": "P1"}],
            stop_time_str="06:30",
            tz_name="UTC",
            max_weekly_spend_fraction=0.10,
            starting_weekly_fraction=0.80,
        )
        state["ending_weekly_fraction"] = 0.68
        state["weekly_spend_fraction"] = 0.12
        night_shift_state.save_state(self.ws, state)

        mock_usage = {
            "status": "SUCCESS",
            "command": {"data": {"groups": [{"buckets": [{"window": "weekly", "remaining_fraction": 0.67}]}]}},
        }
        with patch.object(night_shift_state, "fetch_agy_usage", return_value=mock_usage):
            resumed = night_shift_state.init_resume_scoped(self.ws)

        self.assertEqual(resumed["starting_weekly_fraction"], 0.67)
        self.assertNotIn("ending_weekly_fraction", resumed)
        self.assertNotIn("weekly_spend_fraction", resumed)


if __name__ == "__main__":
    unittest.main()
