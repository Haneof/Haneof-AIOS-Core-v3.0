# PM-CI-WORKFLOW-CONCURRENCY-QUEUE-CONTROL-001

Status: registered / implementation bundled in the same single commit.

## Goal
Reduce superseded pull_request and push workflow backlog for PR #463 by giving each workflow a stable per-PR/ref concurrency group and enabling cancellation of superseded runs.

## Authorized scope
- Inspect all 109 workflow files under .github/workflows.
- Add or normalize only the top-level concurrency block for workflows triggered by pull_request and/or push.
- Required group: `\${{ github.workflow }}-\${{ github.event.pull_request.number || github.ref }}`.
- Required `cancel-in-progress: true`.
- Leave workflows without pull_request/push triggers unchanged.
- Keep this registration and every workflow edit in one commit.

## Explicit exclusions
Do not change workflow triggers, jobs, tests, permissions, baselines, pinned_sha, secret_allowlist, or unrelated content. Do not cancel or delete workflow runs unless a separately authorized supported action is available. No merge, public comment, paid service, or real credential.

## Acceptance
Verify the final commit contains exactly this registration plus the qualifying workflow-file concurrency-only diffs. Verify exact-head Actions state after the commit. No workflow test is declared PASS unless it actually executes and succeeds.

Authorized-Task: PM-CI-WORKFLOW-CONCURRENCY-QUEUE-CONTROL-001
