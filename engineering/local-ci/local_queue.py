"""Local operator-approved job queue. No network listener or hosted fallback."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import uuid
from pathlib import Path
from contextlib import contextmanager
from runner import validate, git

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
SHA = re.compile(r"[0-9a-f]{40}")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Queue:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.stat().st_mode & 0o077:
            raise ValueError("State directory must be private (chmod 700)")
        self.db = self.root / "queue.sqlite3"
        with self.connect() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS projects(
                    name TEXT PRIMARY KEY, repo TEXT NOT NULL, manifest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, sha TEXT NOT NULL,
                    repo TEXT NOT NULL, manifest TEXT NOT NULL, digest TEXT NOT NULL,
                    status TEXT NOT NULL, report TEXT,
                    created TEXT DEFAULT CURRENT_TIMESTAMP);
            """)

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.db, timeout=15)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def register(self, name, repo, manifest):
        if not NAME.fullmatch(name):
            raise ValueError("Invalid project name")
        repo = Path(repo).resolve(strict=True)
        manifest = Path(manifest).resolve(strict=True)
        if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
            raise ValueError("Use repository root")
        if not manifest.is_file():
            raise ValueError("Manifest must be a file")
        with self.connect() as c:
            c.execute("INSERT INTO projects VALUES (?,?,?)", (name, str(repo), str(manifest)))

    def enqueue(self, name, sha):
        if not SHA.fullmatch(sha):
            raise ValueError("Full commit SHA required")
        with self.connect() as c:
            p = c.execute("SELECT * FROM projects WHERE name=?", (name,)).fetchone()
            if p is None:
                raise ValueError("Project not registered")
            if git(p["repo"], "rev-parse", sha + "^{commit}") != sha:
                raise ValueError("Commit mismatch")
            job = uuid.uuid4().hex
            c.execute("INSERT INTO jobs(id,project,sha,repo,manifest,digest,status) VALUES (?,?,?,?,?,?,'QUEUED')",
                      (job, name, sha, p["repo"], p["manifest"], digest(p["manifest"])))
        return job

    @contextmanager
    def worker_lock(self):
        with (self.root / "worker.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def recover(self):
        with self.worker_lock(), self.connect() as c:
            return c.execute("UPDATE jobs SET status='INTERRUPTED' WHERE status='RUNNING'").rowcount

    def run_next(self):
        with self.worker_lock():
            with self.connect() as c:
                if c.execute("SELECT 1 FROM jobs WHERE status='RUNNING'").fetchone():
                    raise RuntimeError("Interrupted job: inspect and explicitly recover first")
                j = c.execute("SELECT * FROM jobs WHERE status='QUEUED' ORDER BY rowid LIMIT 1").fetchone()
                if j is None:
                    return None
                c.execute("UPDATE jobs SET status='RUNNING' WHERE id=?", (j["id"],))
            out = self.root / "evidence" / j["id"]
            report = {"commit": j["sha"], "status": "ERROR"}
            try:
                raw = Path(j["manifest"]).read_bytes()
                if hashlib.sha256(raw).hexdigest() != j["digest"]:
                    report.update(status="BLOCKED", reason="manifest changed after approval")
                else:
                    snapshot = self.root / (j["id"] + ".json")
                    try:
                        with snapshot.open("xb") as f:
                            f.write(raw)
                        report = validate(j["repo"], j["sha"], snapshot, out)
                    finally:
                        snapshot.unlink(missing_ok=True)
            except Exception as exc:
                report["error_type"] = type(exc).__name__
            with self.connect() as c:
                c.execute("UPDATE jobs SET status=?, report=? WHERE id=?",
                          (report["status"], json.dumps(report), j["id"]))
            return {"id": j["id"], **report}

    def jobs(self):
        with self.connect() as c:
            return [dict(row) for row in c.execute(
                "SELECT id,project,sha,digest,status,created,report FROM jobs ORDER BY rowid DESC")]


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", default="~/.local/share/localci")
    sub = p.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register")
    for arg in ("name", "repo", "manifest"):
        reg.add_argument(arg)
    en = sub.add_parser("enqueue")
    en.add_argument("name")
    en.add_argument("sha")
    en.add_argument("--approve-reviewed-code", action="store_true", required=True)
    sub.add_parser("run-next")
    sub.add_parser("jobs")
    sub.add_parser("recover")
    a = p.parse_args()
    q = Queue(a.state)
    if a.command == "register":
        q.register(a.name, a.repo, a.manifest)
        result = {"registered": a.name}
    elif a.command == "enqueue":
        result = {"queued": q.enqueue(a.name, a.sha)}
    elif a.command == "run-next":
        result = q.run_next()
    elif a.command == "recover":
        result = {"interrupted": q.recover()}
    else:
        result = q.jobs()
    print(json.dumps(result, indent=2))
    return 1 if a.command == "run-next" and result and result["status"] != "PASS" else 0


if __name__ == "__main__":
    raise SystemExit(main())
