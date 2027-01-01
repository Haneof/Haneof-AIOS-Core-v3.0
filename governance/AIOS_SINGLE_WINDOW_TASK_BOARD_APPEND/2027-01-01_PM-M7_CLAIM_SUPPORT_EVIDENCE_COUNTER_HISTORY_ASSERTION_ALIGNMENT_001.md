# PM-M7-CLAIM-SUPPORT-EVIDENCE-COUNTER-HISTORY-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M7 — evidence-backed User Understanding / typed current-memory provenance
- Parent task: `PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001`
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head evidence: head `16eac582a187cbccf14fe90e4b00e2f9ce55e360`; workflow `positive-evidence-typed-view`, run `53148218211`, job `164581221307`; assertion failure at `tests/integration/test_v3_ai_world_positive_evidence_typed_view.py:158-160`.
- Root cause: after revising the synthetic Claim, counter evidence is cumulative. The current typed view correctly carries both the new revision's counter Observation and the earlier counter Observation; the test expected only the earlier reference.
- Exact test-only correction: expected `counter_refs` is now ordered `second_ref@1`, then `first_ref@1`. No production semantics or admission policy changed.
- Preserved assertions: exact positive EvidenceSet-derived refs; Claim revision 1/2 history; separate counter-evidence representation; owner and pin invariants; core_context/snapshot serialization; and read-only World revision behavior.
- Scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append record, and `tests/integration/test_v3_ai_world_positive_evidence_typed_view.py` only.
- Baseline append: task_id 110→111, notes 84→85, task_scopes 68→69. The parent registration stays intact; this child ID is a distinct registration.
- Workflow: reuse `.github/workflows/p11-m7-ai-world-positive-evidence-typed-view.yml`; no workflow edit.
- Acceptance: focused workflow terminal SUCCESS on final exact head, exact-head CI terminal, and independent verification by 二狗. Until then NOT VERIFIED.
- Required parent authorization trailer: `Authorized-Task: PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001`.
