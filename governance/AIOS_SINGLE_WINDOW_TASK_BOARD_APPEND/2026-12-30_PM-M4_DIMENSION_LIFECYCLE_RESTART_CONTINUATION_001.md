# PM-M4-DIMENSION-LIFECYCLE-RESTART-CONTINUATION-001

- Date: 2026-12-30
- Workstream: M4 — DimensionDefinition lifecycle persistence and restart continuation
- Status: REGISTERED / fresh-store continuation regression
- Related PR: #463
- Verified coverage gap: existing `test_dimension_dormant_reactivation_preserves_every_evidence_backed_revision` and `test_active_dimension_recovers_from_low_activity_with_auditable_revisions` execute all transitions through one long-lived SQLiteWorldStore, WorldSearchIndex and DimensionRegistryService. They do not discard those service objects and reopen storage/index between state changes.
- Required regression: seed synthetic evidence, create a dynamic DimensionDefinition, and progress Candidate → Trial → Dormant → Reactivated → Active. After EACH transition, construct a fresh SQLiteWorldStore, rebuild a fresh WorldSearchIndex, and construct a fresh DimensionRegistryService before reading the latest definition and performing the next transition. This simulates recovery between scheduler/runtime process lifetimes without changing lifecycle semantics.
- Required assertions after each restart: exact current revision and lifecycle; preserved ordered lifecycle_history with exact reason/time/evidence_set_ref; each historical revision retrievable; each EvidenceSet remains revision 1 with exact member/support Observation revision; each transition's DimensionDefinition→EvidenceSet and EvidenceSet→Observation Dependency edges remain durable; current_dimensions returns only the latest revision; rebuilt search projection recalls the latest DimensionDefinition revision.
- Final acceptance assertions: exactly five definition revisions, four distinct transition EvidenceSets, final lifecycle ACTIVE, no missing/duplicate transition history, no cross-owner records. Synthetic owner and evidence only.
- Exact scope: this append-only registration; new `tests/integration/test_v3_dimension_lifecycle_restart_continuation.py`; new `.github/workflows/p11-m4-dimension-lifecycle-restart-continuation.yml`. No production-code changes or lifecycle policy changes.
- Fixture policy: deterministic UTC; temporary SQLite; synthetic Observation; local index rebuild; no network/provider/model calls, real user data, credentials or paid services.
- Acceptance: dedicated workflow must execute the new test on the exact PR head and finish terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress is NOT VERIFIED.
- Semantic exclusions: no Promise lineage, EventAnchor participant semantics, historical cognition cutoff, M5 publication lease/replay semantics.
- Guardrails: do not change governance/baseline.json or existing baseline rows, `pinned_sha`, `secret_allowlist`; no main/base write, force push, PR metadata/body edits, public comments, reviewer requests, merge, credentials or paid services.
- Required trailer on test/workflow commits: `Authorized-Task: PM-M4-DIMENSION-LIFECYCLE-RESTART-CONTINUATION-001`.
