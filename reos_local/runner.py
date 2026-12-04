"""Owner-operated local CI for trusted revisions; not a sandbox or remote worker."""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

PROFILES = {
    "prototype": [("prototype-tests", ("python3", "-m", "unittest", "discover", "-s", "prototype/tests", "-v")),
                  ("selfcheck", ("node", "scripts/selfcheck.mjs"))],
    "runner": [("runner-tests", ("python3", "-m", "unittest", "discover", "-s", "reos_local/tests", "-v"))],
}


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, timeout=20).strip()


def check_revision(repo, sha):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Full lowercase commit SHA required")
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("Use repository root")
    if git(repo, "rev-parse", "HEAD") != sha or git(repo, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Expected SHA and clean worktree required")


def run(repo, sha, profile, evidence, timeout=180, min_free=3*1024**3):
    repo, evidence = Path(repo).resolve(), Path(evidence).resolve()
    if evidence == repo or repo in evidence.parents:
        raise ValueError("Evidence directory must be outside repository")
    if profile not in PROFILES or not 1 <= timeout <= 900:
        raise ValueError("Invalid profile or timeout")
    evidence.mkdir(parents=True, exist_ok=True, mode=0o700)
    if shutil.disk_usage(evidence).free < min_free or shutil.disk_usage(repo).free < min_free:
        raise ValueError("Insufficient disk space")
    with (evidence / ".runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_revision(repo, sha)
        directory = Path(tempfile.mkdtemp(prefix="run-", dir=evidence))
        report = {"schema": 1, "sha": sha, "profile": profile, "status": "RUNNING", "steps": [],
                  "started": dt.datetime.now(dt.timezone.utc).isoformat(), "independent_acceptance": False}
        def save():
            tmp = directory / "receipt.tmp"
            tmp.write_text(json.dumps(report, indent=2) + "\n")
            tmp.replace(directory / "receipt.json")
        save()
        try:
            for name, argv in PROFILES[profile]:
                start = time.monotonic()
                log = directory / (name + ".log")
                with log.open("wb") as out:
                    try:
                        result = subprocess.run(argv, cwd=repo, stdout=out, stderr=subprocess.STDOUT,
                                                timeout=timeout, check=False, env={"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"})
                        code = result.returncode
                    except subprocess.TimeoutExpired:
                        code = 124
                    except OSError:
                        code = 127
                with log.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                report["steps"].append({"name": name, "argv": list(argv), "exit_code": code,
                    "seconds": round(time.monotonic()-start, 3), "log": log.name,
                    "sha256": digest})
                save()
                if code != 0:
                    report["status"] = "FAIL"
                    break
            else:
                check_revision(repo, sha)
                report["status"] = "PASS_LOCAL_CI"
        except BaseException:
            report["status"] = "BLOCKED"
            raise
        finally:
            report["finished"] = dt.datetime.now(dt.timezone.utc).isoformat()
            save()
        return directory / "receipt.json", report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--profile", choices=PROFILES, required=True)
    p.add_argument("--evidence", required=True)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--trusted-revision", action="store_true", help="Confirm owner-reviewed code; NOT a sandbox")
    a = p.parse_args()
    if not a.trusted_revision:
        p.error("Owner must review and authorize exact revision")
    try:
        receipt, report = run(a.repo, a.sha, a.profile, a.evidence, a.timeout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("BLOCKED:", exc, file=sys.stderr)
        return 2
    print(receipt, report["status"])
    return 0 if report["status"] == "PASS_LOCAL_CI" else 1


if __name__ == "__main__":
    sys.exit(main())
