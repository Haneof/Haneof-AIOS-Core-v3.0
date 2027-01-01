# PM-M7-FUSED-TURN-ACCOUNT-LOCAL-CALIBRATION-READ-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M7 / fused-turn account-local AI Self Calibration read alignment
- Status: REGISTERED / TEST-ONLY ASSERTION IMPLEMENTED / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Preparation head: `fc46019b0a650417ec090f1004761d9ab13dd5dd`

## Contract

The governing architecture is local-device only: each account and device remains independent, with no cloud, cross-account or cross-device sharing of experience or calibration. The fused-turn cross-account read regression must reflect that boundary.

In `tests/integration/test_v3_fused_turn_runtime.py::test_conflicting_user_evidence_stales_and_recalibrates_ai_self_across_users`, retain the existing assertion that User B cannot read User A's User Claim. Materialize `read_object_ids` from the User B `read_ai_world` result and assert that both `user_claim_id` and `calibration_id` are absent. Remove the contradictory expectation that User B can read User A's Calibration.

This is a test-only alignment. No production code, source-admission behavior, historical migration, sharing package, or runtime data path is changed.

## Exact scope (five paths)

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M7_FUSED_TURN_ACCOUNT_LOCAL_CALIBRATION_READ_ALIGNMENT_001.md`
- `tests/integration/test_v3_fused_turn_runtime.py`
- `.github/workflows/p11-m7-fused-turn-account-local-calibration-read-alignment.yml`

## Workflow

Add `.github/workflows/p11-m7-fused-turn-account-local-calibration-read-alignment.yml`. Its `push` and `pull_request` path filters contain only the five paths above; permissions are `contents: read`; concurrency uses `cancel-in-progress: true`; and the sole test command targets:

`tests/integration/test_v3_fused_turn_runtime.py::test_conflicting_user_evidence_stales_and_recalibrates_ai_self_across_users`

## Baseline and acceptance

Append one Task ID, one note and one task_scope only: baseline counts change from 93 / 67 / 51 to 94 / 68 / 52. Preserve all prior baseline values, including `pinned_sha`, `allowed_paths`, `protected_paths` and `secret_allowlist`.

The task remains NOT VERIFIED until the named test executes on the final exact PR head and the dedicated workflow reaches terminal SUCCESS. Queued, pending, skipped, failed, cancelled, absent, or stale-head evidence is not acceptance.

## Guardrails

PR #463 remains Open / Draft / unmerged. No main write, merge, force push, PR metadata/body update, public comment, reviewer request, production edit, source-admission expansion, real credentials or personal data, paid service, baseline-row rewrite, pin change, or secret exception change.

Authorized-Task: PM-M7-FUSED-TURN-ACCOUNT-LOCAL-CALIBRATION-READ-ALIGNMENT-001
