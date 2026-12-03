# Local CI/CD Engineering OS — checkpoint 01

Independent module; does not change the existing application or hosted workflows.
Python 3.10+ and Git required; project-specific tools must already be installed.

## Run (operator-reviewed code only)

From the repository root, after checking out this feature branch:

```sh
python3 engineering/local-ci/runner.py --repo . --sha "$(git rev-parse HEAD)" --manifest engineering/local-ci/example.json --evidence "$(mktemp -d)/run"
```

The example reproduces the existing Python tests and Node self-check. The runner
clones the committed source into a temporary checkout, validates the exact SHA,
runs an operator-selected manifest without a shell, stops on first failure, and
writes JSON evidence and per-step logs to a new directory. Missing executables
and timeouts fail closed. No automatic deployment, fallback, or remote execution.

## Security boundary

This is not a sandbox. Run only reviewed, trusted commits and manifests, ideally
under a dedicated OS account or isolated VM. Child programs can access resources
allowed to that OS user; environment filtering is not isolation. Git may use
local configuration. Logs can contain sensitive output. Do not commit reports,
credentials, machine paths or repository inventories to this public repository.
Timeout handling for descendant processes and disk/log quotas are not yet implemented.

## Collaboration contract

Codex uses the CLI locally. ChatGPT can submit a structured GitHub issue containing
only repository identifier, exact commit SHA and predefined pipeline ID. An
operator must approve and resolve these against a local allowlist; issue text
must never be executed as commands. The actual polling, authorization, queue,
report publication and commit status bridge are not implemented in this checkpoint.

## Next acceptance gates

- Execute unit and integration tests in Linux and macOS; verify real failure,
  timeout, missing tool, invalid SHA, clean checkout and duplicate evidence paths.
- Build SQLite durable queue, local registry, process-tree cleanup, quotas.
- Implement authenticated outbound GitHub issue polling and exact-SHA statuses.
- Pilot one trusted repository without hosted CI fallback; preserve required gates.
- Configure manual release approval and Vercel preview verification.
- Audit current hosted workflow runs and replace triggers only after pilot acceptance.

Existing CI remains unchanged. The initial feature commit uses [skip ci] to avoid
intentionally starting the existing push/PR workflow; verify actual run history.
No production readiness or test pass is asserted by this checkpoint.
