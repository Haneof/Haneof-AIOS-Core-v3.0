# PM-M3-M5-WITHDRAWN-SOURCE-SUMMARY-INVALIDATION-RECOVERY-001

- Date: 2026-12-30
- Workstream: M3 source lifecycle and M5 Summary invalidation/recovery
- Status: REGISTERED / source withdrawal → stale Summary → restart-safe rebuild
- Related PR: #463
- Verified coverage gap: existing `test_synthetic_source_withdrawal_preserves_history_and_hides_current_revision` validates exact withdrawal, historical revision preservation, owner scope, restart replay, and no duplicate writes. Existing Summary invalidation/recovery coverage exercises late-arriving sources, failed generation, supersession, and event revision; it does not combine explicit external-source withdrawal with dependent Summary invalidation and post-restart rebuild.
- Implementation contract inspected: `RealityIngestService._commit_source_lifecycle_change()` calls `plan_invalidation` with `stale_due_to_source_lifecycle`, then atomically commits the retracted Observation revision and invalidation objects. The Summary scheduler derives a new CURRENT Summary from remaining admitted source revisions.
- Required regression: seed two synthetic Reality Records in one owner/dimension/day window; run the DAY Summary scheduler and verify the first CURRENT Summary pins both source revisions. Withdraw one exact external record through `RealityIngestService.withdraw_record()`; verify the source's new revision is retracted and the dependent Summary advances to STALE with its original pinned source_refs preserved.
- Restart/read requirements: reconstruct SQLiteWorldStore and WorldSearchIndex from the same database and rebuild the index; the stale Summary revision must remain hidden from `search_mind` and rejected by `GarbageSourceAdmission`.
- Recovery requirements: run the DAY scheduler after restart; it must publish the next revision of the same Summary identity as CURRENT, citing only the remaining active source revision. The withdrawn source must not re-enter the new source closure. Historical stale Summary revision and `stale_summary_preserves_source` edges must remain inspectable.
- Replay requirements: an exact withdrawal replay after restart must be idempotent and must not change the World revision or emit a second source notification.
- Exact scope: this append-only registration; new `tests/integration/test_v3_withdrawn_source_stales_and_recovers_summary.py`; new `.github/workflows/p11-m3-m5-withdrawn-source-summary-invalidation-recovery.yml`. No production code or lifecycle-policy changes.
- Fixture policy: synthetic owner, adapter, record IDs, text and UTC times; temporary SQLite; local search-index rebuild; no real user data, provider/model/network calls, credentials, secrets or paid services.
- Acceptance: dedicated workflow must execute the test on the exact PR head and reach terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress remains NOT VERIFIED.
- Semantic exclusions: no Promise lineage, EventAnchor participant semantics, historical cognition cutoff or publication lease/replay semantics.
- Guardrails: no main/base writes, force push, baseline or existing baseline row edits, `pinned_sha` or `secret_allowlist` edits, PR body/metadata changes, public comments, reviewer requests, merge, real credentials or paid services.
- Required trailer on test/workflow commit: `Authorized-Task: PM-M3-M5-WITHDRAWN-SOURCE-SUMMARY-INVALIDATION-RECOVERY-001`.
