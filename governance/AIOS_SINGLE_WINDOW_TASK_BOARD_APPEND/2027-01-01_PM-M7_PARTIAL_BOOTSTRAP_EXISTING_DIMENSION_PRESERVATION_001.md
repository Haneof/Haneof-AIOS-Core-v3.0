# PM-M7-PARTIAL-BOOTSTRAP-EXISTING-DIMENSION-PRESERVATION-001

- Date: 2027-01-01
- Workstream: M7 / partial AI-Self bootstrap existing-dimension preservation
- Status: REGISTERED / TEST-ONLY / IMPLEMENTATION NOT VERIFIED
- Related PR: #463

## Root cause

`tests/cognition/test_ai_self.py::test_tracker_construction_repairs_a_partially_bootstrapped_ai_world` seeds an existing `dim:ai_promises_ledger` `DimensionDefinition` but omits `lifecycle`. The model default is `DimensionLifecycle.CANDIDATE`. Existing AI-Self bootstrap compatibility behavior promotes a built-in keyed Candidate to `ACTIVE` and increments its revision, so construction changes the seeded payload and the test's expected revision `1` observes revision `2`. This is a test-fixture lifecycle mismatch, not authorization to change production behavior.

## Exact scope

The only protected implementation path is `tests/cognition/test_ai_self.py`, and the only target is the named test above.

- Import `DimensionLifecycle` from `aios_core.contracts.enums`.
- Set the fixture's existing `only_promises` dimension to `lifecycle=DimensionLifecycle.ACTIVE`.
- Immediately after the seed commit, save `existing_promises = store.get_payload("dim:ai_promises_ledger")`.
- After `AISelfMindTracker(store=store)` construction, assert the stored payload is exactly equal to `existing_promises`; retain the `revision == 1` assertion and all existing Rapport/summary assertions.
- Do not change production files, other tests, CI workflows, source-admission behavior, lifecycle migration logic, or any additional path.

## Candidate compatibility policy (separate HOLD)

The existing built-in Candidate-to-Active compatibility migration remains unchanged. Any broader policy decision about whether/how Candidate dimensions should be promoted remains `RECONCILE_REQUIRED` and is not part of this task.

## Locality and isolation

Use only synthetic test data and the existing local SQLite fixture. Account-local AI Self state remains isolated; no cross-account or cross-device experience sharing, cloud persistence, migration, or source-admission expansion is authorized.

## Pre-change anchors

- Head: `ce4c36d1c849e2b1fa6df7ed0521477097d7722e`.
- `governance/baseline.json`: `344acd36d98509cd752ae3764f1a3b7953a3daf2`.
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`: `d46d787561145b82f23d86e044aa520c12dc9cf7`.
- `tests/cognition/test_ai_self.py`: `94cc7609b00b2d48157a2c28c667b92cd9995913`.
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/` target entry: absent before this registration.
- Existing workflow: `.github/workflows/dimension-summary.yml` (`a096530299c1aad8995ca73cd5b00b35306f1463`); it already includes the complete `tests/cognition/test_ai_self.py` file, so no workflow change is needed.

## Baseline delta

Append exactly one task ID, one task scope and one note: `task_id` 89→90, `notes` 63→64, `task_scopes` 47→48. Preserve every existing row and preserve `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist` byte-for-byte in value.

## Acceptance

The named test and existing `dimension-summary` workflow must execute against the final exact PR head and reach terminal SUCCESS. Queued, in-progress, skipped, failed, missing or non-exact-head evidence remains NOT VERIFIED. Registration and implementation do not constitute acceptance.

## Guardrails

#463 remains Open·Draft·unmerged. No main writes, merge, force push, PR body/metadata changes, public comments, unfamiliar reviewers, paid services, real credentials/personal data, baseline existing-row edits, `pinned_sha` changes, allowed/protected path changes, `secret_allowlist` changes, or source-admission expansion.

Authorized-Task: PM-M7-PARTIAL-BOOTSTRAP-EXISTING-DIMENSION-PRESERVATION-001
