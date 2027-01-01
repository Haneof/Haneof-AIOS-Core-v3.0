# PM-M5-MULTI-OWNER-BUDGET-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M5 — multi-owner Summary scheduler budget / nullable SourceRef locator assertion alignment
- Status: REGISTERED / IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- Related PR: #463; parent `848f6dd53b2a99e7ed4b30d12322aded555ee2e2`.
- Exact-head failure evidence: workflow `p11-m5-summary-multi-owner-budget-fairness`, run `53102028673`, job `164436936352`; target `tests/integration/test_v3_summary_multi_owner_budget_fairness.py` failed at line 134. Actual durable `payload["source_refs"]` contains `{"object_id": ..., "revision": 1, "source_locator": None}`; expected dictionary omitted the optional null key.
- Root cause: `SourceRef.source_locator: str | None = None` is the declared model contract, and SQLite persistence retains model defaults with `model_dump(mode="python", round_trip=True)`. This is a test expectation mismatch, not a production/source-admission defect.
- Exact implementation: in the one expected source-reference dictionary in `tests/integration/test_v3_summary_multi_owner_budget_fairness.py`, add only `"source_locator": None` alongside the existing object_id and revision.
- Preserved assertions: owner/year identity, six expected owner/year pairs, Summary revision and CURRENT status, exact year-window boundaries, round-robin publication sets, handler-call count, commit/skip counts, truncation flags and no-failure assertions remain unchanged. The source-ref assertion remains exact and becomes schema-complete.
- Exact four-path scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append file, and `tests/integration/test_v3_summary_multi_owner_budget_fairness.py` only.
- Explicit exclusions: no production, SourceRef, SQLite serialization, source admission, workflow, helper, or other test changes; no assertion deletion/relaxation; no cloud, cross-account/device sharing, credentials, personal data, paid services, main/base write, PR metadata/body change, public comment, reviewer request, merge or force push.
- Central registration: append one task_id, one note and one task_scopes mapping; append one Task Board section. Baseline expected 100/74/58 → 101/75/59, with all existing records and protected values unchanged.
- Acceptance: run the target test and require the dedicated workflow `p11-m5-summary-multi-owner-budget-fairness` to reach terminal SUCCESS on the final exact PR head. Queued, skipped, cancelled, absent, in-progress or prior-head success remains NOT VERIFIED.
- Required trailer: `Authorized-Task: PM-M5-MULTI-OWNER-BUDGET-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001`
