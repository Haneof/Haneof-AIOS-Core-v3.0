# PM-M1-CROSS-OWNER-CONVERSATION-TURN-IDENTITY-ISOLATION-001

- Date: 2026-12-30
- Workstream: M1 — conversation ingestion identity, per-owner namespaces and replay isolation
- Status: REGISTERED / same-session same-turn cross-owner collision regression
- Related PR: #463
- Verified coverage gap: current M1 tests validate malformed session/turn identity, whitespace-normalized session replay, and split user/assistant replay after restart for one owner. They do not prove that two different World owners can independently use the same normalized `session_id` and `turn_index` without sharing Observation IDs or idempotency records.
- Implementation contract inspected: `ConversationIngestor._turn_identity()` derives user/assistant Observation IDs from `subject_id, session_id, turn_index, role`; split-message idempotency keys and locators also include `subject_id`. This task pins the existing owner-scoped contract without changing its semantics.
- Required regression: use one temporary SQLite world. Owner A and owner B each call `commit_turn` with the exact same normalized session ID and turn index, but distinct synthetic user/assistant content. Both writes must succeed as independent world revisions and produce four distinct Observation IDs, two per owner.
- Restart/replay requirements: discard both ingestors/store, reopen SQLite, replay owner B first and owner A second. Each exact replay must return its own original two Observation IDs and original world revision, with `idempotent_replay=True`; current world revision and Observation count must not grow.
- Conflict isolation requirements: changed content under owner A's existing session/turn identity must raise `AIOSProtocolError` and produce no write; owner B's exact replay must still succeed and return its original IDs. The conflict must not poison or rewrite the other owner's operation.
- Durable record assertions: exactly four Observations remain; each owner's pair has its own `subject_id`, content, canonical `session_id`, `turn_index`, and owner-specific `raw_locator`; no ID, locator or source payload crosses owner boundaries.
- Exact scope: this append-only registration; new `tests/integration/test_v3_conversation_cross_owner_turn_identity_isolation.py`; new `.github/workflows/p11-m1-conversation-cross-owner-turn-identity-isolation.yml`. No production change unless the test reveals a concrete defect; such a change requires a separate narrow registration first.
- Fixture policy: synthetic owner/session/text only; temporary SQLite; deterministic UTC; no model/provider/network calls, real user data, credentials, secrets or paid services.
- Acceptance: dedicated workflow executes the exact test on the exact PR head and reaches terminal SUCCESS. Queued, absent, skipped, cancelled or in-progress remains NOT VERIFIED.
- Guardrails: no main/base write, force push, baseline or existing baseline row edits, `pinned_sha` or `secret_allowlist` edits, PR body/metadata changes, public comments, reviewer requests, merge, real credentials or paid services.
- Required trailer on test/workflow commit: `Authorized-Task: PM-M1-CROSS-OWNER-CONVERSATION-TURN-IDENTITY-ISOLATION-001`.
