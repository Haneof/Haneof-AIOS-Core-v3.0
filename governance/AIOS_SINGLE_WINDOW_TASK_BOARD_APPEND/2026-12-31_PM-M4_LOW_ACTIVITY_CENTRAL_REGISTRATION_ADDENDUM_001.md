# PM-M4-LOW-ACTIVITY-CENTRAL-REGISTRATION-ADDENDUM-001

- Date: 2026-12-31
- Status: REGISTRATION ADDENDUM / APPEND WRITTEN FIRST / BASELINE AND TASK BOARD INDEXING FOLLOW IN THIS BATCH / IMPLEMENTATION AND ACCEPTANCE STATES PRESERVED
- Workstream: M4 — DimensionDefinition LOW_ACTIVITY lifecycle recovery, restart reconstruction, and linked M5 Summary maintenance.
- Related PR: #463
- Exact preparation head: 394c9a4a0c97d30b9ac8bb68d7a703f258035c15
- Purpose: centrally index the five pre-existing low-activity task records without rewriting their append files, changing their original scopes, or retroactively converting any prior CI result into acceptance.
- Architecture boundary: AIOS data stays on the local device; each account and each device remains independent. No cloud sharing, cross-account/device memory, shared experience, shared calibration, or cross-user package execution is authorized.

## Central-registration finding

At exact head 394c9a4a0c97d30b9ac8bb68d7a703f258035c15, all five task append files listed below exist, but none of their Task IDs appears in governance/baseline.json task_id, governance/baseline.json task_scopes, or governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md. The new addendum Task ID is also absent. This addendum is the single new central-registration record. The five existing append files are retained byte-for-byte and their original scopes remain unchanged.

## Existing task records and unchanged append blobs

1. `PM-M4-LOW-ACTIVITY-RECOVERY-LIFECYCLE-001`
   - Append: `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M4_LOW_ACTIVITY_RECOVERY_LIFECYCLE_001.md`
   - Existing append blob: `8b53a85b7ada8d0a679bd099ce88c459bb5d7ee7`
   - Scope: this append; `tests/integration/test_v3_dimension_low_activity_recovery_lifecycle.py`; `.github/workflows/p11-m4-dimension-low-activity-recovery-lifecycle.yml`.
   - Contract: synthetic Candidate → Trial → Active → LOW_ACTIVITY → Active transitions with immutable evidence-backed revisions, exact history/dependency closure, retained historical revisions, final current registry state and search projection. No production changes or inactivity-threshold policy.

2. `PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001`
   - Append: `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M4_LOW_ACTIVITY_REGRESSION_FIXTURE_AND_DEPENDENCY_CLOSURE_001.md`
   - Existing append blob: `470c45fd113f1b8b297f4e79cadb38717593c401`
   - Parent: `PM-M4-LOW-ACTIVITY-RECOVERY-LIFECYCLE-001`
   - Scope: this append and `tests/integration/test_v3_dimension_low_activity_recovery_lifecycle.py`.
   - Contract: make the parent regression self-contained and assert exact lifecycle EvidenceSet/Observation Dependency closure and transition timestamps. Existing fixture prerequisite findings belong to this test task; no production change.

3. `PM-M4-LOW-ACTIVITY-EXACT-HEAD-CI-TRIGGER-001`
   - Append: `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M4_LOW_ACTIVITY_EXACT_HEAD_CI_TRIGGER_001.md`
   - Existing append blob: `1789bc5bbd5fd612caa4340f3ae3ab90a80cb2e9`
   - Parents: `PM-M4-LOW-ACTIVITY-RECOVERY-LIFECYCLE-001` and `PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001`
   - Scope: this append and `.github/workflows/p11-m4-dimension-low-activity-recovery-exact-head.yml`.
   - Contract: independent focused exact-head trigger with no paths filter; preserve the existing lifecycle workflow and test scope.

4. `PM-M4-LOW-ACTIVITY-RESTART-RECOVERY-001`
   - Append: `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M4_LOW_ACTIVITY_RESTART_RECOVERY_001.md`
   - Existing append blob: `4aa01a824c7af9ff4ad5a354040da3402ae60bae`
   - Scope: this append; `tests/integration/test_v3_dimension_low_activity_restart_recovery.py`; `.github/workflows/p11-m4-dimension-low-activity-restart-recovery.yml`.
   - Contract: transition Active → LOW_ACTIVITY, reconstruct SQLite store/index/service, verify pinned historical evidence, transition the recovered revision to Active, reconstruct again, and verify final current registry/search state. No production or lifecycle policy changes.

5. `PM-M4-M5-LOW-ACTIVITY-SUMMARY-MAINTENANCE-001`
   - Append: `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M4_M5_LOW_ACTIVITY_SUMMARY_MAINTENANCE_001.md`
   - Existing append blob: `eea30040a430bf89abe55da11026d936a2c3547d`
   - Scope: this append; `tests/integration/test_v3_dimension_low_activity_summary_maintenance.py`; `.github/workflows/p11-m4-m5-low-activity-summary-maintenance.yml`.
   - Contract: prove existing M5 scheduler behavior while a dynamic dimension is LOW_ACTIVITY and its next due window after reactivation; no new cadence or inactivity-threshold semantics.

