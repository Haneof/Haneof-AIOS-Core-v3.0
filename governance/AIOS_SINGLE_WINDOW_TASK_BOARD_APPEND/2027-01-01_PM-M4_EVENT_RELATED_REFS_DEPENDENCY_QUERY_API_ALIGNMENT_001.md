# PM-M4-EVENT-RELATED-REFS-DEPENDENCY-QUERY-API-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M4 — EventAnchor MERGED/SPLIT related-reference dependency closure
- Status: REGISTERED / TEST-ONLY QUERY API ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head failure evidence: `p11-event-related-refs-type-safety`, run `53117323631`, job `164484451258`. The sibling helper import succeeds; both MERGED and SPLIT parameterizations execute and reach dependency closure. Both fail at `tests/integration/test_v3_event_related_refs.py:93` with `AttributeError: 'SQLiteWorldStore' object has no attribute 'list_objects'`.
- Root cause: the test called a non-existent store query method. The current `SQLiteWorldStore` exposes `list_payloads(object_type=..., subject_id=...)`; `ObjectType.DEPENDENCY` is the declared dependency object type.
- Exact test-only patch:
  1. Extend the existing import to `from aios_core.contracts.enums import EventStatus, ObjectType`.
  2. Replace only the dependency enumeration expression with:
     ```python
     item
     for item in store.list_payloads(
         object_type=ObjectType.DEPENDENCY,
         subject_id="user_1",
     )
     ```
- Preserve the existing `dependent_ref` and `dependency_ref` filters, `assert len(related_dependencies) == 1`, all MERGED/SPLIT transition assertions, invalid-reference rejection, unchanged world revision, and exact owner scope.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append file, and `tests/integration/test_v3_event_related_refs.py` only.
- Workflow reuse: existing `.github/workflows/p11-event-related-refs-type-safety.yml` selects this target test and runs it directly. No workflow modification.
- Baseline append only: task_id 103→104, notes 77→78, task_scopes 61→62. Preserve every existing item and the original `pinned_sha`, `allowed_paths`, `protected_paths`, and one existing `secret_allowlist` exception.
- Acceptance: both MERGED/SPLIT cases complete every assertion successfully and the dedicated workflow reaches terminal SUCCESS on the final exact PR head. Until then NOT VERIFIED.
- Architecture / guardrails: synthetic local SQLite only; owner and device isolation remain unchanged; no cross-account/device/cloud sharing, no source-admission expansion, production changes, credentials, personal data, paid service, workflow changes, main/base write, merge, force push, PR body update, public comment, or reviewer request.
- Required trailer: `Authorized-Task: PM-M4-EVENT-RELATED-REFS-DEPENDENCY-QUERY-API-ALIGNMENT-001`.
