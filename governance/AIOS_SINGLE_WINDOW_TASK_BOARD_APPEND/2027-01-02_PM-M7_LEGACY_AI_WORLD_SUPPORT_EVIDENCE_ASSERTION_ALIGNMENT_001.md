# PM-M7-LEGACY-AI-WORLD-SUPPORT-EVIDENCE-ASSERTION-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M7 — legacy AI-world Claim support-evidence payload contract
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Parent implementation contract: PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001. That task records the persisted model: Claim.support_evidence_set_refs points to pinned EvidenceSet objects; positive source refs are persisted on each EvidenceSet.support_refs; AIWorldClaimView.evidence_refs is derived by typed-view expansion. The raw Claim payload does not define evidence_refs.
- Sibling scope boundary: PM-M7-AI-WORLD-LEGACY-ACCOUNT-ISOLATION-TEST-ALIGNMENT-001 separately owns legacy account-isolation assertions in this same test module. Its append explicitly excludes these two raw EvidenceSet payload assertions and says they remain assigned to a separately queued test-only task. This task is that disjoint assertion-only follow-up; it does not alter the sibling account-isolation cases.
- Exact-head failure evidence: PR #463 head c975d04fc96304c7f56ba81f6cf020336d59e474; check cognition-ai-world, run 53170987824, job 164652845351, step "Cognition writeback revision AI-world and constitutional closure". The first stale raw-payload assertion fails at tests/integration/test_v3_ai_world.py:173 with KeyError: 'evidence_refs'; the second fails at line 246 with the same KeyError.
- Root cause: both tests read evidence_refs directly from raw Claim payloads. The writer persists support_evidence_set_refs on the Claim and writes positive source refs into the referenced EvidenceSet.support_refs. The typed-view code loads those exact pinned EvidenceSets, validates owner/type, and expands support_refs into AIWorldClaimView.evidence_refs. The raw Claim payload is not expected to expose evidence_refs.
- Exact test-only changes:
  1. Add local helper _support_evidence_refs(store, claim_payload), iterating the Claim's pinned support_evidence_set_refs in stored order, loading each exact EvidenceSet revision, and concatenating that payload's support_refs.
  2. Replace only the raw payload assertion at line 173 with _support_evidence_refs(store, payload), retaining the same expected Observation ref.
  3. Replace only the raw payload assertion at line 246 with _support_evidence_refs(store, latest_payload), retaining the same expected Observation ref.
  4. Append the helper at end-of-file so the two original failure locations remain stable. Preserve every other assertion, including counter EvidenceSet checks, typed current/core_context projections, revision history, and account-isolation behavior.
- Exact scope: governance/baseline.json; governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md; this append record; tests/integration/test_v3_ai_world.py. The protected test change is limited to the helper plus those two assertion substitutions.
- Baseline append: task_id 115→116, notes 89→90, task_scopes 73→74. Append one ID, one note, and one scope entry only. Preserve all existing rows, pinned_sha, allowed_paths, protected_paths, and secret_allowlist exactly.
- Workflow reuse: .github/workflows/p16-convergence-gate.yml already includes tests/** and runs pytest -q in full-core-regression. No workflow edit or new workflow.
- Acceptance: execute the full target module and relevant cognition-ai-world/full-core exact-head checks on the final PR head; require terminal SUCCESS and independent 二狗 verification. Until then NOT TESTED / NOT VERIFIED; this commit is not a PASS claim.
- Non-scope: no production code, writeback, typed-view behavior, schema, source-admission, owner isolation, workflow, or other test changes. No cloud/cross-account/device sharing, baseline policy changes or pin advancement, main write, force push, merge, PR metadata/body update, public comment, reviewer request, credentials, personal data, or paid services.
- Required trailer: Authorized-Task: PM-M7-LEGACY-AI-WORLD-SUPPORT-EVIDENCE-ASSERTION-ALIGNMENT-001
