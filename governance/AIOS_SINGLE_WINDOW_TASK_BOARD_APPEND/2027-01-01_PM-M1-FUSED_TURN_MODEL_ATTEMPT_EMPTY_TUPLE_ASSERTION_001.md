# PM-M1-FUSED-TURN-MODEL-ATTEMPT-EMPTY-TUPLE-ASSERTION-001

## Purpose
Correct a test expectation that compares an empty tuple-valued runtime field with a list. This is a test-only contract alignment, not a production behavior change.

## Evidence and exact change
- `TurnExecutionInspection.model_attempts` is tuple-valued and defaults to an empty tuple; `BackgroundModelAttemptStore.list_for_work()` also returns a tuple.
- In `tests/integration/test_v3_fused_turn_runtime.py`, change exactly four comparisons from `model_attempts == []` to `model_attempts == ()`: the pre-commit snapshot, interrupted snapshot, recovered result collection, and final snapshot.
- Preserve every other assertion, including `model_calls == []`, because the latter is a list recorder.
- No production source, recovery protocol, model invocation behavior, admission rule, or workflow is changed.

## Registration and scope
- Task Board and `governance/baseline.json` are appended first in the same atomic Git commit as the test-only implementation.
- Changed paths:
  - `governance/baseline.json`
  - `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
  - `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M1-FUSED_TURN_MODEL_ATTEMPT_EMPTY_TUPLE_ASSERTION_001.md`
  - `tests/integration/test_v3_fused_turn_runtime.py`
- Baseline append only: `task_id` 92→93, `notes` 66→67, `task_scopes` 50→51. No existing entry or protected policy field is changed.

## Verification
- Reuse `.github/workflows/fused-turn-runtime.yml`; it already includes the target integration file.
- Required evidence: the focused workflow and targeted test must pass on the final exact PR head, followed by independent verification.
- Status at registration: REGISTERED / IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED. No PASS claim is made by this registration.

## Guardrails
#463 stays Open·Draft and unmerged. No main write, merge, force push, PR metadata/comment/reviewer change, paid service, credential, personal data, source-admission expansion, Skill package, or P14 unrelated fix is included.

Authorized-Task: PM-M1-FUSED-TURN-MODEL-ATTEMPT-EMPTY-TUPLE-ASSERTION-001
