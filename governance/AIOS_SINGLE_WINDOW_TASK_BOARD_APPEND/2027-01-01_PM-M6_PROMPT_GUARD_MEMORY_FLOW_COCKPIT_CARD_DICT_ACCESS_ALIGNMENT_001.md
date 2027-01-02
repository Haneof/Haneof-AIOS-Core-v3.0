# PM-M6-PROMPT-GUARD-MEMORY-FLOW-COCKPIT-CARD-DICT-ACCESS-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M6 — prompt-time memory recall validation / cockpit guard rejection
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head evidence: PR #463 head `27498dbef80d9ce7e33b8e233cfb8ee43de35a61`; `tests/integration/test_v3_prompt_guard_memory_flow.py:71` currently uses `card.object_id` in the `memory_cards` set comprehension.
- Root cause: the prompt-guard test accesses the cockpit memory-card item as an object attribute, while the cockpit payload is consumed as a dictionary record. The assertion must use the dictionary key.
- Exact change: replace only `card.object_id` with `card["object_id"]` at line 71. Keep all guard-rejection assertions for object_id, revision, and reason unchanged. Preserve the concurrent-revision injection and final store revision/value checks.
- Preservation: no production code, source admission, prompt assembly, runtime behavior, retrieval logic, workflow, helper, or unrelated test changed.
- Scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append record, and `tests/integration/test_v3_prompt_guard_memory_flow.py` only.
- Baseline append: task_id 112→113, notes 86→87, task_scopes 70→71. Existing entries and protected policy values remain unchanged.
- Workflow: reuse existing exact-head CI; no workflow file modification or new workflow.
- Acceptance: the target test must execute and exact-head CI must reach terminal SUCCESS, followed by independent verification by 二狗. Until then NOT TESTED / NOT VERIFIED.
- Guardrails: synthetic local data only; preserve account/device isolation and no source-admission expansion; no credentials, personal data, paid service, main/base write, merge, force push, PR metadata/body edit, public comment, reviewer request, or unrelated HOLD change.
- Required commit trailer: `Authorized-Task: PM-M6-PROMPT-GUARD-MEMORY-FLOW-COCKPIT-CARD-DICT-ACCESS-ALIGNMENT-001`.


## 2027-01-02 follow-up diagnostic and acceptance

Status: REGISTERED (existing task ID; no duplicate baseline registration) / IMPLEMENTED / NOT TESTED / NOT VERIFIED.

Preparation head: `4422128fe2c27ef303cee4c18950cdaf3744ae33`. The exact-head test failure was in the final-model assertion that prohibited the seeded object_id entirely. That expectation is invalid across the runtime's stability retry: revision 1 is first checked and correctly rejected as `superseded_revision`; the unstable context is discarded when the World revision fence detects the concurrent write; after index catch-up the stable context may admit the same object_id at current revision 2. The initial bundle's audit-only guard_rejections entry is not expected to survive into the final bundle.

Test-only change in `tests/integration/test_v3_prompt_guard_memory_flow.py`:
- Capture exact prompt-guard results for this object at each revision.
- Assert revision 1 is rejected (`ok=False`, `reason=superseded_revision`).
- Assert revision 2 is accepted (`ok=True`, `reason=ok`) and the final model cockpit contains exactly that object_id at revision 2 with the corrected excerpt.
- Assert the final cockpit contains no old revision-1 text anywhere.
- Retain final SQLite revision 2 and exact corrected content assertions.

Only three files change in this follow-up: this Task Board under the original task heading; this existing append record; and the one named integration test. No baseline edit, no production-code edit, no workflow edit, no source-admission expansion, no change to local device/account isolation, and no old assertion weakened or removed. Reuse existing exact-head CI.

Acceptance: execute the focused test, obtain terminal SUCCESS for the new exact head, and have 二狗 independently verify the evidence. Until then: NOT TESTED / NOT VERIFIED; M1–M7 remain PARTIAL, 24 items NOT VERIFIED, PASS 0.

Authorized-Task: PM-M6-PROMPT-GUARD-MEMORY-FLOW-COCKPIT-CARD-DICT-ACCESS-ALIGNMENT-001
