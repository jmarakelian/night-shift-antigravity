"""Tests for preflight, DAG/plan validation, CLI subcommands, resume context, and stop_daemons."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import daemon_ctl  # noqa: E402
import night_shift_state  # noqa: E402
import preflight  # noqa: E402


class TestPreflightAndCli(unittest.TestCase):
    def test_validate_dag_catches_cycle_missing_and_duplicate(self):
        errs_cycle = preflight.validate_dag([
            {"id": "p1", "title": "A", "depends_on": ["p2"]},
            {"id": "p2", "title": "B", "depends_on": ["p1"]},
        ])
        self.assertTrue(any("cycle" in e.lower() for e in errs_cycle))

        errs_missing = preflight.validate_dag([
            {"id": "p1", "title": "A", "depends_on": ["p99"]},
        ])
        self.assertTrue(any("unknown piece 'p99'" in e for e in errs_missing))

        errs_dup = preflight.validate_dag([
            {"id": "p1", "title": "A"},
            {"id": "p1", "title": "B"},
        ])
        self.assertTrue(any("Duplicate piece id 'p1'" in e for e in errs_dup))

    def test_init_session_rejects_invalid_dag(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            with self.assertRaises(ValueError):
                night_shift_state.init_session(
                    ws,
                    slug="bad",
                    pieces=[
                        {"id": "p1", "title": "A", "depends_on": ["p2"]},
                        {"id": "p2", "title": "B", "depends_on": ["p1"]},
                    ],
                    stop_time_str=None,
                    tz_name="America/New_York",
                )

    def test_validate_plan_alignment(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "docs").mkdir()
            (ws / "docs" / "NIGHT_SHIFT_PLAN.md").write_text(
                "# Plan\n## piece-1: Setup\n### piece-2: API\n",
                encoding="utf-8",
            )
            ok_errs = preflight.validate_plan_alignment(
                ws, [{"id": "piece-1"}, {"id": "piece-2"}]
            )
            self.assertEqual(ok_errs, [])

            bad_errs = preflight.validate_plan_alignment(
                ws, [{"id": "piece-1"}, {"id": "piece-3"}]
            )
            self.assertEqual(len(bad_errs), 1)
            self.assertIn("piece-3", bad_errs[0])

    def test_resume_persists_decision_resolution_and_wip_patch(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            subprocess.run(["git", "init", "-b", "main"], cwd=str(ws), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(ws), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(ws), check=True)
            (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(ws), check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(ws), check=True, capture_output=True)

            night_shift_state.init_session(
                ws,
                slug="res-test",
                pieces=[{"id": "p1", "title": "Auth"}],
                stop_time_str=None,
                tz_name="America/New_York",
            )
            # Dirty worktree -> quarantine to wip-p1
            (ws / "app.py").write_text("x = 2\n", encoding="utf-8")
            wip = night_shift_state.quarantine_dirty_worktree(ws, "p1")
            self.assertEqual(wip, "night-shift/wip-p1")

            state = night_shift_state.load_state(ws)
            night_shift_state.block_piece_and_dependents(
                state, "p1", status="blocked_on_decision", question="OAuth or magic link?", wip_branch=wip
            )
            night_shift_state.save_state(ws, state)

            resumed = night_shift_state.init_resume_scoped(
                ws, resolve_ids=["p1"], resolutions={"p1": "Use magic link"}
            )
            p1 = resumed["pieces"][0]
            self.assertEqual(p1["status"], "pending")
            self.assertEqual(p1["decision_resolution"], "Use magic link")
            self.assertEqual(p1["wip_patch"], ".night-shift/wip-p1.patch")
            patch_text = (ws / ".night-shift" / "wip-p1.patch").read_text(encoding="utf-8")
            self.assertIn("+x = 2", patch_text)

    def test_stop_daemons_preserves_caffeinate_pid(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            daemon_ctl.save_daemons(ws, {"daemons": [], "caffeinate_pid": 999999})
            res = daemon_ctl.stop_daemons(ws)
            self.assertTrue(res["caffeinate_preserved"])
            self.assertEqual(daemon_ctl.load_daemons(ws)["caffeinate_pid"], 999999)

    def test_cli_init_status_preflight_abort(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            subprocess.run(["git", "init", "-b", "night-shift/cli"], cwd=str(ws), check=True, capture_output=True)
            pieces_file = ws / "pieces.json"
            pieces_file.write_text(json.dumps([{"id": "p1", "title": "Core"}]), encoding="utf-8")

            script = str(SCRIPTS_DIR / "night_shift_state.py")
            p_init = subprocess.run(
                [sys.executable, script, "--workspace", str(ws), "init", "--slug", "cli", "--pieces-file", str(pieces_file)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(p_init.stdout)["pieces"], 1)

            p_status = subprocess.run(
                [sys.executable, script, "--workspace", str(ws), "status"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(p_status.stdout)["counts"]["pending"], 1)

            p_abort = subprocess.run(
                [sys.executable, script, "--workspace", str(ws), "abort"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(p_abort.stdout)["reason"], "aborted_by_user")


if __name__ == "__main__":
    unittest.main()
