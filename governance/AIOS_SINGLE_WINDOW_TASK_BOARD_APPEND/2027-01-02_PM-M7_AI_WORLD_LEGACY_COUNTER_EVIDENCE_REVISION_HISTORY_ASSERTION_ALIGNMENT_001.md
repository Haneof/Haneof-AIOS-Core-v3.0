# PM-M7-AI-WORLD-LEGACY-COUNTER-EVIDENCE-REVISION-HISTORY-ASSERTION-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M7 — AI-world cognition Claim revision history / counter EvidenceSet typed view
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head evidence: PR #463 head `7f2d9a868ebc4a5cdac32b6443e45b57279ea0e7`; `cognition-ai-world` run `53179532094`, job `164679834676`. The job fails at `tests/integration/test_v3_ai_world.py:250` because the revised Claim's `counter_evidence_set_refs` contains 2 cumulative EvidenceSet references while the old assertion expects 1.
- Verified semantics: `src/aios_core/revision/service.py` preserves the previous Claim counter EvidenceSet references and appends the new revision's counter EvidenceSet reference. `src/aios_core/ai_world/cognition.py` expands the pinned sets' counter references in order and de-duplicates exact `(object_id, revision)` pairs. For this synthetic two-revision case, the current typed view therefore contains the new counter observation `facts[1]@1` followed by the prior counter observation `facts[0]@1`. The existing sibling typed-view regression already asserts this same ordering in its own test file; this registration is limited to the separate legacy integration test below.
- Exact test-only alignment in `test_user_understanding_revision_preserves_counter_evidence_and_history`:
  1. Expect `len(latest_counter_sets) == 2`.
  2. Expect `latest_view[0].counter_evidence_summary["count"] == 2`.
  3. Expect `latest_view[0].counter_evidence_summary["counter_refs"]` to equal `facts[1]@1`, then `facts[0]@1`.
- Preservation: retain the immutable revision-1 payload equality; revision-2 active status; exact positive support EvidenceSet expansion; typed-view Claim identity and revision; prior-view/history checks; and every other assertion in the test. No production, admission, writeback, selection, typed-view implementation, or unrelated test change.
- Exact scope: `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_WORLD_LEGACY_COUNTER_EVIDENCE_REVISION_HISTORY_ASSERTION_ALIGNMENT_001.md`; and `tests/integration/test_v3_ai_world.py` only.
- Baseline append: task_id 117→118, notes 91→92, task_scopes 75→76. Append one task ID, one note, and one scope entry only; preserve all pre-existing entries and every protected baseline field exactly.
- Workflows: reuse `.github/workflows/p10-ai-world.yml` and `.github/workflows/p10-ai-world-gate.yml`; both existing pull-request path filters include `tests/integration/test_v3_ai_world.py`. No workflow changes.
- Acceptance: the focused named test and both applicable P10 workflows must execute and reach terminal SUCCESS on the final exact PR head; exact-head CI must be terminal and 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED. A terminal overall CI with failures, a skipped target, or a missing workflow is not acceptance.
- Guardrails: synthetic test data only; no source-admission expansion, production changes, owner/account/device boundary changes, cloud sharing, credentials, personal data, paid services, baseline prior-row edits, `pinned_sha` changes, main/base writes, force push, merge, PR metadata/body edits, public comments, or reviewer requests. All existing HOLD / RECONCILE_REQUIRED items remain fail-closed and unchanged; #463 remains Open·Draft·unmerged.
- Required trailer: `Authorized-Task: PM-M7-AI-WORLD-LEGACY-COUNTER-EVIDENCE-REVISION-HISTORY-ASSERTION-ALIGNMENT-001`.
