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
