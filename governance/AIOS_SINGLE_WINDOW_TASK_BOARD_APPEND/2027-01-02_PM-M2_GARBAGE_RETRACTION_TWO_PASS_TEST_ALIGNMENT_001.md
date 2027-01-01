# PM-M2-GARBAGE-RETRACTION-TWO-PASS-TEST-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M2 — garbage review / durable second-pass retraction
- Status: REGISTERED / TEST-ONLY API AND FIXTURE ALIGNMENT / NOT TESTED / NOT VERIFIED
- Related PR: #463

## Exact-head failure evidence

- PR #463 head: `032d8d29a29c235e943ffe70f47ffce5950bf68a`.
- Workflow: `p16-convergence-gate`, run `53211478899`, job `164781097982` (`full-core-regression`, terminal FAILURE).
- `tests/cleaning/test_garbage_retraction.py:65` and `:92` invoke `GarbageRetractionService.retract(record_ref=...)`; both fail with `TypeError: unexpected keyword argument 'record_ref'`.
- `tests/integration/test_v3_garbage_review.py` has three `CrashAfterDurableRetraction` doubles around lines 245, 401 and 1156. None delegates `record_confirmation()`; current `GarbageReviewService.review_candidate()` calls that method at `src/aios_core/cleaning/pipeline.py:839`, so each fixture raises `AttributeError` before its intended post-retraction crash.
- Current production contract: `GarbageRetractionService.record_confirmation(candidate_ref=...)` persists the durable second-pass evidence (`pipeline.py:122`); `retract()` requires `claim_ref`, `record_refs`, `confirmation_ref` and `changed_at` (`pipeline.py:343-363`). `review_candidate()` creates confirmation evidence before calling retract (`pipeline.py:839-849`).

## Authorized correction

1. In `tests/cleaning/test_garbage_retraction.py`, route each standalone scenario through `GarbageReviewService.submit_candidate(claim_ref, record_refs, candidate_reason, submitted_at)`, followed by `review_candidate(candidate_ref, decision="confirm", reason, reviewed_at, reviewer_id)`. Replace the stale direct-return assertions with checks on the CONFIRMED candidate and its pinned revision-2 retraction reference.
2. In all three `CrashAfterDurableRetraction` doubles in `tests/integration/test_v3_garbage_review.py`, add `record_confirmation(**kwargs)` delegating directly to `self.inner.record_confirmation(**kwargs)`.
3. Keep each wrapper's `retract(**kwargs)` implementation unchanged: it must first call `self.inner.retract(**kwargs)` (the durable retraction), then raise the existing synthetic interruption. This preserves the crash point.

## Preserved regression guarantees

- Confirmed Claim retraction remains a forward-only revision 2.
- The original source Observation remains persisted; no physical deletion.
- `current_claim_ref()` resolves revision 2.
- A repeat `CognitionRevisionService.apply(mode="retract")` remains rejected.
- The integration crash paths still exercise durable retraction followed by process interruption, retain the `CONFIRMING` state and recover to `CONFIRMED` without reviewer replay or duplicate Claim revision.
- Existing pre/post projection visibility, exact owner scope, and negative assertions stay in place. No assertion is deleted or weakened.

## Exact scope — five files

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M2_GARBAGE_RETRACTION_TWO_PASS_TEST_ALIGNMENT_001.md`
- `tests/cleaning/test_garbage_retraction.py`
- `tests/integration/test_v3_garbage_review.py`

Baseline is append-only: task_id 123→124, notes 97→98, task_scopes 81→82. All prior rows and `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist` remain unchanged.

## Workflow and boundaries

- Reuse `.github/workflows/p16-convergence-gate.yml`; its existing PR path filter covers `tests/**` and runs `pytest -q`. No workflow change.
- No production code, cleaning admission, source-admission scope, owner isolation, or workflow changes.
- The separate `test_ai_self_garbage_review_confirmation_retracts_self_claim_not_user_observations` failure is explicitly outside this task.
- The historical production change associated with `PM-CLEANING-SECOND-PASS-DECISION-BINDING-001` is not retroactively registered, trailer-corrected, or otherwise repaired here.
- Synthetic fixtures only; no real credentials, personal data, cloud sharing, paid services, main/base writes, PR body changes, comments, reviewer requests, force push, or merge.
- All pre-existing HOLD / RECONCILE_REQUIRED items remain fail-closed.

Acceptance requires the focused tests and the exact-head P16 workflow to reach terminal SUCCESS, followed by 二狗 independent verification. Until then this task remains NOT TESTED / NOT VERIFIED.

Required trailer: `Authorized-Task: PM-M2-GARBAGE-RETRACTION-TWO-PASS-TEST-ALIGNMENT-001`.
