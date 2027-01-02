# PM-M1-REALITY-SOURCE-IDENTITY-OWNER-SCOPE-RESTART-001

- Date: 2026-12-30
- Area: M1 — source ingestion identity, user-world ownership, durable replay.
- Status: REGISTERED / implementation follows / NOT VERIFIED.
- Scope: Add one independent synthetic integration regression for RealityRecord identity isolation across distinct user subjects sharing the same adapter identity and external source coordinates.
- Existing-coverage check at base head `088723d270f662fe6f6f1dfdad61dc806c70e8c2`:
  - `tests/integration/test_v3_reality_record_restart_exact_replay.py` tests exact replay and source-identity conflict after restart for the default `user_1` subject only.
  - `tests/integration/test_v3_conversation_cross_owner_turn_identity_isolation.py` covers cross-owner ConversationIngestor turn identities, not RealityIngestService source-record identities.
  - No existing integration test or dedicated workflow targets the same `adapter_id + external_record_id + external_revision` across two distinct `RealityIngestService.subject_id` values.
- Existing implementation contract observed at registration: `RealityIngestService._source_object_id()` derives ordinary RealityRecord identity from `subject_id`, `adapter_id`, `external_record_id`, and `external_revision`; `_observation_from_record()` also includes `subject_id` in the source digest. This task tests that owner-scoping contract; it does not propose a new identity rule.
- Required synthetic regression:
  1. In one SQLite World, two synthetic owners ingest the same adapter/external-record/revision coordinates with owner-specific synthetic values; each must create a distinct Observation and advance World exactly once.
  2. Subject-filtered reads must return only each owner's Observation.
  3. Close and reconstruct store/index/services; each owner must replay its own exact Observation without another World write.
  4. A mutated replay for owner A must raise the existing source-identity conflict and must not poison owner B's exact replay.
- Files authorized: this append-only registration, one new file under `tests/integration/`, and one dedicated workflow under `.github/workflows/`.
- Production code: no changes authorized or expected; do not widen scope if the synthetic regression reveals a policy ambiguity.
- Data: synthetic-only identifiers and values; no real user data, credentials, or external service.
- Holds: none added. Existing user-withheld semantic decisions remain untouched, including Promise self-reference/garbage-source boundaries, EventAnchor participant_refs overwrite semantics, historical cognition time boundary, M5 publication-lease idempotent replay semantics, Merge/Split Dependency graph semantics, and Actions runner-allocation root cause.
- Acceptance: test and workflow must execute on the exact new head; queued/pending is NOT VERIFIED. No M1–M7 PASS claim is made by registration or test-file existence.
- Governance boundaries: no baseline edits, no pinned_sha changes, no secret_allowlist changes, no main writes, no PR-body updates, no public comments, no reviewer requests, no merge.
