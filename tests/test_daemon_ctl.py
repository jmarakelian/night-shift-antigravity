import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import daemon_ctl  # noqa: E402


class TestDaemonCtl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        daemon_ctl.stop_all(self.ws)
        self.tmp.cleanup()

    def test_start_and_stop_all_process_group(self):
        entry = daemon_ctl.start_daemon(
            self.ws,
            name="sleeper",
            command="python3 -c 'import time; time.sleep(60)'",
        )
        self.assertIn("pid", entry)
        loaded = daemon_ctl.load_daemons(self.ws)
        self.assertEqual(len(loaded["daemons"]), 1)

        res = daemon_ctl.stop_all(self.ws)
        self.assertTrue(res["daemons_stopped"][0]["stopped"])
        self.assertEqual(daemon_ctl.load_daemons(self.ws)["daemons"], [])


if __name__ == "__main__":
    unittest.main()
