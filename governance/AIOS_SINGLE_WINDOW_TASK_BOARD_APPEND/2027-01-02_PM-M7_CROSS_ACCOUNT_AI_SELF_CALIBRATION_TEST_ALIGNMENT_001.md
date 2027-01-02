# PM-M7-CROSS-ACCOUNT-AI-SELF-CALIBRATION-TEST-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M7 / account-local AI Self calibration isolation
- Status: REGISTERED / TEST-ONLY ALIGNMENT IMPLEMENTED / NOT TESTED / NOT VERIFIED
- Related PR: #463

## Exact-head failure

- Head: `c88f70b4ef4d64207590b5b26f80759e709c1326`
- Existing workflow: `.github/workflows/core-background-trusted-return-recovery-001.yml`
- Run/job: `53240181756` / `164873392603`
- Failing test: `tests/unit/test_memory_cross_user_conflict_evidence_lifecycle.py::test_user_claim_conflict_stales_shared_ai_self_calibration_then_rereads_by_subject`
- Failing line: 282; the test expected User B's current view to contain User A's AI-self calibration.

## Root cause and contract

The test's final visibility expectation was inherited from a shared-calibration model. Current `AIWorldCognitionService._view_from_payload` fails closed for AI-self Claims unless persisted `metadata.ai_self_owner_id` exactly matches the requesting `user_id`. User A's recalibrated Claim is correctly invisible to User B. This is required by the user's 2026-12-30 architecture decision: all information is local to a device, accounts are fully independent, and calibration or experience must not cross account or device boundaries.

This is a test-only contract alignment. It does not change production code, owner markers, admission rules, evidence admission, trust classes, or allowed subjects.

## Exact scope (four paths)

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_CROSS_ACCOUNT_AI_SELF_CALIBRATION_TEST_ALIGNMENT_001.md`
- `tests/unit/test_memory_cross_user_conflict_evidence_lifecycle.py`

The existing `PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001` keeps its original nine-path scope. This unit test was absent from every existing baseline task scope; no existing task scope is broadened.

## Required regression

- Rename the stale test to express account-local calibration isolation.
- Preserve User A's claim revision, counter EvidenceSet, stale-review lifecycle, explicit recalibration, and positive visibility of A's calibration to A.
- Preserve the positive visibility of User B's own private claim and the negative visibility of A's private claim to B.
- Replace only the four legacy assertions expecting A's shared calibration to appear in B's view with an assertion that A's calibration is absent and positive checks that B's own claim retains subject `user_B`, revision 1, and its exact detailed-preference statement.
- No assertion is removed or weakened. No production or source-admission behavior is touched.

## CI and acceptance

The existing `core-background-trusted-return-recovery-001.yml` watches `tests/**` and runs full repository pytest; it will be triggered by this test path without a workflow edit. Acceptance requires that exact-head `formal-core-gate` full pytest reach terminal SUCCESS, followed by 二狗's independent verification. Any nonterminal, skipped, cancelled, missing, or failed run remains NOT VERIFIED.

## Baseline append and guardrails

- Append only this task ID, one note, and this exact four-path scope; expected baseline count 129 task IDs / 103 notes / 87 task scopes.
- Preserve all historical baseline entries and exact values of `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- #463 remains Open·Draft·unmerged. No base/main writes, force push, merge, PR body/metadata changes, public comments, unfamiliar reviewers, real credentials, personal data, paid services, or source-admission expansion.

Authorized-Task: PM-M7-CROSS-ACCOUNT-AI-SELF-CALIBRATION-TEST-ALIGNMENT-001
