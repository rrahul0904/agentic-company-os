import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "fixture")
        self.sha = self.git("rev-parse", "HEAD").strip()
        self.evidence = self.root / "evidence"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True)

    def execute(self, code="print('ok')", timeout=5):
        with patch.dict(runner.PROFILES, {"fixture": [("check", (sys.executable, "-c", code))]}):
            return runner.run(self.repo, self.sha, "fixture", self.evidence, timeout, 0)

    def test_real_pass_and_hash(self):
        path, data = self.execute()
        self.assertEqual(data["status"], "PASS_LOCAL_CI")
        self.assertFalse(data["independent_acceptance"])
        self.assertEqual(json.loads(path.read_text()), data)
        self.assertEqual(data["steps"][0]["sha256"], hashlib.sha256((path.parent / "check.log").read_bytes()).hexdigest())

    def test_failure(self):
        _, data = self.execute("raise SystemExit(7)")
        self.assertEqual((data["status"], data["steps"][0]["exit_code"]), ("FAIL", 7))

    def test_timeout(self):
        _, data = self.execute("import time; time.sleep(5)", 1)
        self.assertEqual(data["steps"][0]["exit_code"], 124)
        self.assertEqual(data["status"], "FAIL")

    def test_dirty(self):
        (self.repo / "dirty").write_text("x")
        with self.assertRaises(ValueError): self.execute()

    def test_wrong_sha(self):
        self.sha = "0" * 40
        with self.assertRaises(ValueError): self.execute()

    def test_worktree_mutation(self):
        with self.assertRaises(ValueError): self.execute("open('dirty','w').write('x')")
        receipts = list(self.evidence.glob("run-*/receipt.json"))
        self.assertEqual(json.loads(receipts[0].read_text())["status"], "BLOCKED")

    def test_evidence_inside_repo(self):
        self.evidence = self.repo / "logs"
        with self.assertRaises(ValueError): self.execute()

    def test_unknown_profile(self):
        with self.assertRaises(ValueError): runner.run(self.repo, self.sha, "arbitrary", self.evidence, min_free=0)

    def test_disk_guard(self):
        with self.assertRaises(ValueError): runner.run(self.repo, self.sha, "runner", self.evidence, min_free=10**30)


if __name__ == "__main__": unittest.main()
