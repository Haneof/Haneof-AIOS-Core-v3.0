# PM-M7-SUPPORT-EVIDENCE-SET-RESTART-AND-NEGATIVE-TESTS-001

- Date: 2026-12-31
- Workstream: M7 — evidence-backed AI World typed views and restart isolation
- Status: REGISTERED / TEST REPAIRS NOT VERIFIED
- Related PR: #463; registration parent: `afbf6060f93cccf267acaa4208867b43997c9a17`
- Confirmed data contract: a persisted Claim has no `evidence_refs` field. Its positive provenance chain is `Claim.support_evidence_set_refs` (pinned refs) to exact `EvidenceSet.support_refs` (pinned Observation refs). The public `AIWorldClaimView.evidence_refs`, `core_context()["evidence_refs"]`, and `snapshot()["evidence_refs"]` remain typed projections and may retain that output key.
- Required corrections:
  1. In the typed-view integration test, derive raw stored provenance from each pinned support EvidenceSet and compare its exact `support_refs`; do not inspect nonexistent Claim.evidence_refs.
  2. Use the actual `ClaimRevisionReceipt.new_revision` contract, not the nonexistent `.revision` member.
  3. Correct the last parameterized negative fixture to set `support_evidence_set_refs=[{"object_id":"evs_unpinned_synthetic"}]` without a revision and expect the pinned-support-EvidenceSet rejection. It must not mutate a legacy `evidence_refs` field.
  4. In the cross-user/restart test, prove the AI-Self Claim's raw evidence closure by loading the exact pinned `support_evidence_set_refs` and checking its `EvidenceSet.support_refs`; retain owner partitioning and the shared AI-Self view assertions.
- No production admission, Claim writeback, cross-user policy, or AI-Self ownership logic is changed by this task. The existing B1 typed-view implementation is under its own registration.
- Pre-change blob SHAs:
  - `tests/integration/test_v3_ai_world_positive_evidence_typed_view.py`: `78f1688258e5d44cf7435e6841bc480c65617a04`
  - `tests/integration/test_v3_ai_world_cross_user_context_isolation_after_restart.py`: `c4170f3a64f82947bd1f37238a50167c9a629610`
  - Schema confirmation: `src/aios_core/contracts/models.py`: `27a6e44de1c717412783c229613ea59070c91b07`; revision receipt confirmation: `src/aios_core/revision/service.py`: `7e7f1e8cfcff9b99f99c6937278ef2b72ef6b563`.
- Exact protected scope: this append record, Task Board / baseline registration delta, and the two listed integration tests only.
- Acceptance: focused typed view, Claim revision, unpinned support-set negative, restart owner-boundary and exact source-closure tests pass; exact-head M7 jobs terminal SUCCESS. Until then NOT VERIFIED.
- Guardrails: synthetic local SQLite only; no source-admission expansion, historical ID migration, cross-account/device sharing, baseline existing-row changes, `pinned_sha`, or `secret_allowlist` changes; no main write, force push, PR body/metadata change, public comment, reviewer request, credentials, paid service, or merge.
- Required trailer: `Authorized-Task: PM-M7-SUPPORT-EVIDENCE-SET-RESTART-AND-NEGATIVE-TESTS-001`.
