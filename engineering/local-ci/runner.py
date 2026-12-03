"""Operator-invoked local validation. No remote job execution or deploy."""
import argparse
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def git(cwd, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def validate(repo, sha, manifest, evidence):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Full commit SHA required")
    repo = Path(repo).resolve(strict=True)
    manifest = Path(manifest).resolve(strict=True)
    evidence = Path(evidence).resolve()
    config = json.loads(manifest.read_text())
    steps = config["steps"]
    if not isinstance(steps, list) or not steps:
        raise ValueError("At least one step is required")
    for step in steps:
        argv = step["argv"]
        if not isinstance(argv, list) or not argv or not all(isinstance(v, str) and v for v in argv):
            raise ValueError("Nonempty argv array required")
        timeout = step.get("timeout", 300)
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ValueError("Timeout must be 1-3600 seconds")
    if git(repo, "rev-parse", sha + "^{commit}") != sha:
        raise ValueError("Commit mismatch")
    evidence.mkdir(parents=True, exist_ok=False)
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT") if k in os.environ}
    report = {"commit": sha, "started": datetime.now(timezone.utc).isoformat(),
              "status": "ERROR", "steps": []}
    try:
        with tempfile.TemporaryDirectory(prefix="localci-") as tmp:
            work = Path(tmp) / "checkout"
            subprocess.run(["git", "clone", "--no-local", "--no-checkout", "--", str(repo), str(work)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            git(work, "checkout", "--detach", sha)
            if git(work, "rev-parse", "HEAD") != sha:
                raise RuntimeError("Checkout mismatch")
            home = Path(tmp) / "home"
            home.mkdir()
            env.update(HOME=str(home), TMPDIR=tmp, CI="true")
            for i, step in enumerate(steps):
                log = evidence / f"step-{i}.log"
                result = {"index": i, "log": log.name, "status": "ERROR"}
                report["steps"].append(result)
                try:
                    with log.open("wb") as out:
                        p = subprocess.run(step["argv"], cwd=work, env=env, stdin=subprocess.DEVNULL,
                                           stdout=out, stderr=subprocess.STDOUT,
                                           timeout=step.get("timeout", 300), shell=False)
                    result.update(exit_code=p.returncode, status="PASS" if p.returncode == 0 else "FAIL")
                except subprocess.TimeoutExpired:
                    result["status"] = "TIMEOUT"
                except OSError as exc:
                    result["error_type"] = type(exc).__name__
                if result["status"] != "PASS":
                    report["status"] = result["status"]
                    break
            else:
                report["status"] = "PASS"
    except Exception as exc:
        report["error_type"] = type(exc).__name__
    finally:
        report["finished"] = datetime.now(timezone.utc).isoformat()
        (evidence / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("repo", "sha", "manifest", "evidence"):
        parser.add_argument("--" + arg, required=True)
    args = parser.parse_args()
    report = validate(args.repo, args.sha, args.manifest, args.evidence)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "PASS" else 1)
