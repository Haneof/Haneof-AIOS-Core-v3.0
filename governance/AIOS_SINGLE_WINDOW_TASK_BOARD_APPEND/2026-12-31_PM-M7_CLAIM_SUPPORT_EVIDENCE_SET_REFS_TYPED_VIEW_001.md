# PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001

- Date: 2026-12-31
- Workstream: M7 — evidence-backed User Understanding / typed current-memory provenance
- Status: REGISTERED / IMPLEMENTATION NOT VERIFIED
- Related PR: #463
- Contract confirmed against current schema and writer: `Claim.support_evidence_set_refs` points to pinned `EvidenceSet` objects; the positive source refs are stored on `EvidenceSet.support_refs`. The Claim schema does not define `Claim.evidence_refs`.
- New Task ID required: the older `PM-M7-USER-UNDERSTANDING-POSITIVE-EVIDENCE-TYPED-VIEW-001` assumes the nonexistent Claim field. Leave that record untouched; do not retroactively rewrite its premise or treat it as authority for this repair. The old premise remains RECONCILE_REQUIRED.
- Required behavior: parse non-empty pinned refs from `Claim.support_evidence_set_refs`; load the exact EvidenceSet revision; require matching object type and owner subject; derive `AIWorldClaimView.evidence_refs` only from `EvidenceSet.support_refs`; require non-empty, well-formed, pinned source refs; fail closed on missing, unpinned, wrong-type or cross-owner EvidenceSets. Keep counter evidence separate and preserve existing source-admission behavior.
- Fixture: the second synthetic Observation used as counter evidence must be known at the Claim's learned_at cutoff; do not reference future-known facts. An occurred_at later than the cutoff may remain, but learned_at/recorded_at must not be future-known.
- Required tests: current/core_context/snapshot expose exact pinned positive refs; P9 revision exposes its new EvidenceSet refs and preserves old Claim revision; negative cases cover missing/empty/unpinned Claim support refs and malformed/missing/unpinned EvidenceSet.support_refs; typed reads do not advance World revision.
- Pre-change blob SHAs: `src/aios_core/ai_world/cognition.py` `737c6159c34ea0535fab168ad20d70e72fb52f69`; typed-view test `94618d7e571705b22390a4911a75955ed34b99ab`; schema read-only reference `src/aios_core/contracts/models.py` `27a6e44de1c717412783c229613ea59070c91b07`; writer read-only reference `src/aios_core/writeback/cognition.py` `3e4853e122d305c7ea2c7a330ba22b6be20a8ceb`.
- Exact scope: this append record, Task Board / baseline registration delta, `src/aios_core/ai_world/cognition.py`, and the listed integration test only.
- Acceptance: exact positive support provenance is present in each typed view; revision history and counter evidence remain distinct; standalone and exact-head M7 CI terminal SUCCESS. Otherwise NOT VERIFIED.
- Guardrails: do not widen admission, change writeback/selection, cross-user sharing, dimension lifecycle or historical IDs; synthetic local SQLite only; no main write, force push, merge, PR metadata/body changes, comment, reviewer request, credentials, paid services or baseline existing-row / pinned_sha / secret_allowlist mutation.
- Required trailer: `Authorized-Task: PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001`.
