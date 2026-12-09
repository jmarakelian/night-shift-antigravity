import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import repo_search  # noqa: E402


class TestRepoSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / "src").mkdir()
        (self.ws / "node_modules" / "pkg").mkdir(parents=True)
        (self.ws / "src" / "auth.py").write_text(
            "def verify_session(token):\n    return bool(token)\n", encoding="utf-8"
        )
        (self.ws / "node_modules" / "pkg" / "index.js").write_text(
            "function verify_session() {}\n", encoding="utf-8"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_ranks_symbols_and_skips_node_modules(self):
        res = repo_search.search_repo(self.ws, ["verify_session"])
        self.assertEqual(res["total_matching_files"], 1)
        self.assertEqual(res["results"][0]["file"], "src/auth.py")
        self.assertTrue(res["results"][0]["matches"][0]["symbol"])


if __name__ == "__main__":
    unittest.main()
