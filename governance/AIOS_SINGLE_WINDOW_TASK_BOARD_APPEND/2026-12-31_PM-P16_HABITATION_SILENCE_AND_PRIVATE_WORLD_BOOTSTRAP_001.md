# PM-P16-HABITATION-SILENCE-AND-PRIVATE-WORLD-BOOTSTRAP-001

- Date: 2026-12-31
- Workstream: P16 — local private-world habitation and silence contract
- Status: REGISTERED / IMPLEMENTATION NOT VERIFIED
- Related PR: #463; registration parent: `afbf6060f93cccf267acaa4208867b43997c9a17`
- Architecture binding: one local World per account/device installation context; a distinct account gets a distinct local SQLite World and index. No cloud/shared World, account/installation sync, cross-account experience/calibration, or cross-device sharing is introduced. This task does not add a new memory database separate from the existing World.
- Observed silence defect: `ModelDirective(silence=True)` is defined as no response/no capability action and `CognitiveRuntime` returns `RuntimeTurnResult(response=None, silenced=True)`. `FusedTurnRuntime.run_turn()` currently converts None to an empty string and unconditionally calls `ConversationIngestor.commit_assistant_output()`, whose nonblank-message guard rejects the empty value. Thus the P16 silent-resident path cannot close its turn correctly.
- Technical contract:
  1. Persist the resident's accepted inbound User Observation as usual.
  2. For a silenced or response-less terminal RuntimeTurnResult, do not call the assistant-output text writer and do not create an empty or placeholder assistant Observation.
  3. Mark the local TurnExecution completed through its existing local completion ledger; it must not remain STARTED or be re-inferred merely because no assistant text exists.
  4. Return a ConversationCommit with the original user commit revision and null assistant observation/revision fields. Do not invoke the durable-fact extractor or create a communication-experience record from absent assistant output. The active window may retain the user-only turn with no assistant ref.
  5. A normal response keeps the existing user+assistant persistence behavior unchanged.
- Required synthetic habitation regression: instantiate separate account-A and account-B local DB paths on one synthetic device root; bootstrap both empty worlds; deliver only an account-A conversation; assert it is silent with response=None, the User Observation is local to A, there is no assistant text/assistant Observation or placeholder, B remains empty and cannot read A's object, isolation keys differ, and require_fresh rejects an existing DB path.
- Exact pre-change blob SHAs:
  - `src/aios_core/runtime/turn_runtime.py`: `34022420679dd9bbfae883ae2ec1d96e8b4e27b6`
  - `src/aios_core/ingest/conversation.py`: `5410492cb448a97f927b645bd7f5826a8acc2cac`
  - `tests/habitation/test_current_core_target.py`: `e278fd5d0e79c98ffca87bf96ae63e1045b3ae45`
- Exact protected scope: this append record, Task Board / baseline registration delta, the two listed production files and the listed habitation test only.
- Acceptance: silent turn returns without empty-message error, no assistant Observation is written, local turn execution closes, user evidence remains durable, account B cannot see account A's objects, and P16 habitation exact-head CI terminal SUCCESS. Until then NOT VERIFIED.
- Guardrails: synthetic local SQLite only; no real credentials or credential-vault implementation; no cloud, external provider, network, shared World, cross-account/device transfer, source-admission change, main write, force push, baseline existing-row / `pinned_sha` / `secret_allowlist` edits, PR metadata/body update, comments, reviewer request, paid service, or merge.
- Required trailer: `Authorized-Task: PM-P16-HABITATION-SILENCE-AND-PRIVATE-WORLD-BOOTSTRAP-001`.
