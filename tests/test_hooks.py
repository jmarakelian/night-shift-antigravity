import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "hooks"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import deadline_watcher  # noqa: E402
import night_shift_state  # noqa: E402
import safety_gate  # noqa: E402


class TestHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_safety_gate_blocks_live_and_allows_local(self):
        self.assertEqual(safety_gate.evaluate_command("pytest tests/")[0], "allow")
        self.assertEqual(
            safety_gate.evaluate_command("psql -h localhost -U dev")[0], "allow"
        )
        self.assertEqual(
            safety_gate.evaluate_command("psql -h prod.db.internal -U admin")[0], "deny"
        )
        self.assertEqual(
            safety_gate.evaluate_command("git push origin main")[0], "deny"
        )
        self.assertEqual(
            safety_gate.evaluate_command("firebase deploy --only hosting")[0], "deny"
        )

    def test_deadline_watcher_injects_only_past_cutoff(self):
        tz = ZoneInfo("UTC")
        past_stop = datetime(2020, 1, 1, 6, 0, tzinfo=tz).isoformat()
        state = night_shift_state.init_session(
            self.ws,
            slug="hook-test",
            pieces=[{"id": "p1", "title": "Piece 1"}],
            stop_time_str=None,
            tz_name="UTC",
        )
        state["stop_time_iso"] = past_stop
        night_shift_state.save_state(self.ws, state)

        out = deadline_watcher.evaluate_pre_invocation(self.ws)
        self.assertIn("injectSteps", out)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("WRAP-UP REQUIRED", msg)


if __name__ == "__main__":
    unittest.main()
