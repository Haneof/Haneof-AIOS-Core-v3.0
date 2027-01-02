# PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-HELPER-IMPORT-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M4 — Summary Event participant provenance closure
- Status: REGISTERED / TEST-ONLY IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Implementation parent: `d73406bb007b19dfbf628b6af01f5f4ac395e80a`
- Failure evidence: exact-head workflow `p11-summary-event-participant-closure`, run `53085643791`, job `164385246675`, terminal failure during collection at `tests/integration/test_v3_summary_event_participant_closure.py:15`; pytest reported `ModuleNotFoundError: No module named 'tests'` and exited with code 2. The test function did not execute.

## Root cause

The target test imported helper functions through `tests.integration.test_v3_dimension_summary`, but the repository has no `tests/__init__.py` or `tests/integration/__init__.py`. The sibling helper module `tests/integration/test_v3_dimension_summary.py` exists and defines both `_commit_read_admission_observation` and `_commit_read_admission_summary`. The package-qualified import therefore fails during collection in the workflow's direct pytest invocation.

## Exact implementation

In `tests/integration/test_v3_summary_event_participant_closure.py` only, change the import prefix on line 15 from:

```python
from tests.integration.test_v3_dimension_summary import (
```

to:

```python
from test_v3_dimension_summary import (
```

Retain `DAY`, both helper names, their ordering, all setup, and every existing assertion. No helper module edit and no production-code edit.

## Exact scope

- `governance/baseline.json`: append one Task ID, one note, and one task_scope.
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`: append this task registration.
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_SUMMARY_EVENT_PARTICIPANT_CLOSURE_HELPER_IMPORT_ALIGNMENT_001.md`: create this task record.
- `tests/integration/test_v3_summary_event_participant_closure.py`: one import-prefix correction.

No production code, helper source, source admission, workflow, or other test changes.

## Workflow reuse

Reuse `.github/workflows/p11-summary-event-participant-closure.yml` (existing blob `db138c7abd69edb9717613361ea6d96a1a32c2c8`). Its existing pull_request path filter already includes `tests/integration/test_v3_summary_event_participant_closure.py`; no workflow edit or new workflow is needed.

## Baseline invariants

Append counts: task_id 96→97, notes 70→71, task_scopes 54→55. Preserve every prior array item and task_scope, `pinned_sha`, `allowed_paths`, `protected_paths`, `secret_scan_paths`, `require_trailer`, and the existing single `secret_allowlist` exception. Only append the three new registrations; punctuation needed to make JSON append syntax valid does not alter old values.

## Acceptance

This commit only registers and implements the test-only correction. It remains NOT TESTED / NOT VERIFIED until the target test executes and the reused workflow reaches terminal SUCCESS on the final exact PR head. Queued, skipped, cancelled, absent, in-progress, or failed checks remain NOT VERIFIED. M1–M7 acceptance remains PARTIAL; no capability is marked PASS by this commit.

## Architecture and guardrails

Synthetic local test only. Device and account data remain isolated; no cloud/cross-account/device sharing, source-admission expansion, real credentials, personal data, paid service, main/base write, merge, force push, PR body change, public comment, or reviewer request. Keep PR #463 Open / Draft / unmerged.

Required trailer: `Authorized-Task: PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-HELPER-IMPORT-ALIGNMENT-001`.