6. `PM-M4-LOW-ACTIVITY-CENTRAL-REGISTRATION-ADDENDUM-001` (this record)
   - Scope: `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; this append; `.github/workflows/p11-m4-dimension-low-activity-recovery-lifecycle.yml`; `.github/workflows/p11-m4-dimension-low-activity-restart-recovery.yml`.
   - Authorized action: append the five existing Task IDs and this addendum Task ID to baseline.task_id; append one explanatory note and one exact task_scopes entry per ID; append this central-registration record to the Task Board; add only the required governance paths to pull_request.paths and push.paths in the two named workflows.
   - No test, production, existing append, or exact-head workflow file changes are authorized.

## Exact-head CI evidence at preparation head

All four runs below identify exact head `394c9a4a0c97d30b9ac8bb68d7a703f258035c15`; the named jobs and test steps completed:

- `p11-m4-dimension-low-activity-recovery-lifecycle`: run `52956375045`, job `163958289315`, terminal SUCCESS; the named low-activity lifecycle pytest step succeeded.
- `p11-m4-dimension-low-activity-recovery-exact-head`: run `52956374347`, job `163958284662`, terminal SUCCESS; the focused exact-head pytest step succeeded.
- `p11-m4-dimension-low-activity-restart-recovery`: run `52956375102`, job `163958289597`, terminal SUCCESS; the named restart-recovery pytest step succeeded.
- `p11-m4-m5-low-activity-summary-maintenance`: run `52956376035`, job `163958292480`, terminal FAILURE. The named test ran and failed at `tests/integration/test_v3_dimension_low_activity_summary_maintenance.py:130` on exact equality of Summary `source_refs`: actual refs include `source_locator: None` and additional EvidenceSet refs absent from the expected list. This remains NOT VERIFIED. This central-registration batch does not alter that test or production semantics.

A successful focused workflow for the three M4 lifecycle/restart paths does not convert the M4/M5 Summary-maintenance failure into success, nor does central registration itself constitute acceptance. On the final post-registration head, the lifecycle, exact-head, restart, and M4/M5 Summary-maintenance workflows must all be re-evaluated; the last remains NOT VERIFIED until its own terminal SUCCESS.

## Workflow path-filter additions authorized

For each of the two workflows below, add exactly these three paths under both `pull_request.paths` and `push.paths`:

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M4_LOW_ACTIVITY_CENTRAL_REGISTRATION_ADDENDUM_001.md`

Workflows:
- `.github/workflows/p11-m4-dimension-low-activity-recovery-lifecycle.yml`
- `.github/workflows/p11-m4-dimension-low-activity-restart-recovery.yml`

Preserve all existing path filters, branch filters, jobs, test commands, permissions, Python version, timeout, concurrency group, and `cancel-in-progress: true`. Do not alter the independent exact-head workflow or the M4/M5 Summary-maintenance workflow; neither is part of the path-filter update authorized here.

## Baseline append-only contract

Append only the six Task IDs, six explanatory notes, and six task_scopes entries specified by this task. Preserve every pre-existing task ID, note, task scope, and unrelated baseline field exactly. In particular, do not change `pinned_sha`, `allowed_paths`, `protected_paths`, or `secret_allowlist`; preserve the existing secret exception verbatim. No existing baseline row may be removed, rewritten, reordered, or retroactively reclassified.

## Fixture, isolation, and safety boundary

Synthetic owner/dimension/Observation data only; fixed UTC timestamps and temporary local SQLite. No real user data, credentials, provider/network/model calls, paid services, or external storage. Local-device only; accounts and devices remain independent. No cloud or cross-account/device sharing, no shared experience/calibration, no cross-user shared package execution, and no source-admission expansion. Existing shared-isolation retirement remains RECONCILE_REQUIRED and is not executed. Do not alter Promise/EventAnchor semantics, M5 publication lease/replay semantics, historical cutoff policy, Merge/Split behavior, or existing lifecycle policy.

## Acceptance

Central registration is complete only after the new append, baseline append-only delta, Task Board entry, and both workflow path-filter updates are present on the same final PR head. Implementation and acceptance remain task-specific:

- The lifecycle and restart focused workflows must execute their named tests on the final exact PR head and reach terminal SUCCESS.
- The independent exact-head lifecycle workflow must execute its test on the final exact PR head and reach terminal SUCCESS.
- The M4/M5 Summary-maintenance workflow must execute its named test on the final exact PR head and reach terminal SUCCESS. Its current exact-head result is FAILURE and remains NOT VERIFIED.
- Queued, skipped, cancelled, absent, disabled, in-progress, and prior-head success are NOT VERIFIED.

Required trailer on commits for this addendum:
`Authorized-Task: PM-M4-LOW-ACTIVITY-CENTRAL-REGISTRATION-ADDENDUM-001`.

Guardrails: PR #463 remains Open·Draft·unmerged; no main/base writes, force push, PR body/metadata changes, public comments, reviewer requests, merge, production/test changes, baseline-field changes outside this append-only delta, credentials, or paid services.
