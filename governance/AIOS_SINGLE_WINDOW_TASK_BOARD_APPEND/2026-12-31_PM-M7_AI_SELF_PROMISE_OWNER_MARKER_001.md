# PM-M7-AI-SELF-PROMISE-OWNER-MARKER-001

- Date: 2026-12-31
- Workstream: M7 — account-local AI Self Promise provenance and owner isolation
- Status: REGISTERED / IMPLEMENTATION NOT VERIFIED.
- Related PR: #463.
- Parent account-isolation task: `PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001`.
- Exact-head finding: `AISelfMindTracker.record_promise()` creates a new Claim under subject `ai_agent_self` with `target_user_id` and the Promise ledger dimension, but omits the required `ai_self_owner_id` metadata marker. The existing provenance gate is intentionally strict and therefore rejects the newly created Promise for owner-scoped reads.
- Required production correction: when constructing the new Promise Claim in `src/aios_core/cognition/ai_self.py`, add `"ai_self_owner_id": self.user_subject_id` to the producer metadata. Do not relax `ai_self_memory_is_owned_by_user`, provenance checks, source admission, or any owner predicate.
- Required regression: update `tests/integration/test_v3_ai_self_promise_terminal_replay_restart.py` to use synthetic owner `user_A`; assert the owner marker on revision 1, on the terminal revision 2 after fulfil/cancel, and on the post-restart latest read. Keep exact terminal replay receipt, world-revision no-write, revision, status, and Rapport projection assertions.
- Existing producer semantics: fulfil/cancel copy the prior Claim metadata; the owner marker written at Promise creation must remain present through terminal revisions. Historical Claims without the marker remain stored for audit and fail closed; no migration, copy, backfill, or re-admission is authorized.
- Exact scope: this append, Task Board and baseline registration delta, `src/aios_core/cognition/ai_self.py`, `tests/integration/test_v3_ai_self_promise_terminal_replay_restart.py`, and `.github/workflows/p11-ai-self-promise-terminal-replay-restart.yml`.
- Workflow coverage: the Promise terminal replay workflow must trigger for both the new registration append and the producer source file on pull_request and push, in addition to its existing test and workflow self-paths.
- Acceptance: both fulfil and cancel parameter cases pass after SQLite restart; the new and terminal Claims retain exact owner marker `user_A`; owner-scoped reads succeed without any source-admission expansion; the exact-head Promise workflow reaches terminal SUCCESS. Queued, skipped, cancelled, absent, or in-progress remains NOT VERIFIED.
- Account boundary: every account keeps an independent local World and AI Self calibration. No cross-account or cross-device memory, experience, or calibration sharing.
- Historical boundary: untagged or foreign-owner shared Claims remain fail-closed and unchanged. No migration, copy, backfill, or readmission.
- Guardrails: no real user data, credentials, provider calls, network dependency, paid service, source-admission expansion, main write, force push, merge, public comment, reviewer request, or PR metadata/body update. Preserve existing baseline rows, `pinned_sha`, and `secret_allowlist`.
- Required trailer: `Authorized-Task: PM-M7-AI-SELF-PROMISE-OWNER-MARKER-001`.
