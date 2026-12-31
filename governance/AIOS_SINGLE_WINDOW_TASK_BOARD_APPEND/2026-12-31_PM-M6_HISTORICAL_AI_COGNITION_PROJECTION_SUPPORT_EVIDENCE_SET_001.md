# PM-M6-HISTORICAL-AI-COGNITION-PROJECTION-SUPPORT-EVIDENCE-SET-001

- Date: 2026-12-31
- Workstream: M6/M7 — historical AI cognition projection and provenance
- Status: REGISTERED / TEST REPAIR NOT VERIFIED
- Related PR: #463; registration parent: `afbf6060f93cccf267acaa4208867b43997c9a17`
- Observed mismatch: the historical projection test reads `evidence_refs` directly from persisted Claim payloads; the durable Claim contract stores pinned `support_evidence_set_refs`, whose exact EvidenceSet revisions hold `support_refs`. The typed projected item text/revision semantics are not being changed.
- Required changes:
  1. Add a test-local resolver that validates each Claim support EvidenceSet reference is pinned, loads that exact EvidenceSet revision, asserts EvidenceSet type and matching subject, and returns exact pinned `support_refs`.
  2. Replace both raw Claim payload `evidence_refs` assertions with resolved support refs for Claim@1 and Claim@2.
  3. Use `ClaimRevisionReceipt.new_revision` for the revision result.
  4. Preserve the historical-as-of versus current-as-of World revision, Observation visibility, Claim text, and immutable revision-one assertions.
- Exact pre-change blob SHA: `tests/integration/test_v3_projection_historical_ai_cognition_revision.py` = `ab8c02040a6961b6b1ec9c05a6ddff3e8f6db7b1`.
- Read-only contract confirmation: `src/aios_core/contracts/models.py` = `27a6e44de1c717412783c229613ea59070c91b07`; `src/aios_core/revision/service.py` = `7e7f1e8cfcff9b99f99c6937278ef2b72ef6b563`.
- Exact protected scope: this append record, Task Board / baseline registration delta, and the listed historical projection test only.
- Acceptance: historical and current projections preserve exact pinned positive support refs through EvidenceSets, and exact-head M6/M7 jobs terminal SUCCESS. Until then NOT VERIFIED.
- Guardrails: test-only; no production projection, admission, Claim writeback, lifecycle or history changes; no historical data migration; no sharing across owners/accounts/devices; no baseline existing-row / `pinned_sha` / `secret_allowlist` edits, main writes, force push, PR metadata/body change, comment, reviewer request, credentials, paid services or merge.
- Required trailer: `Authorized-Task: PM-M6-HISTORICAL-AI-COGNITION-PROJECTION-SUPPORT-EVIDENCE-SET-001`.
