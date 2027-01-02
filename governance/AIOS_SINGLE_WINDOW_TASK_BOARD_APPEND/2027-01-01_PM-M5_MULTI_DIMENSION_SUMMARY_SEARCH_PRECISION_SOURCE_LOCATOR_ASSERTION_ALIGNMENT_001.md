# PM-M5-MULTI-DIMENSION-SUMMARY-SEARCH-PRECISION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M5 — multi-dimension Summary search precision / exact revision after restart
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463; prepared against exact head `42540aa80d65820cd20f7ac10bed1b3c7b6117e4`.
- Exact-head failure evidence: Exact-head workflow p11-m5-multi-dimension-summary-search-precision run 53124153584/job 164505926328 failed at tests/integration/test_v3_summary_multi_dimension_search_precision.py:133. The actual serialized SourceRef contains object_id=OBSERVATION_BY_DIMENSION[dimension], revision=1, and source_locator=None; the expected dictionary omitted only source_locator. The dedicated existing workflow's pull_request path filter includes this test file.
- Root cause: the serialized SourceRef includes its nullable `source_locator` field with value `None`; the test's exact expected dictionary listed the same `object_id` and `revision` but omitted that field. This is an expectation-shape mismatch, not a production behavior defect.
- Exact test-only change: add `"source_locator": None,` to the one expected dictionary in `tests/integration/test_v3_summary_multi_dimension_search_precision.py:133`. Keep the object ID and revision assertions, the exact list equality, and all other assertions unchanged.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append record, and `tests/integration/test_v3_summary_multi_dimension_search_precision.py` only. No production source, source admission, workflow, helper module, or unrelated test changes.
- Workflow reuse: existing `.github/workflows/p11-m5-multi-dimension-summary-search-precision.yml`; its existing `pull_request.paths` includes the target test file and runs the target pytest module. Do not edit or create a workflow.
- Baseline append only: task_id 105→106, notes 79→80, task_scopes 63→64. Append one task ID, one note and one scope mapping; preserve every existing entry and `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception.
- Acceptance: the target test and this dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head. Queued, skipped, cancelled, absent, failed, or in-progress remains NOT VERIFIED. This commit is NOT TESTED / NOT VERIFIED until that evidence exists and 二狗 independently checks it.
- Architecture / guardrails: synthetic/local test coverage only; device-local account data remains isolated, with no cross-account, cross-device, or cloud sharing. No source-admission expansion, credentials, personal data, paid services, main/base write, merge, force push, PR-body change, public comment, or reviewer request.
- Required trailer: `Authorized-Task: PM-M5-MULTI-DIMENSION-SUMMARY-SEARCH-PRECISION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001`
