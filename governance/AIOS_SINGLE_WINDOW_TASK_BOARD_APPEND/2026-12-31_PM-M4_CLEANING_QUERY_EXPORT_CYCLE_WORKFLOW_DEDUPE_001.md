# PM-M4-CLEANING-QUERY-EXPORT-CYCLE-WORKFLOW-DEDUPE-001 — remove duplicate pull_request workflow path

- Date: 2026-12-31
- Workstream: M4 — cleaning/query export-cycle dedicated workflow hygiene
- Status: REGISTERED / WORKFLOW DEDUPE FIX AUTHORIZED / NOT TESTED / NOT VERIFIED.
- Related PR: #463; prepared against exact head `9c54f300018383caf618451d82987d0c2fa658f8`.
- Parent task: `PM-M4-CLEANING-QUERY-EXPORT-CYCLE-FOLLOWUP-001`.
- Verified finding: `.github/workflows/p11-m4-cleaning-package-import-cycle.yml` currently lists `src/aios_core/query/__init__.py` twice, consecutively, under `on.pull_request.paths`. The same path occurs only once (in fact, it is absent) under `on.push.paths`. The repeated pull-request entry is redundant; this task removes exactly one duplicate occurrence.
- Exact implementation: delete only the second repeated line `- "src/aios_core/query/__init__.py"` from `pull_request.paths`. Retain the first occurrence. Do not add the path to `push.paths`; do not change any other trigger path, job, step, permission, runner, dependency install, pytest command, timeout, or workflow behavior.
- Scope rationale: the parent follow-up already authorized the same dedicated workflow for the query package initialization follow-up. This child task is a narrow workflow-only hygiene correction. No production or test code is changed, and this does not alter import semantics, source admission, lifecycle behavior, or account/device isolation.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append, and `.github/workflows/p11-m4-cleaning-package-import-cycle.yml`.
- Baseline delta: append this Task ID once to `task_id`, append one explanatory entry to `notes`, and add one `task_scopes` entry containing exactly the four paths above. Preserve every existing task ID, note, task-scope entry and value; do not change `pinned_sha`, `allowed_paths`, `secret_allowlist`, or any other baseline field.
- Task Board delta: append one section for this Task ID at EOF. Do not rewrite, reorder, or replace existing entries.
- Workflow diff: exactly one deleted line from `pull_request.paths`; zero additions and zero changes under `push.paths`; no other workflow changes.
- Acceptance: inspect the final workflow diff and verify exactly one deletion, no additions, no change to `push.paths`, and that `concurrency.group` plus `cancel-in-progress: true` remain intact. The dedicated workflow must be triggered for the final exact PR head by an applicable changed path and reach terminal SUCCESS before this task can be marked verified. Queued, skipped, cancelled, absent, disabled, in-progress, or prior-head success is NOT VERIFIED. A successful run does not establish M1–M7 overall acceptance.
- Fixture and security policy: workflow-only; no real user data, credentials, secrets, model/provider/network calls, paid services, or persistent fixture state. Do not reveal secret values; do not modify secret exceptions.
- Required trailer: `Authorized-Task: PM-M4-CLEANING-QUERY-EXPORT-CYCLE-WORKFLOW-DEDUPE-001` on the workflow implementation commit.
- Guardrails: PR #463 remains Open / Draft / unmerged. No main/base writes, force push, merge, PR body/metadata changes, public comments, reviewer requests, unrelated files, baseline existing-row edits, source-admission expansion, shared Claim reactivation, cloud state, cross-account experience/calibration sharing, or cross-device sharing.
