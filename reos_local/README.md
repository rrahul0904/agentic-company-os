# REOS local CI bridge — engineering checkpoint

Scope: owner-operated no-Docker local test runner, original public infrastructure code only. The private Reverse Engineering Implementation OS package, credentials, evidence logs and databases are not included. No changes to main, hosted workflow configuration, or production.

## macOS quick start
Use a separate checkout of the reviewed feature branch. Python 3.11+ and Git are required; Node is also required for the prototype profile. No background daemon or network endpoint is installed. Only run trusted, owner-reviewed revisions: tests are executable code, not sandboxed.

```sh
mkdir -p "$HOME/Developer"
cd "$HOME/Developer"
git clone --branch feature/reos-local-runner --single-branch https://github.com/rrahul0904/agentic-company-os.git reos-runner
cd reos-runner
git log -1 --oneline
git status --short
python3 reos_local/runner.py --repo "$PWD" --sha "$(git rev-parse HEAD)" --profile runner --evidence "$HOME/Library/Application Support/REOS/evidence" --trusted-revision
python3 reos_local/runner.py --repo "$PWD" --sha "$(git rev-parse HEAD)" --profile prototype --evidence "$HOME/Library/Application Support/REOS/evidence" --trusted-revision
```

Read the printed receipt.json and review logs for sensitive data before sharing. PASS_LOCAL_CI is not independent QA or production acceptance. A blocked run may leave a receipt; interruption may leave RUNNING state. Do not upload logs or local private state to the public repository.

## Current milestone status
- v2.4: Git revision checks and local evidence receipts; authenticated checkpoint import and multi-machine coordination pending.
- v2.5: owner-invoked command execution only; durable dispatch, Codex adapter, lease recovery and host authorization pending.
- v2.6: local failure and timeout receipts; independent review and repair dispatch pending.
- v2.7: two fixed local CI profiles, minimum free disk guard, per-evidence-directory lock, SHA/clean-tree checks, exit codes and SHA-256 log digests. Local Mac and actual repository tests still require execution. Hosted CI intentionally skipped for these commits; preview deployment is not authorized by this README.
- v2.8–3.0: portfolio dashboard, AITMPL/CodeTrace/AgentCI benchmarks and independent certification pending.

## Security limitations
Trusted code can access the filesystem and network as the local user, spawn descendants and consume resources. The lock is not global or distributed, and the timeout is not a process-tree sandbox. Ignored files and external dependencies can affect reproducibility. The disk check is a preflight, not a runtime quota. Receipt hashes detect changes against an independently retained digest but are not signatures. No arbitrary remote task commands, automatic Git writes or deployments. Do not run unreviewed branches or third-party code on a credential-bearing machine.

Next: run both profiles on the Mac, verify browser preflight separately, design authenticated handoff/worker transport, then integrate private plugin with the public bridge without publishing private code.
