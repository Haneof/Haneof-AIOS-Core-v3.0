# PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M5 — independent per-dimension Summary scheduling and restart isolation
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- Related PR: #463; prepared against exact head `19cc29e0ebfd4959740a054f972771846adf5b0c`.
- Exact-head failure evidence: Exact-head dedicated workflow p11-m5-multi-dimension-summary-isolation-restart run 53128574190/job 164519667600 failed at tests/integration/test_v3_summary_multi_dimension_isolation_restart.py:138-141; the serialized SourceRef includes nullable source_locator=None, while the test expectation listed only object_id and revision.
- Root cause: the exact serialized `SourceRef` includes its nullable `source_locator` field with value `None`; the expected dictionary already listed the same observation object ID and revision but omitted that field. This is a test expectation-shape mismatch only.
- Exact test-only change: add only `"source_locator": None,` to the one expected dictionary in `tests/integration/test_v3_summary_multi_dimension_isolation_restart.py:138-141`. Preserve `object_id`, `revision`, exact list equality, and every other assertion, including same-owner per-dimension isolation, restart durability, summary status/time/subject/granularity, and handler-call coverage.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append record, and `tests/integration/test_v3_summary_multi_dimension_isolation_restart.py` only.
- Baseline append only: task_id 106→107, notes 80→81, task_scopes 64→65. Add one task ID, one note, and one scope mapping; preserve every prior entry and `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception.
- Workflow reuse: existing `.github/workflows/p11-m5-multi-dimension-summary-isolation-restart.yml`; its pull-request path filter includes the target test and runs the target pytest module. Do not edit or create a workflow.
- Acceptance: the target test and dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head. Queued, skipped, cancelled, absent, failed, or in-progress remains NOT VERIFIED. This change is NOT TESTED / NOT VERIFIED until that evidence exists and 二狗 independently checks it.
- Architecture / guardrails: synthetic/local test coverage only; each account and device remains fully isolated, with no cross-account, cross-device, or cloud sharing. No production code or source-admission expansion, no semantic change, credentials, personal data, paid services, main/base write, merge, force push, PR-body change, public comment, reviewer request, or unrelated HOLD work.
- Required trailer: `Authorized-Task: PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001`
