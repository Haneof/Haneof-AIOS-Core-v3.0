# PM-M1-REALITY-EXACT-OPERATION-RECEIPT-RESTORE-001

- Date: 2026-12-31
- Workstream: M1 — canonical Reality ingestion / exact durable replay
- Status: REGISTERED / IMPLEMENTATION NOT VERIFIED
- Related PR: #463; branch `pm-memory-semantic-recall-mainline-001`; registration parent: `e6f27b1986ffc6051b64675b2f98aefcf32f6039`
- Root cause: `ingest_record()` returns from the early existing-Observation branch before the later `replay_exact_operation()` path. Ordinary exact replay substitutes `current_world_revision()`, so unrelated later writes contaminate the replay receipt. `ingest_media_descriptor()` delegates to this path. `IngestReceipt` exposes neither operation_id nor the complete CommitResult.
- Technical contract: expose the original operation_id and complete durable CommitResult (original operation_id, world_revision and object_refs). The embedded CommitResult on first application and exact replay remains equal; request-level reused_existing may indicate that this invocation reused the durable result. Exact replay performs no World write. Changed content, source identity or supersession relation stays fail-closed.
- Required implementation: recover and validate the exact durable operation receipt through `replay_exact_operation()` in the early existing-record branch; populate the same receipt on first commit, replay, and supersession lifecycle paths. No source-admission or identity-rule expansion.
- Required tests: ordinary RealityRecord restart replay after an unrelated World write; media-descriptor replay; supersession replay; compare operation_id, CommitResult, original world_revision/object_refs and unchanged current World revision.
- Pre-change blob SHAs: `reality.py` `a0107f575e74cdb285efb08bcb77e83f180141fc`; `test_v3_reality_ingest.py` `c6b8d540a55b082c3240ccab0c7a72b5d39dae9c`; `test_v3_reality_source_identity_owner_scope_restart.py` `acac0b9ee855aaec8784841692a02ffa6b9bb5e3`.
- Exact scope: this append record, Task Board / baseline registration delta, `src/aios_core/ingest/reality.py`, and the two listed integration tests only.
- Acceptance: focused ordinary/media/supersession exact-replay tests and exact-head related CI terminal SUCCESS; until then NOT VERIFIED.
- Guardrails: synthetic local SQLite; no source-admission expansion, real user data, credentials, paid services, main writes, force push, baseline existing-row / pinned_sha / secret_allowlist edits, PR metadata/body changes, comments, reviewer requests or merge.
- Required trailer: `Authorized-Task: PM-M1-REALITY-EXACT-OPERATION-RECEIPT-RESTORE-001`.
