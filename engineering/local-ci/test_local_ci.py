"""Regression tests using disposable Git repositories; never contact GitHub."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from local_queue import Queue
from runner import validate


class LocalCI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        (self.repo / "value").write_text("committed")
        self.git("add", "value")
        self.git("commit", "-qm", "fixture")
        self.sha = self.git("rev-parse", "HEAD")
        self.manifest = root / "manifest.json"
        self.out = root / "out"
        self.q = Queue(root / "state")
        self.step("from pathlib import Path; assert Path('value').read_text() == 'committed'")
        self.q.register("sample", self.repo, self.manifest)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def step(self, code, timeout=5):
        self.manifest.write_text(json.dumps({"steps":[{"argv":[sys.executable,"-c",code],"timeout":timeout}]}))

    def test_committed_not_dirty(self):
        (self.repo / "value").write_text("dirty")
        self.assertEqual(validate(self.repo,self.sha,self.manifest,self.out)["status"],"PASS")
        self.assertEqual((self.repo / "value").read_text(),"dirty")

    def test_failure(self):
        self.step("raise SystemExit(7)")
        r = validate(self.repo,self.sha,self.manifest,self.out)
        self.assertEqual((r["status"],r["steps"][0]["exit_code"]),("FAIL",7))

    def test_timeout(self):
        self.step("import time; time.sleep(10)",1)
        self.assertEqual(validate(self.repo,self.sha,self.manifest,self.out)["status"],"TIMEOUT")

    def test_invalid_sha(self):
        with self.assertRaises(ValueError):
            self.q.enqueue("sample","HEAD")

    def test_queue_persistence(self):
        j = self.q.enqueue("sample",self.sha)
        q = Queue(self.q.root)
        self.assertEqual(q.jobs()[0]["status"],"QUEUED")
        r = q.run_next()
        self.assertEqual((r["id"],r["status"],r["commit"]),(j,"PASS",self.sha))
        self.assertEqual(q.jobs()[0]["status"],"PASS")
        self.assertTrue((q.root/"evidence"/j/"report.json").is_file())
        self.assertIsNone(q.run_next())

    def test_manifest_change_blocks(self):
        self.q.enqueue("sample",self.sha)
        self.step("raise SystemExit(7)")
        self.assertEqual(self.q.run_next()["status"],"BLOCKED")

    def test_recovery_not_retry(self):
        self.q.enqueue("sample",self.sha)
        with self.q.connect() as c:
            c.execute("UPDATE jobs SET status='RUNNING'")
        with self.assertRaises(RuntimeError):
            self.q.run_next()
        self.assertEqual(self.q.recover(),1)
        self.assertEqual(self.q.jobs()[0]["status"],"INTERRUPTED")
        self.assertIsNone(self.q.run_next())

    def test_lock_exclusion(self):
        with self.q.worker_lock():
            with self.assertRaises(BlockingIOError):
                self.q.run_next()

    def test_duplicate_evidence(self):
        validate(self.repo,self.sha,self.manifest,self.out)
        with self.assertRaises(FileExistsError):
            validate(self.repo,self.sha,self.manifest,self.out)

    def test_missing_tool(self):
        self.manifest.write_text(json.dumps({"steps":[{"argv":["/nonexistent-localci-executable"]}]}))
        self.assertEqual(validate(self.repo,self.sha,self.manifest,self.out)["status"],"ERROR")


if __name__ == "__main__":
    unittest.main()
