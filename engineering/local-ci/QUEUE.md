# Checkpoint 02 — durable local queue

Run from the repository root on macOS/Linux with Python 3.10+ and Git.
No additional dependency installs or GitHub-hosted runners are needed for the
module regression tests.

```sh
python3 -m unittest discover -s engineering/local-ci -p 'test_*.py' -v
python3 engineering/local-ci/local_queue.py register company-os . engineering/local-ci/example.json
python3 engineering/local-ci/local_queue.py enqueue company-os "$(git rev-parse HEAD)" --approve-reviewed-code
python3 engineering/local-ci/local_queue.py run-next
python3 engineering/local-ci/local_queue.py jobs
```

Use a different --state directory for testing. The default state directory is
private and stores SQLite jobs, logs and evidence. Register once per project.
Each job pins the local repository path, commit and SHA-256 of the approved
manifest. A changed manifest blocks execution; approve a new job instead.
Only one worker can run at a time. A crashed worker leaves RUNNING state;
inspect processes and evidence before invoking recover (marks INTERRUPTED,
never reruns). GitHub issue requests are not automatically consumed.

Do not use on untrusted code. This is not a sandbox. The approval flag is an
operator acknowledgement, not cryptographic authorization. A reviewed command
can still access resources available to the OS user. Descendant process
termination and disk quotas remain open. No remote publication, deployments,
hosted fallback or automatic retries. Never publish raw logs in this public repo.
The worker is manually invoked; it is not yet a daemon.

The ten fixture tests cover clean commit execution, failure, timeout, invalid
SHA, durable queue, changed manifest, interrupted recovery, concurrent worker
exclusion, duplicate evidence, and missing tools. Test execution evidence must
be recorded separately; this document does not claim they passed.
