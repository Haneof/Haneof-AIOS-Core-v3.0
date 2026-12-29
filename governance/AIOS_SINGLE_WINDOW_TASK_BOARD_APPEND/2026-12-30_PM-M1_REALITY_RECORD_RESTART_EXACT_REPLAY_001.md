# PM-M1-REALITY-RECORD-RESTART-EXACT-REPLAY-001

- Date: 2026-12-30
- Workstream: M1 — canonical Reality ingestion and source identity
- Status: REGISTERED; synthetic test-only scope
- Related PR: #463
- Constitution basis: `AIOS_v3.0_Data_Acquisition_Constitution.md`, Sections II–V: explicit Source Adapter identity, canonical Observation, UTC time, deterministic source identity, and exact replay idempotency.
- Gap observed: the existing `test_exact_source_retry_reuses_fact_but_mutated_identity_conflicts` proves same-process replay; dedicated restart replay tests exist for media descriptors, numeric series, and supersession receipts, but no isolated test was found for an ordinary `RealityRecord` replay after reconstructing SQLiteWorldStore, WorldSearchIndex, and RealityIngestService.
- Authorized change: add a new independent synthetic integration test that (1) ingests one ordinary source record, (2) records its exact persisted Observation payload and source identity, (3) commits an unrelated synthetic Observation to advance World revision, (4) discards all service/index/store instances, (5) reopens SQLite and rebuilds the index, (6) replays the identical adapter/record, and (7) proves the original source Observation is reused, no second matching source row appears, the stored payload is unchanged, and no new World revision is committed by replay.
- Negative boundary: mutated content under the same adapter/external id/revision must remain an identity conflict; the new test may include this assertion only after the exact-replay assertion and must prove the conflict produces no World write.
- Out of scope: production source changes, changes to source identity semantics, adapter schema defaults, data-cleaning semantics, baseline entries, `pinned_sha`, `secret_allowlist`, real user data, credentials, network/provider calls, paid services, PR metadata/comments/reviewers, and merging.
- Validation: independent workflow runs only the new test with synthetic values and local SQLite; queued/running is NOT VERIFIED. A passing exact-head workflow and independent review are required before this regression can be closed.
- If the regression exposes a production defect, stop before editing production code and create a separate append-only production-fix registration.
