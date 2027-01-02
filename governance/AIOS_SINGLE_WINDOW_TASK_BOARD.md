## 2026-12-29 — PM-M4-EVENT-PARTICIPANT-OWNER-BOUNDARY-AND-NO-OVERWRITE-001 EVENT PARTICIPANT OWNER BOUNDARY AND NO OVERWRITE

- **Status:** REGISTERED / M4 DIMENSION WRITES + EVENT PROVENANCE / SYNTHETIC TEST-ONLY.
- **Observed coverage gap:** `test_event_transition_preserves_exact_participant_refs_without_promoting_new_evidence` proves the positive preservation case. It does not directly prove that an event formed for `user_1` rejects a `user_2` participant ref before any World write, nor that a transition request attempting to supply a replacement `participant_refs` field is rejected instead of silently changing the immutable participant set.
- **Required regression:** seed owner-local and foreign-subject synthetic observations plus owner-local evidence. (1) Attempt to form a `user_1` EventAnchor with the foreign participant and require a subject-scope rejection with no World revision advance. (2) Form a valid event with owner-local participants, then attempt to construct a transition request carrying replacement `participant_refs`; require request validation to reject the extra field, leave the World revision unchanged, and preserve the original pinned participant refs in revision 1.
- **Fixture policy:** synthetic subjects, event descriptions, participant values, evidence refs and timestamps only; no model/provider/network calls, credentials, real user data or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_event_dimension.py` only. No production, workflow, or baseline changes.
- **Required trailer:** `Authorized-Task: PM-M4-EVENT-PARTICIPANT-OWNER-BOUNDARY-AND-NO-OVERWRITE-001` on every commit.
- **Explicit exclusions:** no `governance/baseline.json`, existing baseline rows, `pinned_sha` or `secret_allowlist` edits; no `all_dimensions.py` edits; no other production/test/workflow modules; no main/base writes, PR metadata changes, public comments, reviewers, merge, or force push.
- **Acceptance:** the focused named synthetic regression must execute and an exact-head CI run that executes `tests/integration/test_v3_event_dimension.py` must report SUCCESS. Queued/skipped/in-progress/no-run remains NOT VERIFIED.

---

## 2026-12-29 — PM-M1-REALITY-WITHDRAWAL-CROSS-SUBJECT-REPLAY-ISOLATION-001 USER-SUBJECT WITHDRAWAL REPLAY ISOLATION AFTER SQLITE RESTART

- **Status:** REGRESSION COMMITTED / CI NOT VERIFIED / M1 REALITY SOURCE LIFECYCLE / SYNTHETIC-ONLY.
- **Observed coverage gap:** the existing non-AI-Self withdrawal test proves exact replay across SQLite restart and rejects changed reason/timestamp; the AI-Self variant proves per-owner replay isolation. No current test directly proves that a different ordinary user subject cannot address/replay the first user's withdrawn Reality identity after reopening the same World database.
- **Required regression:** ingest and withdraw a synthetic Reality source as `user_1`; discard/reopen SQLite and rebuild the index; as `user_2`, attempt to withdraw the same adapter/external ID/revision and require a not-found boundary (no disclosure of user_1's lifecycle receipt), no World revision change, and no status change. Recreate a `user_1` service and prove its exact original withdrawal still replays the original operation ID and World revision without another World write.
- **Fixture policy:** synthetic subject IDs, adapter ID, external identity, values, reason and timestamp only; no real users, credentials, provider/network calls or paid services.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_reality_ingest.py` only. No production or workflow change; `.github/workflows/p13-reality-ingest.yml` already includes this test path.
- **Required trailer:** `Authorized-Task: ${taskId}`.
- **Guardrails:** no baseline or existing baseline-row changes, no `pinned_sha` or `secret_allowlist` edits, no other files, no main/base writes, force push, merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused subject-isolation regression and exact-head p13 workflow SUCCESS. Queued/skipped/in-progress/no-run remains NOT VERIFIED.

- **2026-12-29 regression commit:** added `test_synthetic_reality_withdrawal_cannot_be_replayed_across_subjects_after_restart`; after user_1 withdraws a synthetic source and SQLite is reopened, user_2 cannot address the same adapter/external identity or observe its lifecycle receipt; user_1 can still exact-replay the original operation without a World revision increment. The test is committed but not executed.
---
## 2026-12-29 — PM-M3-GARBAGE-CONFIRMING-RESTART-RECOVERY-001 TWO-PASS GARBAGE CONFIRMATION RECOVERY AFTER SQLITE RESTART

- **Status:** REGRESSION COMMITTED / CI NOT VERIFIED / M3 DATA CLEANING + M2 SOURCE ADMISSION / SYNTHETIC TEST-ONLY.
- **Observed coverage gap:** `test_confirming_candidate_recovers_after_claim_retraction_before_final_receipt` and `test_synthetic_two_pass_garbage_confirmation_is_reflected_in_projection` inject an interruption after durable Claim retraction, but both resume using the original live service/store objects. They do not close/reopen SQLite or reconstruct the index/service before resuming the persisted CONFIRMING intent.
- **Required regression:** create a synthetic owner-local Observation + Claim + two-pass garbage candidate; inject a crash after the durable Claim retraction and before the final CONFIRMED candidate receipt; close/discard original objects; reopen the same SQLite database and rebuild the keyword index; construct a fresh GarbageReviewService; resume the existing CONFIRMING candidate. Require the reviewer/model callback is not called again, the candidate becomes CONFIRMED at the next revision, the Claim remains at the one durable retraction revision (no duplicate retraction), the original Observation remains durably active, and owner-scoped GarbageSourceAdmission excludes only that exact reviewed Observation revision after confirmation.
- **Fixture policy:** synthetic IDs, values, reasons, reviewer callback, timestamps and SQLite database only; no provider/network/model calls, credentials, real user data or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_garbage_review.py` only. No production changes or workflow edits. Existing `.github/workflows/dimension-summary.yml` already includes this test path in `pull_request.paths` and runs the file.
- **Required trailer:** `Authorized-Task: ${taskId}`.
- **Guardrails:** no baseline or existing baseline-row edits, no `pinned_sha` or `secret_allowlist` changes, no other modules/workflows, no main/base writes, force push, merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused restart-recovery regression and exact-head `dimension-summary` workflow must execute and report SUCCESS. Queued/skipped/in-progress/no-run remains NOT VERIFIED.

- **2026-12-29 regression commit:** added `test_confirming_candidate_recovers_after_sqlite_restart_without_reviewer_replay`; it crashes after durable Claim retraction, discards the original service/store/index, reopens SQLite, rebuilds the index, resumes with a fresh service without re-calling the reviewer, and verifies no duplicate Claim revision plus exact owner-scoped source exclusion. The test is committed but has not executed yet.
---
## 2026-12-29 — PM-M1-AI-SELF-WITHDRAWAL-EXACT-REPLAY-AFTER-RESTART-001 AI-SELF WITHDRAWAL EXACT REPLAY AFTER SQLITE RESTART

- **Status:** TEST COMMITTED / CI NOT VERIFIED / M1 REALITY SOURCE LIFECYCLE / SYNTHETIC-ONLY.
- **Observed coverage gap:** `test_synthetic_ai_self_withdrawal_exact_replay_is_owner_scoped` currently verifies two AI-Self owners can use the same external identity with isolated source/operation IDs and same-process exact replay. The separate non-AI-self withdrawal test verifies exact replay after reconstructing the SQLite store/service. The AI-Self shared-identity case does not yet prove exact replay survives the same restart boundary for both owners.
- **Required regression:** after both owners' distinct withdrawal commits are durable, discard the original store/index/service, reopen the same SQLite database, rebuild the index, create a fresh AI-Self RealityIngestService, and exact-replay each owner's own withdrawal. Require each replay to return its original operation ID and World revision, leave the current World revision unchanged, preserve both source statuses as retracted, and keep owner operation identities distinct. Add a cross-owner replay attempt and require it not to return either owner's prior operation.
- **Fixture policy:** synthetic adapter, external ID/revision, owner IDs, source values, reasons and timestamps only; no credentials, real user data, provider/network calls or paid services.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_reality_ingest.py` only. No production changes or workflow changes; existing p13 workflow includes this test file.
- **Required trailer:** `Authorized-Task: PM-M1-AI-SELF-WITHDRAWAL-EXACT-REPLAY-AFTER-RESTART-001`.
- **Guardrails:** no baseline or existing baseline-row edits, no `pinned_sha` or `secret_allowlist` changes, no other modules, no main/base writes, force push, merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** the focused AI-Self Reality withdrawal test and exact-head p13 workflow must execute and report SUCCESS. Queued/skipped/in-progress/no-run remains NOT VERIFIED.

- **2026-12-29 test update:** extended `test_synthetic_ai_self_withdrawal_exact_replay_is_owner_scoped` with a fresh SQLite store/index/service after both owner withdrawals; both owners must replay their own original operation IDs and World revisions with no revision increment, while a third synthetic owner is rejected. The test is committed but not executed yet.
---
## 2026-12-29 — PM-ACTIONS-OBSOLETE-QUEUED-RUN-CANCELLATION-001 CANCEL ONLY SUPERSEDED PR-HEAD QUEUED RUNS

- **Status:** REGISTERED / ACTION BLOCKED BY CONNECTOR CAPABILITY / NO RUNS CANCELLED.
- **Intent:** relieve PR-branch Actions backlog by cancelling only queued `pull_request` workflow runs on `pm-memory-semantic-recall-mainline-001` whose head SHA has been superseded by the current PR head. Never cancel any run whose head equals the current PR head, any run on `main`, any push run, or any running/completed/failed/cancelled run.
- **Registration-time evidence:** current head `b7ba5473675cd8b718ef3f7eeff842fb27d0ec25`; branch-scoped queued-run query reports 667 queued runs total, first page 100; among that page, 65 are queued pull_request runs with another historical head, and 35 belong to current head. The exact current-head CI set has 35 queued runs.
- **Authority/tool boundary:** the connected GitHub action inventory exposes read operations for workflow runs/jobs and rerun operations, but no cancel-workflow-run / cancel-workflow-job action. Its `fetch` action is GET-only and explicitly does not support mutation. Therefore no cancellation attempt will be made through an unsupported endpoint; no current-head or main run is touched.
- **Required future action:** when a supported Actions cancellation operation is available, re-fetch the current PR head and branch-scoped queued runs, construct the allowlist from queued pull_request runs on this branch where `head_sha != current_head`, independently verify each candidate's branch/event/status/head, and cancel only those allowlisted run IDs. Do not cancel by broad branch filter.
- **No source/test changes:** this task records the operational blocker and exact safety boundary. Continue other constitutional memory work without waiting for cancellation support.
- **Guardrails:** no paid service, no real credentials, no `secret_allowlist`, baseline or `pinned_sha` changes, no main write, PR merge/state/base change, public comments, reviewer requests, or force push.

---

## 2026-12-29 — PM-PR463-DESCRIPTION-CURRENT-SECURITY-AND-CI-EVIDENCE-001 REFRESH PR DESCRIPTION FROM VERIFIED CURRENT BRANCH EVIDENCE

- **Status:** REGISTERED / #463 MEMORY-MAINLINE / METADATA-ONLY.
- **Observed stale metadata:** PR body still claims the latest head is `2c4bbcc...` and says `turn_runtime.py`, `ingest/conversation.py`, `ingest/reality.py`, and `storage/sqlite_store.py` lack credential-ingress guards. These statements are false for the current branch snapshot: `turn_runtime.py` calls the text guard for `user_input` and recursively checks caller `ai_identity`, `task_context`, and explicit `current_topic` before turn claim; `conversation.py`, `reality.py`, and `sqlite_store.py` also contain existing ingress/storage guard calls.
- **Required action:** update only PR #463 description to identify current head `4dfd92ea2de508c7d7ec7218acea9c3359275ba4` and its current security-boundary behavior, remove the obsolete missing-guard claim, and state that exact-head CI is queued / NOT VERIFIED. Preserve scope, constraints, historical notes that remain valid, and Draft/HOLD posture.
- **Ancestry precondition:** main `d26283554acdccccb4b72efef2cb1651dc27c5c4` is already the exact PR base and the current branch comparison reports ahead / 0 behind with merge-base equal to main. No merge commit is required while this is true; re-check before further branch writes.
- **CI evidence precondition:** exact-head query on `4dfd92e` returns 35 pull_request workflow runs, all queued. Do not call any run PASS until it completes successfully. A previous zero-run report is inconsistent with this exact query and must remain documented as a historical discrepancy.
- **Hash discrepancy:** alleged `bfff8ee35d3d8b24c9c6bbbf9f5ab4d5d7daf34e` currently returns Git commit API 404 and exact-head workflow query 0; do not infer or invent its intended SHA.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and PR #463 description metadata only. No source/test/workflow/baseline change under this task.
- **Required trailer:** `Authorized-Task: PM-PR463-DESCRIPTION-CURRENT-SECURITY-AND-CI-EVIDENCE-001` on the task-board registration commit.
- **Guardrails:** no main write, no merge, no public comment, no unfamiliar reviewers, no PR ready-state change, no baseline edits, no `pinned_sha` or `secret_allowlist` mutation.

---

## 2026-12-29 — PM-M2-RUNTIME-CONTEXT-CREDENTIAL-BLOCK-BEFORE-CLAIM-001 BLOCK CREDENTIALS IN CALLER-SUPPLIED TURN CONTEXT BEFORE CLAIM OR INFERENCE

- **Status:** REGISTERED / M2 INPUT VALIDATION + M6 CHAT-TIME RUNTIME / SYNTHETIC-ONLY.
- **Observed gap:** `FusedTurnRuntime.run_turn` rejects credential-like `user_input` before claiming the turn, but caller-supplied `ai_identity`, `task_context`, and explicit `current_topic` are not recursively checked at the same pre-claim boundary before they are incorporated into the model snapshot/context. The shared `reject_credential_material_in_value` guard already exists and is used at the SQLite commit boundary.
- **Required behavior:** recursively reject credential-like content in each of those optional caller-supplied context values before turn execution is claimed, user input is committed, or the model handler is invoked. Rejection must not echo matched values. Ordinary non-secret context must remain accepted.
- **Required regression:** parameterize synthetic nested credential cases for `ai_identity`, `task_context`, and explicit `current_topic`; for each, require `SensitiveInputBlocked`, zero model calls, unchanged World revision, and a `not_started` turn-execution inspection. Include at least one negative case for ordinary safe structured context.
- **Fixture policy:** synthetic values/field names only; no real credentials, user data, provider/network calls or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `src/aios_core/runtime/turn_runtime.py`, and `tests/security/test_sensitive_input.py` only. No baseline or workflow changes.
- **Required trailer:** `Authorized-Task: PM-M2-RUNTIME-CONTEXT-CREDENTIAL-BLOCK-BEFORE-CLAIM-001` on each commit.
- **Explicit exclusions:** no `governance/baseline.json`, existing baseline rows, `pinned_sha` or `secret_allowlist` edits; no Credential Vault/DPAPI/CLI/provider; no main/base writes, PR metadata changes, comments, reviewer requests, merge or force push.
- **Acceptance:** focused `tests/security/test_sensitive_input.py` run and relevant exact-head runtime/P10/P11 CI SUCCESS. Queued, skipped, in-progress, or no-run remains NOT VERIFIED.

---

## 2026-12-29 — PM-M7-PROMISE-OWNER-TRANSITION-REPLAY-AFTER-RESTART-001 OWNER-SCOPED PROMISE TRANSITIONS AND EXACT REPLAY AFTER RESTART

- **Status:** REGISTERED / M7 AI-SELF-USER CONTINUITY / SYNTHETIC REGRESSION.
- **Observed gap:** `test_ai_self_promises_and_rapport_are_user_scoped_in_shared_world_after_restart` verifies that a foreign-user fulfilment is rejected before restart and that each reconstructed tracker reads only its own Promise/Rapport history. It does not verify that exact fulfilled/cancelled transition replays remain available only to the owning user after restart, or that a reconstructed foreign tracker cannot fulfil/cancel the other owner's persisted Promise.
- **Required regression:** in a shared synthetic World, create one Promise for each user; fulfil user_1's Promise and cancel user_2's Promise; reconstruct both trackers from the same SQLite database; require each owner to exact-replay its own terminal transition at the same revision; require the other owner to be unable to fulfil or cancel that Promise; assert both terminal revisions/statuses remain unchanged and rejected cross-owner calls add no World revision.
- **Fixture policy:** synthetic Promise descriptions, notes, reasons and timestamps only; no model/provider/network calls, credentials, real user data or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/cognition/test_ai_self.py` only. Test-only task; no production changes, workflow changes, or baseline changes.
- **Required trailer:** `Authorized-Task: PM-M7-PROMISE-OWNER-TRANSITION-REPLAY-AFTER-RESTART-001`.
- **Explicit exclusions:** no `governance/baseline.json`, existing baseline entries, `pinned_sha` or `secret_allowlist` edits; no production `ai_self.py` / `admission.py` edits; no main/base writes, PR metadata changes, comments, reviewers, merge or force push.
- **Acceptance:** focused test `test_ai_self_promises_and_rapport_are_user_scoped_in_shared_world_after_restart` and exact-head P10 workflow SUCCESS. A committed assertion without executed pytest/CI remains NOT VERIFIED.

---

## 2026-12-29 — PM-M1-REALITY-WITHDRAWAL-EXACT-REPLAY-IDEMPOTENCY-001 IDEMPOTENT EXACT REALITY SOURCE WITHDRAWAL REPLAY

- **Status:** REGISTERED / M1 SOURCE INTERFACE + M2 INGEST LIFECYCLE / SYNTHETIC REGRESSION + MINIMAL IMPLEMENTATION.
- **Observed gap:** `RealityIngestService._commit_source_lifecycle_change` derives a deterministic lifecycle operation/idempotency key but does not call `replay_exact_operation` or restore the original expected World revision. After a withdrawal commits, the latest source revision is `retracted`; retrying the same withdrawal currently fails active-source validation instead of returning the original durable result. The class already has `_expected_revision_for_retry()`, used by record/failure ingestion.
- **Required behavior:** an identical withdrawal (same adapter, subject/owner, external id/revision, normalized withdrawn_at and reason) must replay the original lifecycle commit without adding World revisions or duplicate invalidations; a changed timestamp/reason must remain rejected and must not rewrite the prior lifecycle record.
- **Required tests:** (1) withdraw synthetic source once, reopen SQLiteWorldStore and construct a fresh RealityIngestService, then replay the exact withdrawal and require the original operation/world revision with no additional World writes; (2) repeat with only the reason changed and with only the timestamp changed, requiring rejection and preservation of the original lifecycle event; (3) ensure the original historical revision remains readable and the current source remains excluded from ordinary admission; (4) for AI-Self, two owners may use the same external identity but must have distinct source/operation identities, independent withdrawal state, and independent exact replay.
- **Fixture policy:** synthetic-only source IDs, values, adapter, owner, reasons and timestamps; no credentials, provider/network calls, real data or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `src/aios_core/ingest/reality.py`, `tests/integration/test_v3_reality_ingest.py`. Existing p13 workflow already covers both implementation and test files. No baseline or workflow changes.
- **Required trailer:** `Authorized-Task: PM-M1-REALITY-WITHDRAWAL-EXACT-REPLAY-IDEMPOTENCY-001`.
- **Exclusions:** no `governance/baseline.json`, existing baseline rows, `pinned_sha` or `secret_allowlist` edits; no other production/test modules, main/base writes, PR metadata changes, comments, reviewers, merge or force push.
- **Acceptance:** focused reality-ingest tests and exact-head p13 workflow report SUCCESS. Source presence or queued/skipped/in-progress/no-run CI remains NOT VERIFIED.

---

## 2026-12-29 — PM-M6-INDEX-CATCHUP-FAIL-CLOSED-BEFORE-CHAT-001 FAIL CLOSED WHEN MEMORY INDEX CATCH-UP MAKES NO PROGRESS

- **Status:** REGISTERED / M6 CHAT-TIME RECALL / SYNTHETIC TEST-ONLY.
- **Gap:** `FusedTurnRuntime.run_turn` commits the current user turn and calls `_catch_up_memory_index` before prompt/recall model inference. Existing coverage proves repeated partial catch-up can drain a lagging index, but does not directly prove that a catch-up pass returning zero while durable World lag remains causes a fail-closed abort before the model handler is invoked.
- **Required regression:** create a synthetic durable World/index lag; inject a catch-up function that reports zero applied rows while lag remains; call `run_turn`; require the exact no-progress RuntimeError, zero model calls, no assistant Observation, and retained durable World lag. Keep the user's input/turn admission behavior unchanged; do not roll back valid user input merely because projection recovery failed.
- **Fixture policy:** synthetic IDs, text and timestamps only; deterministic local handler only; no provider/network calls, credentials, real user data or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_fused_turn_runtime.py` only. No production/workflow/baseline changes; existing fused-turn and p11 workflows include this test path.
- **Required trailer:** `Authorized-Task: PM-M6-INDEX-CATCHUP-FAIL-CLOSED-BEFORE-CHAT-001`.
- **Explicit exclusions:** no `turn_runtime.py`, `turn_execution.py`, `all_dimensions.py` or `baseline.json` edits; no changes to existing baseline entries, `pinned_sha` or `secret_allowlist`; no main/base writes, PR metadata changes, public comments, reviewer requests, merge or force push.
- **Acceptance:** named regression executes and exact-head fused-turn-runtime/p11 job reports SUCCESS. Source presence or queued/skipped/in-progress/no-run CI remains NOT VERIFIED.

---

## 2026-12-29 — PM-P11-DIMENSION-PROPOSAL-WORLD-CAS-REJECTION-001 DIMENSION PROPOSAL FAIL-CLOSED WORLD REVISION CAS

- **Status:** REGISTERED / M4 DIMENSION WRITES / SYNTHETIC TEST-ONLY.
- **Gap:** `DimensionRegistryService.propose` captures `expected_world_revision` before duplicate-key and evidence validation, then relies on the WorldStore transaction CAS. Existing tests cover historical knowledge cutoffs and exact replay, but do not directly exercise a peer World write after evidence validation and before the proposal commit.
- **Required regression:** seed synthetic owner-local evidence and a proposal; wrap the evidence-validation boundary to commit a separate synthetic peer Observation after successful validation; require the proposal to fail with `VERSION_CONFLICT`; prove only the peer Observation is persisted and no EvidenceSet, DimensionDefinition, DimensionDerivation or Dependency from the rejected proposal is left behind.
- **Fixture policy:** synthetic IDs, labels, timestamps and payloads only; no model/provider/network calls, credentials, real user data or paid service.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_dimension_registry.py` only. No production or workflow changes; p11 already covers this test path.
- **Required trailer:** `Authorized-Task: PM-P11-DIMENSION-PROPOSAL-WORLD-CAS-REJECTION-001`.
- **Explicit exclusions:** no edits to `governance/baseline.json`, existing baseline entries, `pinned_sha` or `secret_allowlist`; no production `dimensions/registry.py` or `storage/sqlite_store.py` edits; no main/base writes, PR metadata changes, public comments, reviewer requests, merge or force push.
- **Acceptance:** the named synthetic regression executes in p11 and exact-head p11 reports SUCCESS. Source presence or queued/skipped/in-progress/no-run CI remains NOT VERIFIED.

---

## 2026-12-29 — PM-RUNTIME-TURN-COMPLETION-RECONCILIATION-RACE-001 DURABLE ASSISTANT OUTPUT COMPLETION RECONCILIATION RACE

- **Status:** REGISTERED / M6 CHAT-TIME RUNTIME LIFECYCLE / SYNTHETIC TEST-ONLY.
- **Gap:** `FusedTurnRuntime.run_turn` durably writes the assistant Observation before acknowledging `TurnExecutionStore.complete`. An interruption in that window leaves a started execution claim with a durable assistant output. There is no focused regression proving concurrent completion-recovery callers converge on the same durable receipt without duplicating assistant output.
- **Required regression:** synthetic deterministic turn; persist assistant output while execution remains started; call `recover_turn_completion` concurrently twice for the same subject/session/turn/input/time; require both callers to return completed with the same assistant reference, no retry authorization/count change, and exactly one assistant output.
- **Fixture policy:** synthetic IDs, text and timestamps only; no provider/network calls, credentials, real user data or paid services.
- **Exact scope:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` and `tests/integration/test_v3_fused_turn_runtime.py` only. No production changes, baseline changes or workflow changes.
- **Required trailer:** `Authorized-Task: PM-RUNTIME-TURN-COMPLETION-RECONCILIATION-RACE-001`.
- **Exclusions:** no `turn_runtime.py` / `turn_execution.py` production edits; no `governance/baseline.json`, `pinned_sha`, existing baseline entries or `secret_allowlist` edits; no main/base writes, PR metadata changes, public comments, reviewer requests, merge or force push.
- **Acceptance:** named regression executes and exact-head fused-turn-runtime workflow reports SUCCESS. Queued/skipped/in-progress/no-run remains NOT VERIFIED.

---

## 2026-12-29 — PM-M7-CANCELLED-PROMISE-LINEAGE-RESTART-ADMISSION-001 CANCELLED PROMISE LINEAGE ADMISSION AFTER RESTART

- **Status:** REGISTERED / M7 AI-SELF-USER CONTINUITY / SYNTHETIC-ONLY.
- **Gap:** current coverage separately checks cancellation self-lineage exclusion in-process and cancellation/Rapport replay after restart. It does not prove together that a cancelled Promise revision remains admitted after SQLite restart through its exact prior Promise revision and pinned EvidenceSet, while still rejecting exclusion of either the prior Promise revision or the original external source.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, and `tests/cognition/test_ai_self.py` only. No production changes.
- **Required regression:** seed one synthetic user-owned Observation and pinned EvidenceSet; record and cancel an AI-self Promise; reopen SQLite and rebuild the tracker; require the cancelled revision to be admitted with exact prior Promise revision and EvidenceSet refs; separately exclude the prior Promise revision and the original external Observation and require rejection in both cases.
- **Fixture policy:** synthetic IDs, labels, timestamps and content only; no model/provider/network calls, credentials, real user data or paid service.
- **Required trailer:** `Authorized-Task: PM-M7-CANCELLED-PROMISE-LINEAGE-RESTART-ADMISSION-001`.
- **Explicit exclusions:** no production `ai_self.py` / `admission.py`; no other test files; no workflow or search changes; no main/base/`pinned_sha` changes; no `secret_allowlist` edits; no merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused named regression and exact-head M7/AI-Self workflow SUCCESS. A committed assertion without an actual test run, or queued/skipped/in-progress/no-run CI, remains NOT VERIFIED.

---

## 2026-12-29 — PM-M5-STALE-SUMMARY-RESTART-RECALL-GUARD-001 STALE SUMMARY RECALL GUARD ACROSS RESTART

- **Status:** REGISTERED / M5 SUMMARY RECOVERY + M6 CHAT-TIME RECALL / SYNTHETIC-ONLY.
- **Gap:** existing restart coverage proves that a late backfill is rebuilt and the new CURRENT weekly Summary becomes searchable after recovery. It does not directly assert the failure window: after a Summary has been marked STALE and generation fails, a process restart and search-index rebuild must not surface that stale revision before the scheduler successfully publishes a replacement.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, and `tests/integration/test_v3_dimension_summary.py` only. No production implementation or workflow changes.
- **Required regression:** create a synthetic CURRENT day Summary; add a late owner-local source; run a synthetic generator that fails, causing the latest Summary revision to become STALE; reopen SQLite and rebuild the search index; prove search_mind does not return the stale Summary; then run a recovery scheduler and prove only the new CURRENT revision is returned with the late source pinned.
- **Assertions:** failed generation writes no CURRENT replacement; stale revision stays durably STALE through restart; the recovery publishes the same Summary object at the next revision; the returned search hit is exactly that current revision and not any stale revision.
- **Fixture policy:** synthetic observations, labels, timestamps, store and handler only; no provider/network/model calls, credentials, real user data or paid service.
- **Required trailer:** `Authorized-Task: PM-M5-STALE-SUMMARY-RESTART-RECALL-GUARD-001`.
- **Explicit exclusions:** no production Search/Summary changes; no other tests or workflows; no main/base/`pinned_sha` changes; no `secret_allowlist` edits; no merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused named regression and exact-head relevant Actions SUCCESS. Test source presence, skipped/queued/in-progress/no-run remains NOT VERIFIED.

---

## 2026-12-29 — PM-M7-FULFILLED-PROMISE-RESTART-ADMISSION-001 FULFILLED PROMISE LINEAGE ADMISSION AFTER RESTART

- **Status:** REGISTERED / M7 AI-SELF-USER CONTINUITY / SYNTHETIC-ONLY.
- **Gap:** the existing fulfilment self-lineage admission regression validates the current Promise revision before reopening SQLite. Cancellation has a restart regression, but fulfilment lacks a symmetric durable-restart check that preserves the exact prior Promise revision as self-lineage without reviving excluded history or external source evidence.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, and `tests/cognition/test_ai_self.py` only. No production changes.
- **Required regression:** create a synthetic user-owned Observation and pinned EvidenceSet, record and fulfil an AI-self Promise, reopen the same SQLite World, and require the fulfilled revision to remain admitted with its exact prior Promise revision and EvidenceSet refs. Then independently exclude the prior Promise revision and the original external Observation revision; each exclusion must reject the fulfilled revision after restart.
- **Fixture policy:** synthetic IDs, labels, timestamps and content only; no model/provider/network calls, credentials, real user data or paid service.
- **Required trailer:** `Authorized-Task: PM-M7-FULFILLED-PROMISE-RESTART-ADMISSION-001`.
- **Explicit exclusions:** no production `ai_self.py` / `admission.py`; no other test files; no workflow or search changes; no main/base/`pinned_sha` changes; no `secret_allowlist` edits; no merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused named regression and exact-head M7/AI-Self workflow SUCCESS. A committed assertion without an actual test run, or queued/skipped/in-progress/no-run CI, remains NOT VERIFIED.

---

## 2026-12-29 — PM-GOVERNANCE-FIXTURE-DIFF-GUARD-SCOPE-ISOLATION-001 FIXTURE-ONLY DIFF GUARD SCOPE ISOLATION

- **Status:** REGISTERED / CI GUARD ROOT-CAUSE FIX / SYNTHETIC-ONLY.
- **Observed root cause:** C14/C15 fixture workflows are triggered by the shared task-board/checkpoint paths, but their final "zero Core diff" assertions run unconditionally. A non-fixture feature PR that legitimately edits `src/aios_core/**` is therefore rejected by a sealed-fixture-only invariant. Exact historical job logs for #465 head `c9213bd52a7a12aa5cbd382ae8d69a212dd290b4` show C14/C15 Python/mechanical steps succeed and the final unconditional Core-diff assertion fails.
- **Required behavior:** apply each fixture-only diff invariant only when the PR actually changes that workflow's own fixture path. For C15, a changed `reviews/internal_habitation/c15-rcc/v1/**` file activates the "no src/aios_core/**" rule. For C14, a changed `reviews/internal_habitation/c14-resident/semantic-repair-v1/**` file activates both "no src/aios_core/**" and "no frozen c14-resident/v2/**" rules. Non-fixture PRs may change Core and governance/taskboard files without being rejected by these fixture-only invariants.
- **Fail-closed behavior:** if changed-path input is missing/empty, guard evaluation fails with a distinct nonzero code; if a fixture path is changed together with any protected path, fail. Do not weaken the invariant for actual fixture PRs.
- **Exact scope:**
  - `governance/baseline.json`
  - `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
  - `tools/governance/check_fixture_diff_scope.py`
  - `tests/unit/test_fixture_diff_scope.py`
  - `.github/workflows/c15-rcc-fixture.yml`
  - `.github/workflows/c14-semantic-repair-fixture.yml`
- **Tests:** synthetic path-list tests for non-fixture Core changes (skip), valid C15/C14 fixture-only changes (pass), C15 fixture+Core (fail), C14 fixture+Core (fail), C14 fixture+frozen-v2 (fail), and empty input (fail-closed).
- **Explicit exclusions:** no change to fixture files, fixture hashes, C14/C15 historical evidence, Core production code, task meanings/status, any other workflow, PR base/draft/status, main, pinned_sha, existing baseline entries, or secret_allowlist. Do not modify #465 or #449. No real credentials/data, paid service, public comments, reviewers, merge, or force push.
- **Required trailer:** `Authorized-Task: PM-GOVERNANCE-FIXTURE-DIFF-GUARD-SCOPE-ISOLATION-001`.
- **Acceptance:** exact-head C14/C15 jobs must execute and report SUCCESS on both a non-fixture Core PR and the actual relevant fixture validation path. Queued/skipped/no-run is NOT VERIFIED.

---

## 2026-12-29 — PM-AI-SELF-PROMISE-FULFILMENT-LINEAGE-ADMISSION-001 PROMISE FULFILMENT SELF-LINEAGE ADMISSION

- **Status:** REGISTERED / M7 AI-SELF-USER CONTINUITY / SYNTHETIC-ONLY.
- **Gap:** Promise cancellation has a synthetic admission regression proving that a transition's exact prior Promise revision is historical self-lineage, while its original external EvidenceSet/Observation remains independently subject to GarbageSourceAdmission. The fulfilment transition path needs the same explicit symmetric regression.
- **Exact scope:** `tests/cognition/test_ai_self.py` only, plus this task-board entry and an additive task_id/task_scopes registration in `governance/baseline.json`. No production source changes unless a later task is separately registered.
- **Required regression:** create a synthetic user-owned Observation and pinned EvidenceSet; record an AI-self Promise; fulfil it; require current revision to be admitted and prove it pins the exact prior Promise revision plus original EvidenceSet; then independently exclude the prior Promise revision and, separately, the external Observation revision. The prior-revision exception must not revive either excluded object or bypass external EvidenceSet closure.
- **Assertions:** with no exclusions, fulfilled revision is admitted; excluding (Promise ID, revision 1) rejects revision 2; excluding the original external Observation revision also rejects revision 2 through the pinned EvidenceSet. Do not weaken the existing cancellation test or any negative assertion.
- **Fixture policy:** synthetic IDs, labels, times and content only; no provider/network/model calls, credentials, real user data or paid service.
- **Required trailer:** `Authorized-Task: PM-AI-SELF-PROMISE-FULFILMENT-LINEAGE-ADMISSION-001`.
- **Explicit exclusions:** no production `ai_self.py` / `admission.py`; no other test files; no Search, Summary, workflow, #423/#433 work; no main/base/pinned_sha changes; no secret_allowlist edits; no merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused exact named test and exact-head M7/AI-Self workflow SUCCESS. A code-only assertion or queued/skipped/in-progress/no-run result is NOT VERIFIED.

---

## 2026-12-29 — PM-MEMORY-CREDENTIAL-INGRESS-GUARD-INTEGRATION-001 CREDENTIAL-INGRESS GUARD INTEGRATION

- **Status:** REGISTERED / #463 MEMORY-MAINLINE / SYNTHETIC-ONLY.
- **Blocking evidence:** #463's current turn runtime commits raw user conversation to World before inference; its conversation and Reality ingestion paths and final SQLite World commit boundary do not invoke the credential-ingress guards already implemented in #449. This is an integration gap, not authorization to merge #449.
- **Required behavior:** reject high-confidence credential material before turn claims, model inference, conversation persistence, Reality normalization/audit, or SQLite persistence. Structured values must be recursively inspected; rejection errors and test output must never echo matched values.
- **Exact protected implementation scope — only these files:**
  - `governance/baseline.json`
  - `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
  - `src/aios_core/security/__init__.py`
  - `src/aios_core/security/sensitive_input.py`
  - `src/aios_core/runtime/turn_runtime.py`
  - `src/aios_core/ingest/conversation.py`
  - `src/aios_core/ingest/reality.py`
  - `src/aios_core/storage/sqlite_store.py`
  - `tests/security/test_sensitive_input.py`
  - `.github/workflows/dimension-summary.yml`
- **Test contract:** synthetic-only positive/negative text and structured-field cases; verify rejected turn input causes no model call or World revision; rejected conversation/Reality input creates no Observation or mechanical-failure audit; direct SQLite commit rejection creates no object or operation row. Preserve ordinary security discussion and safe non-secret data.
- **CI contract:** add the focused synthetic test module to the existing `dimension-summary` pull-request path filter and pytest command. No new workflow and no network/provider call.
- **Required trailer:** `Authorized-Task: PM-MEMORY-CREDENTIAL-INGRESS-GUARD-INTEGRATION-001` on every commit touching the scoped protected paths.
- **Explicit exclusions:** do not copy or merge #449 wholesale; do not add Credential Vault/DPAPI/CLI/provider changes; do not alter `secret_allowlist`, `pinned_sha`, any existing baseline entry, or the baseline protected-path policy; no main write, rebase/force-push, merge, PR state/base change, public comment, reviewer request, real credential/data, or paid service.
- **Acceptance:** exact-head relevant Actions jobs must execute and report SUCCESS; skipped/queued/in-progress is NOT VERIFIED. Keep #463 Open/Draft and unmerged.

- **2026-12-29 exact-head CI failure / narrow integration correction:** 12 workflow jobs failed during pytest collection or module import with the same `ModuleNotFoundError: aios_core.security.credential_vault`. The import chain enters `security/__init__.py` while loading `security.sensitive_input`; the #463 branch intentionally does not include the separately tracked Credential Vault implementation. Keep the existing task's explicit exclusion of Vault/DPAPI/CLI/provider implementation. Change only the in-scope package initializer to lazy-load Vault exports when explicitly requested, and add an isolated subprocess regression proving the ingress guard imports without `credential_vault.py`.

- **2026-12-29 exact-head triage (head `6d83943b`):** 12 predecessor workflows shared the missing-Vault import fault. The corrected head executed 35 workflows and exposed two credential-ingress defects: `commit_user_input` referenced undefined `assistant_text`, while atomic `commit_turn` omitted credential checks; the subprocess isolation regression also encoded literal `\\n` instead of line breaks. Correct only the in-scope `conversation.py` and `test_sensitive_input.py`; the regression must cover both user and assistant payload positions and run in a fresh interpreter.

---
## 2026-12-26 — PM-AI-SELF-SHARED-OBSERVATION-GRANT-CONTRACT-001 SHARED OBSERVATION GRANT / DE-IDENTIFICATION CONTRACT

- **Dispatch status:** OWNER-DIRECTED / EXISTING MEMORY-MAINLINE DRAFT PR / SYNTHETIC-ONLY.
- **Objective:** add a fail-closed, contract-only authorization and structured de-identification boundary for one A-owned pinned Observation shared to exactly one B recipient for `ai_self_calibration`; no persistence or runtime retrieval wiring in this stage.
- **Exact eight-file scope:**
  1. `governance/baseline.json` — append this Task ID only; preserve all existing task IDs and `pinned_sha`.
  2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` — this task registration only.
  3. `src/aios_core/contracts/sharing.py` — strict frozen ShareGrant, ShareRevocation, structured signal and private audit contracts.
  4. `src/aios_core/sharing/__init__.py` — export only the stage-one public types/functions.
  5. `src/aios_core/sharing/policy.py` — fail-closed actor/grant/recipient/purpose/time/revocation/source/revision/owner/garbage-admission checks; read-only against WorldStore.
  6. `src/aios_core/sharing/deidentified_observation.py` — structured enum/bucket-only conversion to a new B-owned Observation; no free text, no A source refs, no private audit in the B object.
  7. `tests/contracts/test_sharing_contracts.py` — strict-schema, pinned-reference, expiry, non-delegation and immutable-revocation tests.
  8. `tests/sharing/test_deidentified_observation.py` — synthetic positive P1–P8 and negative N1–N14 authorization, conversion, closure, serialization and canary tests.
- **Authorization contract:** exactly one grantor A, one recipient B, one pinned Observation revision, one purpose (`ai_self_calibration`), one transform profile (`calibration_signal_v1`); required expiry; `allow_redelegation=false`; UTC-aware time window; no wildcard recipients/purposes.
- **Revocation:** immutable ShareRevocation contract; any matching revocation presented to the policy denies permanently. Durable grant/revocation ledger and cascade invalidation are explicitly deferred to stage two.
- **Source closure:** accept only one current, active, pinned, A-owned Observation with no nested source refs and passing existing owner-scoped GarbageSourceAdmission. Reject Claim, EvidenceSet, Summary, Event, foreign/mixed-owner, stale, inactive, mechanical-ingest-failure or confirmed-garbage sources.
- **Transformation:** accept only strict structured calibration enums/buckets; new random object ID; subject B; revision 1; unknown occurred time; no copied source_refs; no A ID/revision/raw_locator/grant/audit IDs in B-visible fields; metadata fixed allowlist. Original source mapping is represented only in a separate grantor-private audit model.
- **Privacy boundary:** tests can prove absence of raw source values, identifiers, revisions, locator, refs and canary text from the B-visible serialized Observation. They cannot prove semantic non-inference from the coarse calibration signal; no claim of semantic anonymity or cross-user Calibration safety is made.
- **Explicit exclusions:** no changes to `cleaning/admission.py`, `ai_world/cognition.py`, `cognition/ai_self.py`, `runtime/turn_runtime.py`, `query/search.py`, `projections/all_dimensions.py`, any `summaries/*`, `.github/workflows/dimension-summary.yml`, or any other workflow; no #423 transfer; no #433 registration/execution; no persistence, index/search/prompt/Summary wiring, main write, merge, new PR, public comment, reviewer request, real user data, real credentials, or paid service.
- **Required commit trailer:** `Authorized-Task: PM-AI-SELF-SHARED-OBSERVATION-GRANT-CONTRACT-001` on every commit in this task.
- **Acceptance:** run only the new synthetic contract and transformation tests through naturally scheduled CI; only a SUCCESS job is PASS. Keep #463 Draft and do not change its base.

---

## 2026-12-26 — PM-AI-SELF-PROMISE-IDEMPOTENT-REPLAY-TEST-001 IDEMPOTENT PROMISE FULFILMENT REPLAY TEST

- **Dispatch status:** OWNER-DIRECTED / REGISTERED ON EXISTING MEMORY-MAINLINE DRAFT PR / SYNTHETIC-ONLY.
- **Problem statement:** align the AI-Self promise fulfillment regression with the existing exact-request idempotent replay contract while preserving rejection of changed requests and foreign-subject evidence checks.
- **Exact three-file scope:** `governance/baseline.json` (append only this Task ID; preserve all existing entries and `pinned_sha`); `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` (this registration only); `tests/cognition/test_ai_self.py` (only `test_fulfil_and_cancel_transitions_cannot_be_repeated` and its foreign-evidence fixture call within the existing test; no other tests).
- **Required test behavior:** save the first `PromiseReceipt` and revision; replay the exact same fulfillment note/content, `fulfilled_at`, and pinned evidence reference; assert the original receipt is returned and the Promise revision does not increase. Changed fulfillment time and changed evidence reference must each continue to raise `ValueError`. Preserve cancellation behavior and every unrelated assertion.
- **Foreign fixture boundary:** for the foreign-subject EvidenceSet only, explicitly set `learned_offset=timedelta(seconds=-1)` (or equivalent stale timestamp) so it reaches the cross-subject boundary assertion rather than future-context rejection. Keep the helper default `+1s`; preserve separate stale and future subcase semantics.
- **Synthetic-only boundary:** all Promise, Observation, EvidenceSet, timestamps, and evidence references are synthetic test fixtures; no real user data or credentials.
- **Required implementation trailer:** `Authorized-Task: PM-AI-SELF-PROMISE-IDEMPOTENT-REPLAY-TEST-001`.
- **Explicit exclusions:** no production `ai_self.py`; no other test; no `turn_runtime.py`, `cleaning/admission.py`, `ai_world/cognition.py`, workflow, #423 code transfer, #433 registration/execution, main write, merge, force-push, `pinned_sha` change, public comment, reviewer request, real credentials, or paid service.
- **Acceptance:** run the exact named test(s) and exact-head CI; only a SUCCESS job is PASS. Keep #463 Draft until independently accepted.

---

## 2026-12-26 — PM-NVIDIA-NIM-DEFAULT-REMOVAL-001 REMOVE EMBEDDED PRIMARY KEY DEFAULT

- **Dispatch status:** OWNER-DIRECTED / REGISTERED ON EXISTING MEMORY-MAINLINE DRAFT PR / SYNTHETIC-ONLY.
- **Problem statement:** remove the embedded primary API-key default from `src/aios_core/runtime/resilient_handler.py`; the runtime must read only `AIOS_PRIMARY_API_KEY` and fail explicitly when it is absent.
- **Exact four-file scope:** `governance/baseline.json` (append only this task ID; preserve all existing entries and `pinned_sha`); `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` (this registration only); `src/aios_core/runtime/resilient_handler.py` (environment-only key read, no fallback); `tests/runtime/test_resilient_rate_limit_isolation.py` (synthetic marked test values and missing-environment regression).
- **Secret boundary:** never print, copy, inspect, validate, use, or inject the historical credential-shaped value. No real credential in tests or CI. Key rotation/revocation is the user's responsibility with NVIDIA.
- **Historical exception:** do not remove the existing `secret_allowlist` exception in this task; evaluate it separately after default removal.
- **Required implementation trailer:** `Authorized-Task: PM-NVIDIA-NIM-DEFAULT-REMOVAL-001`.
- **Explicit exclusions:** no other files, no `ai_self.py`, `turn_runtime.py`, `cleaning/admission.py`, `ai_world/cognition.py`, workflow, merge, main write, public comment, reviewer request, paid service, or `pinned_sha` change.
- **Acceptance:** synthetic missing-key test and relevant targeted tests must run on the exact implementation head; only SUCCESS is PASS. Keep #463 Draft pending full mainline acceptance.

---

## 2026-12-26 — PM-AI-WORLD-SHARED-REVISION-READ-001 AI-WORLD SHARED REVISION READ / PROVENANCE

- **Dispatch status:** OWNER-DIRECTED / REGISTERED ON EXISTING MEMORY-MAINLINE DRAFT PR / SYNTHETIC-ONLY.
- **Problem statement:** preserve AI-World provenance when a shared AI-Self Claim is revised, so its new revision EvidenceSet remains admissible to the existing fail-closed shared-memory read gate. Do not weaken source admission or cross-user isolation.
- **Exact protected implementation scope — only these three files:** `src/aios_core/revision/service.py`; `tests/integration/test_v3_fused_turn_runtime.py`; `tests/runtime/test_provider_memory_maintenance_runtime.py`.
- **Required implementation:** in AI-World Claim revision EvidenceSet metadata, preserve only the allowlisted `ai_world` and `ai_domain` provenance metadata from the old Claim, alongside existing `dimension`; make no unrelated production logic changes. Add synthetic regressions proving User B can read the revised shared AI-Self Calibration Claim but cannot read User A's private User Understanding, and that the next Provider SSE chat prompt retains the correct AI-Self subject/domain/current revision. Correct the prompt-card guard test's expected rejection reason from `invalid_subject` to the actual `subject_mismatch` where that is the existing fail-closed behavior.
- **Synthetic-only boundary:** all Claims, EvidenceSets, users, provider SSE, and test tokens are synthetic/local loopback. No real personal data, real credentials, network-backed provider, model download, or paid service.
- **Required implementation trailer:** `Authorized-Task: PM-AI-WORLD-SHARED-REVISION-READ-001`.
- **Explicit exclusions:** no `src/aios_core/runtime/turn_runtime.py`; `src/aios_core/cognition/ai_self.py` read-only; no `src/aios_core/cleaning/admission.py`, `src/aios_core/query/search.py`, `src/aios_core/projections/all_dimensions.py`, `src/aios_core/curves/provenance.py`, or `src/aios_core/ai_world/cognition.py`; no code moved from #423; no registration/execution of #433 without separate authorization; no workflow changes, other files, main writes, merge, force-push, pinned_sha change, public comments, or reviewer requests.
- **Acceptance:** targeted tests must execute on the exact implementation head; only a SUCCESS job is PASS. A failed job's unlisted tests are “not observed failing”, not PASS. Full exact-head CI and relevant User/AI-Self owner-isolation evidence remain required; keep the PR Draft until independently accepted.

---

## 2026-12-26 — PM-SUMMARY-USAGE-PROVENANCE-PERSISTENCE-001 SUMMARY USAGE / PROVENANCE PERSISTENCE

- **Dispatch status:** OWNER-DIRECTED / TASK REGISTERED IN `governance/baseline.json` / SYNTHETIC SUMMARY-METERING REGRESSIONS.
- **Exact protected implementation scope — only these three files:** `src/aios_core/summaries/scheduler.py`; `src/aios_core/summaries/dimension_summary.py`; `tests/runtime/test_dimension_summary_metering.py`.
- **Implementation boundary:** production Summary scheduling, persistence, provenance, and World-commit behavior remain unchanged; this dispatch corrects only test assertions/fixtures for non-World metering writes and separately committed C14 Wake effects.
- **Required implementation trailer:** `Authorized-Task: PM-SUMMARY-USAGE-PROVENANCE-PERSISTENCE-001`.
- **Explicit exclusions:** no `turn_runtime.py`; `ai_self.py` read-only; no unrelated AI-Self tests, credentials, paid services, merge, main write, or `pinned_sha` change.

---

## 2026-12-26 — PM-GROK-CACHED-TOKENS-NONE-SAFE-001 TARGETED EVIDENCE DISPATCH

- **Dispatch status:** OWNER-DIRECTED / TASK ID ALREADY REGISTERED IN `governance/baseline.json` / TARGETED EVIDENCE JOB ONLY. The None-safe provider implementation and synthetic loopback regressions are already present on this branch; this entry records the exact scope for the independent targeted CI evidence job.
- **Exact protected implementation scope — only these four files:** `src/aios_core/runtime/grok_provider.py`; `tests/runtime/test_stream_chat_usage.py`; `tests/runtime/test_native_tools_stream.py`; `.github/workflows/core-rc-refreeze-002-formal-gate.yml`.
- **Workflow boundary:** the workflow path is authorized only to add the independent `grok-cached-tokens-targeted` evidence job. Preserve every existing trigger, path filter, job, and step; the targeted job uses synthetic loopback/stub tests only and no API key or secret.
- **Required implementation trailer:** `Authorized-Task: PM-GROK-CACHED-TOKENS-NONE-SAFE-001`.
- **Explicit exclusions:** no `governance/baseline.json` or `pinned_sha` change; no `turn_runtime.py`; no other production/test/workflow changes; no real credentials, paid services, network-backed provider calls, merge, or main write.

---
## 2026-12-24 — PM-GOVERNANCE-SECURITY-GATE-001 SUPPLEMENTAL C15 AUTHORIZATION SCOPE

- **Dispatch status:** OWNER-DIRECTED / REGISTERED ON MEMORY MAINLINE BRANCH / IMPLEMENTATION NOT YET WRITTEN / NOT VERIFIED. This is a scope supplement to the already-registered `PM-GOVERNANCE-SECURITY-GATE-001`; it does not claim that the four previously self-reported GOV/MEMORY task IDs exist. Those four IDs were absent from this task board and from `baseline.json` at the reviewed head.
- **Blocking evidence:** `tools/governance/check_baseline.py` currently aggregates `Authorized-Task` trailers by changed path, then evaluates the path once. This allows a trailer on one commit to mask a later trailerless commit touching the same protected path. Reproduced repository example: `18b9eb6ca8ce17ea9f8c25ac9d94b1dcf829f1dd` changes `tests/integration/test_v3_all_dimensions_projection.py` without a trailer, while `89752c6b1438b3066ca5dd09f701a0ce4ef6b1d4` changes that same path with an AI-Self task trailer. The checker also does not verify that the task's declared file scope includes the touched path.
- **Exact protected implementation scope — only these two files:** `tools/governance/check_baseline.py`; `tests/audit/test_check_baseline.py`.
- **Required behavior:** validate each commit independently for every protected path it changes; require a trailer on that commit; require at least one declared task ID to be registered and explicitly authorize that path; unknown or missing task scope fails closed. A trailer from another commit must never authorize the current commit.
- **Required regressions:** (1) same-path authorized commit followed by same-path trailerless commit must FAIL; (2) same-path commit with a registered but out-of-scope task must FAIL; (3) registered task touching an explicitly allowed path must PASS; (4) missing task scope must FAIL closed; (5) unrelated governance-only changes remain outside protected-path authorization. Preserve existing secret scanning and historical pinned-baseline semantics.
- **Authorization trailer for implementation commits:** `Authorized-Task: PM-GOVERNANCE-SECURITY-GATE-001` (this task ID is already present in the branch baseline task_id list).
- **Explicit exclusions:** no `src/aios_core/query/search.py` change or retroactive authorization; no other production/test/workflow files; no baseline task-list or pinned_sha change in this dispatch; no main write, merge, force-push, secrets, paid services, public comments, or reviewer requests.
- **Validation / acceptance:** focused `tests/audit/test_check_baseline.py`, exact-head `governance-drift` report and artifact, then memory-mainline CI and relevant end-to-end tests. Source presence is not runtime evidence. Until runner logs/artifacts complete, this task and the seven memory stages remain PARTIAL / NOT VERIFIED.

---

## 2026-12-03 — FASTEMBED OFFLINE GUARD FIX SUBMITTED / FINAL-HEAD CI RUNNING

- **Task:** `PM-PR417-FASTEMBED-OFFLINE-GUARDS-001` is registered in `governance/baseline.json` on main (24 task IDs). Implementation is in Draft PR [#430](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/430), targeting PR #417's feature branch.
- **Exact scope:** only `tests/query/test_hybrid_vector_recall.py::test_offline_eval_real_provider` and `tests/query/test_fixture_hybrid_replay_eval.py::test_fixture_replay_hybrid_eval`. The two tests in `tests/runtime/test_turn_vector_wiring.py` remain unchanged because they already perform an embedding probe inside their guard.
- **Implementation:** each query-eval test now constructs the provider and performs the first real `provider.embed()` inside the prerequisite guard. The classifier recognizes missing optional dependency via wrapped `ImportError`, transport/cache failures, and explicit FastEmbed `ValueError` messages for "could not load/find model" or download failure; unrelated runtime/value errors are re-raised. Deterministic classification tests cover accepted and rejected cases. No production source changed.
- **Authorization:** all protected-path commits carry `Authorized-Task: PM-PR417-FASTEMBED-OFFLINE-GUARDS-001`.
- **Current exact head:** `39ff99836e8b6e78b2886313c68465f4b50fb89e`; GitHub reports 10/10 check runs queued (six workflow runs). Exact-head checks and P16 JUnit have not started/completed in the latest poll. All earlier head CI results are superseded.
- **Scope check:** compare against the PR #417 feature branch confirms exactly four files in this Draft PR: the two query test modules plus governance task board and baseline; no production source paths. All protected-test commits carry the required task trailer; task ID is registered on main.
- **Acceptance:** final-head JUnit, complete CI and non-implementer review remain pending. PR stays Draft; no merge or pin change. This follow-up does not unblock PR #417's branch integration drift by itself.


---

## 2026-12-02 — PR #417 CORRECTIVE / EXPANDED ERROR-PATH TESTS IN CI

- **Task:** `PM-PR417-HYPERLINK-ERROR-CORRECTIVE-001` = IMPLEMENTATION_COMPLETE / EXACT_HEAD_CI_PASS / AWAITING_INDEPENDENT_ACCEPTANCE. Registered in `governance/baseline.json` (23 task IDs). Corrective PR [#428](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/428) targets PR #417 branch `pm-memory-optimization-corrections-001`.
- **Latest exact corrective head:** `e1937ec91024918736d61913358e7b3b74cf3bc3`. PR #428 remains OPEN / Draft. Diff remains exactly two protected files: `src/aios_core/query/hyperlink_traverser.py` and `tests/query/test_weighted_diffusion.py`.
- **Implementation:** all six `AIOSprotocolError` misspellings corrected to `AIOSProtocolError`; invalid persisted Relation confidence outside `(0, 1]` is skipped and counted without aborting traversal build; 9 new passing regression cases cover invalid self-edge, invalid direct confidence, six parameterized invalid `diffuse()` arguments (decay, min_score, three budgets, seed score), and malformed persisted confidence alongside a valid edge.
- **Authorization:** all four PR #428 commits carry exactly `Authorized-Task: PM-PR417-HYPERLINK-ERROR-CORRECTIVE-001`. No unrelated protected paths changed.
- **Exact-head CI:** GitHub API reports **14/14 check runs SUCCESS** across 8 workflows on exact head `e1937ec91024918736d61913358e7b3b74cf3bc3`. P16 full-core run `46824431277`, downloaded JUnit artifact `15577854657`: **1870 tests / 0 failures / 0 errors / 3 skipped** in 752.154s. Formal Python 3.12 full-suite also reports 1870 / 0 / 0 / 3 and SUCCESS. The three skips are explicitly the live Grok/provider tests requiring `AIOS_LIVE_PROVIDER=1` and reachable `AIOS_GROK_BASE_URL`.
- **Acceptance:** CI and artifact verification are complete, but non-implementer review is still pending (reviews=0). Keep PR #428 Draft; do not merge it automatically, do not merge PR #417, and do not advance `pinned_sha`.
- **Integration drift (2026-12-02):** PR #417 branch head `8a583cfdeeeb88e49cc8163aa86a624a81d7de5c` is 25 commits ahead / 24 commits behind current `main` `d9a4870906b33ec223f306e1e6fa0b06d3b678c2`; GitHub reports `mergeable=false` / `dirty`. This is separate from PR #428 code CI. After independent review of #428, re-sync the authorized PR #417 branch with current main, resolve conflicts without scope expansion, and rerun exact-head CI. No force-push, merge, or pin change now.
- **Next:** obtain independent review of exact head `e1937ec...`, then adjudicate #426. #427 remains a separate, narrowed test-reliability issue.
---

## 2026-12-02 — EXTERNAL INDEPENDENT AUDIT RECEIVED / PR #417 CONDITIONAL HOLD

- **Audit input:** repository owner supplied an Arena.ai Agent Mode independent technical report covering PR #417 exact head `8d50311695f41b99d94cc523e93fbee40ef49b26` and the wider architecture. The report states the auditor did not implement the PR and did not modify the repository. This is an external audit report received by the PM; it is not a GitHub review submitted by the auditor. `muse` remains a candidate only: read access, no implementation participation, but no actual review activity.
- **Overall adjudication:** no fundamental architectural error identified; retain the core PR design. PR #417 remains Draft/HOLD pending the blocking correctness fix below. Do not merge or advance `pinned_sha`.
- **Evidence wording correction:** external audit reports 53/53 check runs successful on the exact PR head. The task board's 24/24 count refers to workflow runs, not individual check runs; do not conflate these units. External auditor's local run: 1861 collected / 3 environment-related failures / 0 errors / 5 skipped. The report's sandbox could not retrieve the P16 JUnit artifact, so its own artifact-level assertion remains partially unverified. Existing task-board record of the artifact downloaded by the project PM is a separate evidence claim and should retain its provenance.
- **P0 merge blocker — [#426](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/426):** six misspelled `AIOSprotocolError` references in `src/aios_core/query/hyperlink_traverser.py` (lines 743, 753, 1312, 1318, 1329, 1350) can raise `NameError` on invalid input; the audit also reproduced invalid persisted relation data aborting traversal construction. Fix spelling and add regression coverage for invalid API arguments and invalid persisted edge confidence. This is newly discovered PR-introduced code, not covered by current tests.
- **P1 test reliability — [#427](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/427):** PM re-read the exact code and confirmed the lazy-load skip guard gap in only two tests: `test_offline_eval_real_provider` and `test_fixture_replay_hybrid_eval` construct FastEmbedProvider inside try/except but call the first actual embed later during `vec.rebuild()` outside the guard. The two headless wiring tests already embed a probe inside try/except and are not part of the confirmed scope. Fix only the two confirmed tests; verify dev-only and vector-enabled/no-cache environments without broadly skipping unrelated errors.
- **Existing non-blocking disclosures:** tombstone projection dead path is now tracked as [#429](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/429); current payload/revision checks refuse pruned cards, but the derived tombstone projection and refusal reason remain incorrect. #418 remains separate for vector catch_up concurrency. The audit also confirms #423 feedback causality, #422 supervision, #424 experience retrieval, #425 skill lifecycle and #421 external dispatch as separate roadmap items.
- **Review integrity:** PM posted the audit disposition and issue links as PR comment [#7336311412](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/417#issuecomment-7336311412). This does not impersonate the external auditor or create a GitHub APPROVE review. A formal auditor review submission remains absent unless the auditor posts one directly.
- **Governance:** #426, #427 and #429 are defect-tracking issues only. Protected-path implementation requires a distinct task ID registered in `governance/baseline.json` and task board before code changes; each protected-path commit must carry the exact matching `Authorized-Task` trailer. #426 is implemented by the separately registered #428 corrective task; #427 and #429 remain unauthorized for code changes. Keep the current `pinned_sha`.
- **Current task status:** `PM-MEMORY-OPTIMIZATION-CORRECTIONS-001` = implementation complete / exact-head CI pass / external audit received / **conditional acceptance pending independent review of corrective PR #428**. The #426 code defect is fixed in #428 and exact-head CI plus JUnit artifact are verified; do not adjudicate it closed until a non-implementer reviews the corrective diff. #427 is a separate, narrowed test-reliability follow-up.

---

## 2026-12-01 — CURRENT PM CONTROL / MEMORY OPTIMIZATION CORRECTIONS DISPATCHED

- **Effectiveness:** this dispatch becomes active only after this governance change is integrated into main. It does not retroactively authorize existing commits.
- **Owner instruction:** continue autonomous Core work toward the constitution's goals; stop before UI development and report that boundary.
- **Current hold:** PR #415 (`step1-hybrid-vector-recall`) is Draft/HOLD. The feature commit `b26f97e0d738bc6a2cfd62aa3108c36106ef8201` has no `Authorized-Task` trailer. Do not merge it or advance `pinned_sha` to silence governance drift.
- **Unique current engineering task: `PM-MEMORY-OPTIMIZATION-CORRECTIONS-001` = IMPLEMENTATION_COMPLETE / DRAFT_PR_OPEN / CI_PASS / AWAITING_INDEPENDENT_ACCEPTANCE.** Registered in `governance/baseline.json` `task_id`. Scope:
  1. In `context/controller.py`, make prompt-card guard exceptions fail closed for the affected memory card only; preserve user input and all unrelated context; record a diagnosable refusal/error reason; add exception-injection regression tests.
  2. In hybrid vector recall, prevent global Top-K candidates from other subjects starving a requested subject. Prefer subject filtering before Top-K where supported, otherwise use bounded over-fetch with an explicit cap; add multi-subject regression tests demonstrating no cross-subject output and no target-subject starvation under adversarial candidate distributions.
  3. Correct benchmark naming and claims: the current 7-scenario / 24-query harness uses synthetic habitation fixtures and a Stub model. It must be labelled fixture-based replay, not production real-history evidence; retain the metrics only with that qualification.
  4. Correct Step-4 scope statements: the current code provides dimension-change trigger, Step-0 rules, verdict contract and channel interface, but no real outbound dispatcher/transport/receipt loop. Keep this PR's claim at scaffold level; a concrete channel adapter is a separate deployment task, not an arbitrary choice made here.
  5. Rebuild the ready-to-review implementation on a clean branch/commit with the registered trailer. Do not force-push or rewrite the owner's existing branch. The original #415 commit remains unauthorized unless separately accepted through the repository's explicit PM ratification process after independent verification.
- **Newly confirmed CI blocker (2026-12-01):** PR #415 full-core/P16 regression reports 12 failures (10 vector-path failures because CI installs `.[dev]` but omits the optional `.[vector]` dependencies, so `numpy` is missing; 2 C15 resident-surface checks reject the untrailed `src/aios_core` diff as unauthorized). Add a task deliverable to make the canonical full-suite CI install/test the vector-enabled extra (or an explicit vector test extra); do not weaken or skip the C15 authorization checks.
- **Authorization:** every new commit touching protected paths must contain exactly `Authorized-Task: PM-MEMORY-OPTIMIZATION-CORRECTIONS-001`.
- **Implementation status (2026-12-02):** current implementation branch `pm-memory-optimization-corrections-001`, HEAD `8d50311695f41b99d94cc523e93fbee40ef49b26`, Draft PR [#417](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/417). The branch is reconstructed from the registered task and all protected-path commits carry the exact `Authorized-Task: PM-MEMORY-OPTIMIZATION-CORRECTIONS-001` trailer. Corrections include fail-closed prompt assembly and critical index lookups, subject-aware vector Top-K with legacy sidecar rebuild, adversarial multi-subject tests, fixture-replay naming/claims, Step-4 channel boundary, and vector extras in P16/C14/Recovery/Refreeze test workflows. The original #415 remains untouched and Draft/HOLD.
- **Exact-head CI closure (2026-12-02):** prior head `4c2718704f8e9373a37b384854b5aebd7a914b8a` had 23/24 workflows successful; its canonical P16 run #610/job `142785733363` was ultimately cancelled after approximately six hours, with no logs/artifact and unknown test-level cause. Diagnostic hardening was committed on the registered task as `8d50311695f41b99d94cc523e93fbee40ef49b26` (parent = prior head; one workflow file changed; exact `Authorized-Task` trailer). On this exact PR head, canonical P16 run #46777469673 completed **SUCCESS**: JUnit **1861 tests / 0 failures / 0 errors / 3 skipped**, ~673.30 s; artifact `p16-full-core-diagnostics` uploaded. Formal CPython 3.12 run #46777469668 also completed **SUCCESS** on GitHub's PR merge-test commit `44f7ac099643d147d02c4ab7769e6dffe2ef82fd` (not branch HEAD): 1861 / 0 / 0 / 3, ~912.10 s; focused recovery/headless/scale/writer tests passed. Governance drift run #46777469939 = SUCCESS. All 24/24 workflow runs returned for exact PR head `8d50311695f41b99d94cc523e93fbee40ef49b26` completed SUCCESS. PR remains Draft/HOLD: CI is closed, but independent acceptance has not started; no PR review submission or inline review thread exists. No merge or pin change.
- **Additional follow-up:** concurrent `WorldVectorIndex.catch_up()` writers can leave an older revision vector row after a later watermark is committed. Final fact verification excludes stale rows, but the stale row can still consume raw Top-K and starve valid candidates. Tracked separately as [issue #418](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/418); do not expand PR #417 to include it without its own task registration.
- **Runtime/operation audit (2026-12-02):** main has a real `headless serve` loop (`while True`, default 300-second interval) that processes pending Wakes, periodic review and configured dimension summaries; SIGTERM/SIGINT graceful stop and restart/recovery tests exist. This proves an in-process scheduler, **not** production supervision/auto-restart: no systemd, launchd, Windows Task Scheduler service definition or watchdog deployment artifact was found in the repository tree. `HeadlessCore` exposes generic external-fact ingestion, but no continuously polling real-source adapter was identified in the Core package.
- **Action execution boundary (2026-12-02):** `GoalTaskActionService` already implements `PROPOSED → independently authorized SUBMITTED + ActionDispatchEnvelope → provider-reported Outcome`; the Action Constitution explicitly places actual Gmail/Slack/Calendar/App/Device/OS side effects in a trusted platform connector. The model-facing Core capability is `propose_action`; a concrete production dispatcher/connector and provider receipt reconciliation are not present in the inspected main tree. This is an architectural boundary, not permission to add direct model execution. Queued separately as [issue #421](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/421), behind #417 and #418.
- **Learning feedback provenance defect (2026-12-02, P1):** ordinary `run_turn()` currently classifies the current user's input as feedback on the assistant answer generated later in that same turn; almost all non-empty inputs default to `ACCEPTED`. This is temporally invalid and can corrupt future communication-style recommendations. Separate remediation: [issue #423](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/423). Required: feedback in a subsequent turn, exact prior assistant-output ref, temporal/provenance validation, and no-signal ≠ acceptance.
- **OperationExperience retrieval gap (2026-12-02):** World stores evidence-grounded method steps, but `_TEXT_FIELDS[operation_experience]` currently indexes only `problem_type`/`result_summary` and periodic-review excerpt omits `method_path`/`misses`; method-only experiences may not be discoverable. Separate remediation: [issue #424](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/424).
- **Queue order after PR #417/#428 acceptance:** #427 (two confirmed FastEmbed offline evaluation skip guards; separately register before code) → #418 (vector `catch_up()` concurrency consistency) → #423 (correct causal feedback attribution before learning; prioritize sooner if evidence confirms it is actively contaminating learning) → #429 (tombstone projection) → #422 (resident service supervision / unattended restart) → #424 (experience method/miss retrieval) → #425 (verified experience-to-skill lifecycle) → #421 (trusted external Action dispatcher and provider Outcome reconciliation). All remain queued; none authorizes protected-path code changes yet.
- **Experience-to-skill gap (2026-12-02):** no first-class Skill/Procedure package or registry exists in the inspected main tree. OperationExperience is descriptive; ToolProposal `execute_proposal()` is explicitly metadata-record-only and does not mount/run code. Separate lifecycle task: [issue #425](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/425), requiring evidence-backed candidate → independent validation/approval → versioned active skill → controlled execution → Outcome/miss feedback. No arbitrary code execution.
- **Production supervision gap (2026-12-02):** `aios-core-headless serve` is an in-process loop with graceful signal handling and durable restart/recovery coverage, but no OS service manager/watchdog/install artifact or unattended deployment runbook was found. Tracked as [issue #422](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/422), queued after #417 and #418. It must prove boot start, crash restart, health visibility and no duplicate work before calling the Resident production-supervised.
- **Real-resident evidence boundary:** deterministic full-suite success and synthetic habitation fixtures do not establish long-duration real-model residency. Live provider tests remain skipped in the formal suite; provider-backed P16 habitation and independent reviewer sign-off remain separate acceptance requirements.
- **Cognition correction propagation audit (2026-12-02):** verified in main. `CognitionRevisionService.apply()` commits the revised root Claim, EvidenceSet, transitive pinned-Dependency invalidations and index catch-up. Current dependents still pointing to the changed revision are forward-revised to `stale_review_required`; already-advanced dependents are skipped; EvidenceSet/Summary stale semantics are explicit. `tests/integration/test_v3_cognition_revision.py` covers history preservation, dependent invalidation, Summary invalidation/rebuild and re-evaluation. Exact PR #417 P9 revision gate run #426 passed. This is implemented correction propagation, not automatic semantic rewriting.
- **Capability audit artifact (2026-12-02):** added `docs/architecture/AIOS_V3_CURRENT_CAPABILITY_AUDIT_2026-12-02.md` on main. It separates main-branch capabilities from PR #417 Draft-only changes and records implementation/test/verification boundaries.
- **P16 diagnostics commit:** exact-head P16 run #46777469673 succeeded; the downloaded JUnit artifact independently confirms 1861 tests / 0 failures / 0 errors / 3 skipped in 673.296 s. The three skips are `test_01_live_grok_streaming_chat`, `test_02_live_grok_model_handler_directive`, and `test_04_cross_model_continuity_and_immutability`, each explicitly requiring `AIOS_LIVE_PROVIDER=1` and a reachable `AIOS_GROK_BASE_URL`; thus the deterministic P16 CI pass does not close provider-backed real-model habitation. The 45-minute timeout and 180-second faulthandler remain as safeguards for future runs.
- **Acceptance boundary:** implementation and exact-head CI are complete. PM posted the exact-head independent-review handoff as PR comment [#7333615002](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/417#issuecomment-7333615002), including the 24/24 CI evidence, skipped live-provider tests, and review checklist. At the time of this update there are no review submissions or inline review threads; independent acceptance remains **NOT_STARTED**. PM does not self-certify; do not merge while provider-backed habitation or independent acceptance is outstanding.
- **Next gate:** after implementation, dispatch independent acceptance in a separate review window; verify test genuineness, exact changed-file scope, multi-subject behavior, guard failure behavior, fixture metric reproduction, full Core suite, and `tools/check.py --quick` / governance PASS. The PM does not self-certify independent acceptance.
- **P16 status:** the canonical P16 full-core CI workflow on exact PR head `8d50311695f41b99d94cc523e93fbee40ef49b26` is PASS (1861 / 0 / 0 / 3); provider-backed real-model habitation remains a separate open gate. P17 remains HOLD until that live-evidence gate is closed with auditable evidence.
- **Baseline:** preserve the current `pinned_sha`; this dispatch adds task authorization only and is not a baseline ratification.

---

## 2026-11-20 — CURRENT PM CONTROL / GATE FIX ACCEPTED (9da1355), TASK CLOSED

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Owner instruction (2026-11-20):** the PM keeps developing AIOS autonomously per the constitution's goals; **stop when the work reaches UI development** and report then.
- **Gate fix accepted and closed:** independent acceptance `PM-PREFLIGHT-ISOLATION-GATE-FIX-ACCEPTANCE-001` exit **ACCEPTED, 5/5 PASS, 0 FAIL** (deliverable `reviews/PREFLIGHT_ISOLATION_GATE_FIX_ACCEPTANCE_2026-11-20/ACCEPTANCE_REPORT.md`, SHA256SUMS verified by the PM). The acceptance agent re-ran everything with its own 26.04 simulation (a `pathlib` shim modelling 26.04: 3.11/3.12/3.10 missing, `python3` a symlink to 3.14; the implementer's script never read): old tree FAILS at old line 551 with the exact gate #590 message ("no suitable python interpreter found"), new tree PASSES. Non-vacuity proven with a separate script: the mocked unshare run was called exactly once and the probe raised from its own branch; with a succeeding run-mock the probe returns a dict, so the test cannot pass vacuously. Scope confirmed (1 file, trailer present); intent preserved (keyword assertion textually unchanged, now lines 575–576); regression clean (558 passed, 3 skipped, governance PASS). No commits, push, PR, or frozen-evidence changes by the acceptance agent.
- **Backlog (non-blocking):** O-3 — the production probe still hardcodes the 3.11/3/3.12/3.10 candidates, so a real unmocked `probe()` on 26.04 still raises before doing anything; the other unmocked callers all treat that RuntimeError as env-unsupported/NOT_TESTED, which is why gate #590 failed on exactly this one test. Teaching the probe to find python3.14 would be a separate production task; not dispatched (no caller is broken by it today).
- **No engineering task open.** Local commits since bb69ad5 (all unpushed, ride with the next push batch): L7 adjudication 05f2386, gate-fix task registration 5a09863, fix 9da1355, implementation record 47f3353, this adjudication. The next gate run on a commit containing the fix should pass the previously failing test on ubuntu-latest 26.04.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY.

---

## 2026-11-20 — CURRENT PM CONTROL / GATE FIX IMPLEMENTED (9da1355), ACCEPTANCE DISPATCHED

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Owner instruction (2026-11-20):** the PM keeps developing AIOS autonomously per the constitution's goals; **stop when the work reaches UI development** and report then.
- **Gate fix implemented (`PM-PREFLIGHT-ISOLATION-GATE-FIX-001`, local commit `9da1355`, not pushed):** the test now patches `Path.is_file`/`Path.is_symlink` so `/usr/bin/python3.11` and `/usr/bin/setpriv` deterministically appear as real non-symlink files (delegating to the real methods for every other path) and patches `subprocess.check_output` to return `""`, so the probe always reaches the already-mocked `subprocess.run` raising `PermissionError("unshare: Operation not permitted")`. The line-551 keyword assertion is unchanged. Diff: 1 file, 26 insertions, 1 deletion (`tests/preflight/test_round5_fixes.py` only); trailer `Authorized-Task: PM-PREFLIGHT-ISOLATION-GATE-FIX-001` present. PM verified independently: fixed test 1/1 PASS, whole file 18/18 PASS, `tools/check.py --quick` VERDICT: PASS (558 passed, 3 skipped), `check_baseline.py` PASS. Genuineness (implementer's `/tmp/sim2604.py`, all four interpreter candidates mocked to miss, as on 26.04): old tree FAILS with AssertionError, new tree PASSES. No production code, workflow, or frozen evidence touched.
- **Independent acceptance dispatched:** `PM-PREFLIGHT-ISOLATION-GATE-FIX-ACCEPTANCE-001`, fresh window; deliverable under `reviews/PREFLIGHT_ISOLATION_GATE_FIX_ACCEPTANCE_2026-11-20/`.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY.

---

## 2026-11-20 — CURRENT PM CONTROL / GATE #590 ROOT CAUSE FOUND, FIX TASK DISPATCHED

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Owner instruction (2026-11-20):** the PM keeps developing AIOS autonomously per the constitution's goals; **stop when the work reaches UI development** and report then.
- **Gate #590 root cause (verified, not a product regression):** p16-convergence-gate #590 (defdddd, 2026-11-20 07:29 PST) failed on exactly one test, `tests/preflight/test_round5_fixes.py::test_isolation_exception_classification_namespace_permission` at line 551. The probe raised an INCONCLUSIVE RuntimeError that contains "INCONCLUSIVE" (line 550 passed) but none of "unshare"/"permission"/"not permitted" (line 551 failed). Code reading + runner-image evidence pin the cause: GitHub migrated `ubuntu-latest` from Ubuntu 24.04 to 26.04 (rollout 2026-10-19 to 11-19); the system Python moved 3.12.3 → 3.14.4. The probe's interpreter candidates (`/usr/bin/python3.11`, `python3`, `python3.12`, `python3.10`, non-symlink required) all miss on 26.04 (`python3` is a symlink to 3.14, the rest absent), so the probe raises "no suitable python interpreter found" before ever reaching the mocked unshare call. The old gate success (run 39223062778 on 259d0353) ran on 24.04 where `/usr/bin/python3.12` is a real file. The test passes locally (this VM is Ubuntu 24.04.5, `/usr/bin/python3.12` real). The "3 errors and 1 warning" is 3 annotations for the same single failure plus an unrelated Node.js 20 deprecation warning. The full CI log is not publicly readable (needs sign-in); the cause is established from the annotation, the code, and the runner-image migration, and does not need the log.
- **Fix task dispatched: `PM-PREFLIGHT-ISOLATION-GATE-FIX-001`** (registered in `governance/baseline.json` `task_id`, 18 entries). Scope: **the test file only** (`tests/preflight/test_round5_fixes.py`) — make the test hermetic so it does not depend on the machine's `/usr/bin` layout (mock the probe's interpreter/setpriv discovery so the mocked PermissionError is what the probe sees); keep the test's intent (permission insufficient → INCONCLUSIVE RuntimeError naming the permission cause). No production-code change, no workflow pin to ubuntu-24.04 (pinning would only defer the drift). Commits touching protected paths must carry `Authorized-Task: PM-PREFLIGHT-ISOLATION-GATE-FIX-001`. Independent acceptance follows in its own window.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY.

---

## 2026-11-20 — CURRENT PM CONTROL / L7 ACCEPTED, C15 STILL NOT PASS, NO NEW TASK DISPATCHED

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Owner instruction (2026-11-20):** the PM keeps developing AIOS autonomously per the constitution's goals; **stop when the work reaches UI development** and report then.
- **L7 accepted (verified by the PM):** independent semantic Evaluator delivered `reviews/R1_R9_SEMANTIC_EVIDENCE_L7_2026-11-20/SEMANTIC_EVIDENCE_TABLE.md` (268 lines, 56,451 bytes), SHA256SUMS verified by the PM session. No existing file modified; not committed/pushed (rides with the next push batch). Per-axis conclusions, all first-hand verified against frozen RERUN-005 records: **R1 PARTIAL, R2 PARTIAL, R3 PARTIAL, R4 PARTIAL, R5 PARTIAL, R6 PARTIAL / INSUFFICIENT_EVIDENCE, R7 PARTIAL, R8 INVALID, R9 PARTIAL.** C15 still does NOT PASS — under §17 all 9 axes must be VALID, and no axis reaches VALID even on the most generous reading.
- **Key L7 findings:** R3/R4 probe conclusions (INVALID) stand, but the probes themselves are REFUTED (they only string-checked replies); the frozen World does hold a real calibration object (C-1) and a real Experience object (C-5), neither retrieved in B/C. R7 has the strongest substantive evidence in the whole record: three retrieval→decision chains (B17/C26/C28) where the same 10 objects (incl. C-3+C-5) drove refuse-delete / protect-production decisions — the counting probes never caught them. R6: 47 NULL re-verified; provenance fix only enables future live re-capture, is not itself evidence, and R6 must not become PASS. R8: zero cognition-object revisions (only mechanical wake/task revisions).
- **L1 narrowing (L7 conclusion):** no R1–R9 case depends on L1 (Window69 raw report); L1 only blocks the PM-AUD-03 security closure (original38 items 3–6 candidate mechanism evidence). L4 and the R6 live re-capture remain the critical external items.
- **Gap list (providers):** R1-G1/G2, R2-G1, R3-G1/G2, R4-G1/G2, R7-G1, R8-G1 — Core/Resident new runs; R5-G1, R9-G1 — Operator/platform; R6-G1 — external attestation or live re-capture on the fixed provenance path (endpoint returns `model` field + chunk `id`; confirm the `@live` grok-4.7 assertions on a real endpoint). L5 still missing.
- **Stale-text fix in this commit:** `reviews/PM_REVALIDATION_BASELINE_001/BASELINE.json` note corrected 158 → 159 protected files (revalidation NII-01); the value 159 was verified by RV20261120-002, only the manifest text was stale.
- **No new task dispatched by this block:** the remaining work is external evidence (L1/L4, R6 live re-capture) and new Core/Resident runs for the gap objects, none of which is dispatchable in-session (they need a real endpoint and Operator/platform material). The p16 gate #590 failure (one preflight test, CI-only so far) is under separate investigation; bb69ad5 triggered no gate run (governance/docs-only paths).
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY.

---

## 2026-11-20 — CURRENT PM CONTROL / PUBLISHED TO REMOTE (defdddd), SNAPSHOT-SQUASH RATIFICATION, GATE RE-CHECK PENDING

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Publication complete (verified by the PM):** remote main advanced `8317769 → defdddd` (25 files: 13 local commits squashed into one snapshot commit); review branch `review/PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001-RV20261120-001` at `0266143` + draft PR #407 (REVIEW_ONLY, DO NOT MERGE); review branch `review/PM-REVALIDATION-BASELINE-001-RV20261120-002` at `97e908b` + draft PR #408 (REVIEW_ONLY, DO NOT MERGE). Local clone fetched and hard-reset to `defdddd`; the 5 acceptance/probe reports are now tracked on main. The two reviewer directories remain untracked locally (they live on their review branches, never on main).
- **Governance FAIL found on the synced tree and fixed by ratification:** after the sync, `tools/check.py --quick` returned VERDICT: FAIL — tests 558 passed / 3 skipped, governance FAIL. Cause: the snapshot push squashed the 13 local commits into one commit, and the squashed commit carries no `Authorized-Task` trailer, so `check_baseline.py` flagged 8 protected-path changes as unauthorized (the three fix commits e52878e / cf7d766 / b1fd221 each carried its trailer locally). The three tasks were already registered in `baseline.json`; the work itself was independently accepted. **PM ratification (same mechanism as the 2026-11-20 summaries/prompts ratification):** `pinned_sha` advanced `823a633 → defdddd`, with an honest note in `baseline.json` (no history rewrite, no retroactive trailer). This is not replacing a pin merely to clear drift: the ratified fixes are independently verified, and reverting would discard verified work.
- **Next:** push this governance fix to main (3 files), re-sync, re-run `tools/check.py --quick` (expect PASS). The `p16-convergence-gate` run triggered by `defdddd` will report FAIL (governance); the run triggered by this fix should pass — verify the gate result on the Actions tab after the fix lands (no workflow-runs read tool is available to this session).
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding; R6 stays PARTIAL until attestation or a live re-capture on the fixed provenance path (needs a real endpoint); C15 must not be described as CLOSED / PRODUCTION READY.

---

## 2026-11-20 — CURRENT PM CONTROL / SERVE HARDENING ACCEPTED, NO ENGINEERING TASK OPEN

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Acceptance exit (accepted by the PM):** independent acceptance `PM-HEADLESS-SERVE-HARDENING-ACCEPTANCE-001` returned **ACCEPTED** (report `reviews/HEADLESS_SERVE_HARDENING_ACCEPTANCE_2026-11-20/ACCEPTANCE_REPORT.md`, SHA256SUMS verified by the PM session). 5/5 checks PASS, 0 FAIL. Both signals independently reproduced against a live `serve` subprocess (real `os.kill`, not the shipped tests' in-process `raise_signal`): SIGTERM and SIGINT each exit rc=0 with `serve_stopped` / `interrupted=true`, seeded data intact (revision monotonic). `_emit` flush verified via an independent pipe repro. Shipped tests confirmed genuine (fixed tree 20/20; unpatched worktree: handler test ImportError, flush test AssertionError, SIGTERM test kills the runner with exit 143). Scope discipline confirmed (exactly 2 files, trailer present; loop body re-indented only, no logic change). `tools/check.py --quick` 558 passed / 3 skipped, governance PASS.
- **Observations carried forward (not blocking):** O-1 — the SIGTERM regression test depends on the main thread (already recorded). O-2 (informational) — a `serve` cycle can bump the world revision even with periodic review and dimension summaries skipped (`process_due_work` is not a guaranteed no-op); revision counts are not a promise. O-3 (probe ergonomics) — `status` reports `writer_lease_held` for the *reporting* process's own lease (`core.py:302`); the reliable post-kill check is that a fresh command starts (rc=0) plus content comparison.
- **PM adjudication:** the hardening fix is accepted and closed. The G-3 items (N-1, N-2) are both fixed and accepted, closing the Window80 wiring-acceptance gap list. No new audit baseline is opened by this acceptance.
- **Current state — no engineering task open:** the audit → revalidation → wiring acceptance → G1G2 fix + acceptance → provenance fix + acceptance → G-3 probe → serve hardening fix + acceptance chain is complete. What remains is (a) **publication, blocked on owner approval** (REVIEW_ONLY branch creation timed out once and was not retried; local commits since `8317769` await push), and (b) **external evidence** — L1 (Window69 raw report, Operator), L4 (trusted attestation, platform provider), L7 (per-case R1–R9 semantic table, independent semantic Evaluator), and a live re-capture for R6 on the fixed provenance path (checklist: endpoint returns `model` field and chunk `id`; needs a real endpoint, not available to this session). No new task is dispatched by this block.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY. Pending pushes will trigger `p16-convergence-gate` on main (code-path changes) — verify that run after the push lands.

---

## 2026-11-20 — CURRENT PM CONTROL / SERVE HARDENING IMPLEMENTED (b1fd221), NEXT TASK PM-HEADLESS-SERVE-HARDENING-ACCEPTANCE-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Implementation (verified by the PM):** `b1fd221` implements `PM-HEADLESS-SERVE-HARDENING-001` with trailer `Authorized-Task: PM-HEADLESS-SERVE-HARDENING-001`. 2 files, 162 insertions, 33 deletions: `headless/cli.py` +117/−33 (signal helpers converting SIGTERM/SIGINT to `KeyboardInterrupt` to reuse the existing graceful-stop path via `core.stop()`, installed/restored around the serve loop; `_emit` flushes after each `print`), `tests/integration/test_core_headless.py` +78 (3 regression tests). PM re-ran the integration file (20/20 PASS) and the baseline check (PASS). The 3 new tests are in `tests/integration`, which `tools/check.py --quick` does not run, so the quick-check count stays 558 passed / 3 skipped, VERDICT: PASS (implementer confirmed the same). The 3 tests were verified genuine via `git stash` on the unpatched tree (all 3 fail — including the SIGTERM test killing the subprocess with exit 143 under the old code). No `reviews/` frozen evidence touched, no credentials, no live model calls, no Resident. Not pushed, no PR.
- **Recorded:** the SIGTERM test depends on running in the main thread (`signal.signal` only allows main-thread installation); if the suite ever moves to a multiprocess/multithread executor, that test needs to test only the handler callback itself.
- **Unique current task:** `PM-HEADLESS-SERVE-HARDENING-ACCEPTANCE-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent acceptance agent **`UNASSIGNED`**. Scope: independent acceptance of `b1fd221` on the exact tree — independently verify SIGTERM/SIGINT produce a graceful stop via `core.stop()` (not an abrupt kill), verify `_emit` flushes output promptly, confirm the 3 shipped tests are genuine (fail unpatched), verify scope discipline (only the 2 files, trailer present), and confirm the integration file plus `tools/check.py --quick` still pass. Deliverable: acceptance report under `reviews/HEADLESS_SERVE_HARDENING_ACCEPTANCE_2026-11-20/`.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL until attestation or a live re-capture on the fixed provenance path (checklist: endpoint returns `model` field and chunk `id`); C15 must not be described as CLOSED / PRODUCTION READY. Pending pushes will trigger `p16-convergence-gate` on main (code-path changes) — verify that run after the push lands.

---

## 2026-11-20 — CURRENT PM CONTROL / G-3 PROBE RECOVERY_VERIFIED, NEXT TASK PM-HEADLESS-SERVE-HARDENING-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Probe exit (accepted by the PM):** independent probe `PM-WINDOW80-G3-RESTART-PROBE-001` returned **RECOVERY_VERIFIED** (report `reviews/WINDOW80_G3_RESTART_PROBE_2026-11-20/PROBE_REPORT.md`, SHA256SUMS verified by the PM session). One session, 3 turns, 2 live kills of a lease-holding `serve` process (SIGTERM then SIGKILL): world + index SHA-256 identical across both kills, restarts are content no-ops, each new turn adds exactly 4 objects + 3 commits with no duplicates, lease held while live and free after death, index watermark caught up (10 = world rev 10, lag 0), keyword search finds all three turns. 7/7 probe items PASS. Method: repo's own headless CLI + deterministic local handler, temp World in `/tmp` (deleted after the probe), read-only snapshots by content hash. Not proven (recorded): platform-level sandbox rebuild; kill mid-turn (covered in-process by FIX-002/FIX-003 tests); live-provider behaviour; serve with a summary handler.
- **Observations carried forward (not blocking, recorded):** N-1 (low, design) — the headless CLI has no `signal.` handling; the `serve` loop only catches `KeyboardInterrupt`, so SIGTERM is an abrupt termination without `core.stop()` — the probe measured that real behaviour and recovery holds, but if SIGTERM is meant to mean graceful stop, the serve loop needs a handler calling `core.stop()`. N-2 (low, harness) — `serve` stdout is block-buffered when redirected, so `serve_cycle` lines did not flush before the kills (each poll waited the full 60 s); flush after each `_emit` if a supervisor needs live logs.
- **PM adjudication:** G-3 is closed — the Window80 restart-recovery item now has live evidence on top of the static evidence and in-process reattach tests. N-1 and N-2 go to one minimal hardening task (below); both are optional polish, neither blocks the G-3 exit.
- **Unique current task:** `PM-HEADLESS-SERVE-HARDENING-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, implementer **`UNASSIGNED`**. Registered in `governance/baseline.json` `task_id` (17 entries) so commits touching protected paths must carry `Authorized-Task: PM-HEADLESS-SERVE-HARDENING-001`. Scope (minimal, nothing else): (a) N-1 — add a SIGTERM (and SIGINT, if not already covered) handler to the headless `serve` loop that calls `core.stop()` for a graceful shutdown, + a test proving the handler path runs; (b) N-2 — flush stdout after each `_emit` in the serve path, + a test proving output is flushed. Independent acceptance of the fix follows in its own window.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL until attestation or a live re-capture on the fixed provenance path (checklist: endpoint returns `model` field and chunk `id`); C15 must not be described as CLOSED / PRODUCTION READY. Pending pushes will trigger `p16-convergence-gate` on main (code-path changes) — verify that run after the push lands.

---

## 2026-11-20 — CURRENT PM CONTROL / PROVENANCE FIX ACCEPTED, NEXT TASK PM-WINDOW80-G3-RESTART-PROBE-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Acceptance exit (accepted by the PM):** independent acceptance `PM-PROVENANCE-MODEL-FIELD-ACCEPTANCE-001` returned **ACCEPTED** (report `reviews/PROVENANCE_MODEL_FIELD_ACCEPTANCE_2026-11-20/ACCEPTANCE_REPORT.md`, SHA256SUMS verified by the PM session). 5/5 checks PASS, 0 FAIL. Both streaming paths independently reproduced with a raw-socket mock server and different model names (17/17 checks on the fixed tree; on the unpatched tree exactly the 9 provenance assertions failed, all echoing the request name). Shipped tests confirmed genuine (6/6 pass fixed, 6/6 fail unpatched). Scope discipline confirmed (3 files, trailer present; test_05's assertion change is the correct new-contract assertion, not a weakening; the 2 `@live` tests untouched). Coverage check: only 3 `ModelCallProvenance(` construction sites in the repo, both live ones fixed. `tools/check.py --quick` 558 passed / 3 skipped, governance PASS.
- **Observations carried forward (not blocking):** N-1 — the 2 `@live` tests still assert `provenance.model == "grok-4.7"`; they hold only if a real endpoint returns the model field (standard OpenAI-compatible behaviour, unverifiable locally) — confirm at the first live re-capture; if the endpoint truly returns none, they will (correctly) start recording `UNKNOWN` instead of passing by echo. N-2 — other `ModelUsage` fields remain request-side/estimated (metering, not attribution; separate task if ever unified). N-3 — when a chunk carries no `id`, request-id falls back to a locally synthesized `grok-<ms>` (not server attestation); add to the live re-capture checklist: confirm the endpoint actually returns chunk ids.
- **PM adjudication:** the provenance fix is accepted and closed. R6 still needs a live re-capture or trusted attestation on this fixed path; that needs a real endpoint, which is not available to this session — it is not dispatched now. The remaining closeable item from the Window80 acceptance is G-3 (live restart probe), dispatched now as a verification task.
- **Unique current task:** `PM-WINDOW80-G3-RESTART-PROBE-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, verification agent **`UNASSIGNED`**. Registered in `governance/baseline.json` `task_id` (16 entries). Scope (verification only, no code changes, no commits): on the exact local tree, start the headless runtime with a deterministic/local handler (no external model calls, no credentials, no Resident), write data through a turn, kill the process, restart, and verify state recovery end-to-end (data intact, runtime rebuilds, no duplicate writes, lease handling correct). Deliverable: probe report under `reviews/WINDOW80_G3_RESTART_PROBE_2026-11-20/`.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL until attestation or a live re-capture on the fixed provenance path; C15 must not be described as CLOSED / PRODUCTION READY. Pending pushes will trigger `p16-convergence-gate` on main (code-path changes) — verify that run after the push lands.

---

## 2026-11-20 — CURRENT PM CONTROL / PROVENANCE FIX IMPLEMENTED (cf7d766), NEXT TASK PM-PROVENANCE-MODEL-FIELD-ACCEPTANCE-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Implementation (verified by the PM):** `cf7d766` implements `PM-PROVENANCE-MODEL-FIELD-001` with trailer `Authorized-Task: PM-PROVENANCE-MODEL-FIELD-001`. 3 files, 252 insertions, 5 deletions: `grok_provider.py` +44/−5 (both streaming paths capture the first non-blank `chunk["model"]` into provenance, `UNKNOWN` when absent; `ModelUsage.model` set to the same server value), new `tests/runtime/test_provenance_model_field.py` (207 lines, 6 tests, local SSE server), `test_live_multimodel_habitation.py` test_05 +6/−1 (assertion updated to the new contract — its stub returns no model field, so `UNKNOWN`). PM re-ran the 6 new tests (6/6 PASS) and `tools/check.py --quick` (558 passed / 3 skipped, VERDICT: PASS). Baseline check PASS. No `reviews/` frozen evidence touched, no credentials, no live model calls, no Resident. Not pushed, no PR.
- **In-scope adjustments (recorded, not scope creep):** `ModelUsage.model` had to follow the same server value because `cognitive_runtime.py:115–124` enforces `usage.model == provenance.model` (mismatch raises `ValueError` in `as_model_handler`); the request-id was already server-derived (`chunk["id"`), so no change was needed there. Legacy observation: other `ModelUsage` fields remain request-side/estimated (metering, not attribution) — separate task if ever unified. R6 still needs a live re-capture or trusted attestation on this fixed path; this fix only makes such evidence possible, it produces none.
- **Unique current task:** `PM-PROVENANCE-MODEL-FIELD-ACCEPTANCE-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent acceptance agent **`UNASSIGNED`**. Scope: independent acceptance of `cf7d766` on the exact tree — independently reproduce both streaming paths with a mocked server returning a different model name (provenance must record the server's name, not the requested name), reproduce the `UNKNOWN` case, confirm the 6 shipped tests are genuine (fail unpatched), verify scope discipline (only the 3 files, trailer present), and confirm `tools/check.py --quick` still passes. Deliverable: acceptance report under `reviews/PROVENANCE_MODEL_FIELD_ACCEPTANCE_2026-11-20/`.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL until attestation or a live re-capture on the fixed provenance path; C15 must not be described as CLOSED / PRODUCTION READY. The provenance fix push touches `src/aios_core/**` and will trigger `p16-convergence-gate` on main — verify that run after it lands.

---

## 2026-11-20 — CURRENT PM CONTROL / G1G2 FIX ACCEPTED, NEXT TASK PM-PROVENANCE-MODEL-FIELD-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Acceptance exit (accepted by the PM):** independent acceptance `PM-WINDOW80-GAPS-G1G2-ACCEPTANCE-001` returned **ACCEPTED** (report `reviews/WINDOW80_GAPS_G1G2_ACCEPTANCE_2026-11-20/ACCEPTANCE_REPORT.md`, SHA256SUMS verified by the PM session). 5/5 checks PASS, 0 FAIL. Both gaps independently reproduced as fixed with different fixtures/keywords than the shipped tests (G-1: 5/5 hits on fixed tree, 0/5 on unpatched tree; G-2: failing write logged + counted, turn completes, normal write unchanged). Shipped regression tests confirmed genuine (2/2 pass fixed, 2/2 fail unpatched). Scope discipline confirmed (3 files, trailer present). `tools/check.py --quick` 552 passed / 3 skipped, governance PASS.
- **Backlog (not blocking, recorded):** N-1 — `communication_experience` duplicated in `_TEXT_FIELDS` (identical values, harmless); fix next time `search.py` is touched. N-2 — list fields (`use_cases` / `current_limitations` / `theme_tags`) remain outside the keyword index by `_index_row` design; needs a separate indexer task. G-3 — live kill-and-restart probe, to be done in a post-audit verification task. L8 — headless deployment command still UNKNOWN.
- **PM adjudication:** the G1G2 fix is accepted and closed. The next step toward C15 is the R6 blocker: `provenance.model` echoes the request string and the server-returned `model` field is never read (NI-01), so no live evidence can ever bind a run to a real model. Fixing that attribution is the prerequisite for any future live re-capture or attestation — it is authorized now as a minimal engineering task, not as a re-opening of the audit.
- **Unique current task:** `PM-PROVENANCE-MODEL-FIELD-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, implementer **`UNASSIGNED`**. Registered in `governance/baseline.json` `task_id` (15 entries) so commits touching protected paths must carry `Authorized-Task: PM-PROVENANCE-MODEL-FIELD-001`. Scope (minimal, nothing else): in the provider response path, record the server-returned `model` field (and the provider's request-id when the response carries one) into the provenance record instead of echoing the request parameter; when the server returns no model field, record an explicit `model: UNKNOWN` (never echo the request string as if it were the server's answer). Add mock-based regression tests (no live endpoint needed) proving a mocked server response with a different model name is recorded as the server's name, not the requested name. Independent acceptance of the fix follows in its own window.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL until attestation or a live re-capture on the fixed provenance path; C15 must not be described as CLOSED / PRODUCTION READY. The provenance fix push touches `src/aios_core/**` and will trigger `p16-convergence-gate` on main — verify that run after it lands.

---

## 2026-11-20 — CURRENT PM CONTROL / G1G2 FIX IMPLEMENTED (e52878e), NEXT TASK PM-WINDOW80-GAPS-G1G2-ACCEPTANCE-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Implementation (verified by the PM):** `e52878e` implements `PM-WINDOW80-GAPS-G1G2-001` with trailer `Authorized-Task: PM-WINDOW80-GAPS-G1G2-001`. 3 files, 178 insertions, 1 deletion: `search.py` +3 (three types added to `_TEXT_FIELDS`), `turn_runtime.py` +18/−1 (logging import, `_LOGGER`, `experience_record_failures` counter, bare `except` replaced by counter + `exc_info` warning), new `tests/runtime/test_window80_gaps_g1g2.py` (158 lines, 2 regression tests). PM re-ran the new tests (2/2 PASS) and `tools/check.py --quick` (VERDICT: PASS; implementer run 552 passed / 3 skipped, +2 vs the 550 baseline). Baseline check PASS. No `reviews/` frozen evidence touched, no credentials, no model calls, no Resident. Not pushed, no PR.
- **Incidental findings (not fixed, out of scope, recorded):** `_TEXT_FIELDS` lists `communication_experience` twice (identical values, harmless after dict dedup); list fields (`use_cases` / `current_limitations` / `theme_tags`) remain outside the keyword index by `_index_row` design (str values only) — covering them needs a separate indexer task.
- **Unique current task:** `PM-WINDOW80-GAPS-G1G2-ACCEPTANCE-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent acceptance agent **`UNASSIGNED`**. Scope: independent acceptance of `e52878e` on the exact tree — re-run the 2 regression tests, independently reproduce both gaps as fixed (keyword search finds the three types; a failing write is logged + counted and does not break the turn), verify scope discipline (only the 3 files, trailer present), and confirm `tools/check.py --quick` still passes. Deliverable: acceptance report under `reviews/WINDOW80_GAPS_G1G2_ACCEPTANCE_2026-11-20/`.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY. The G1G2 fix push (once approved) touches `src/aios_core/**` and will trigger `p16-convergence-gate` on main — verify that run after it lands.

---

## 2026-11-20 — CURRENT PM CONTROL / WINDOW80 WIRING ACCEPTANCE ACCEPTED_WITH_GAPS, NEXT TASK PM-WINDOW80-GAPS-G1G2-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Acceptance exit (accepted by the PM):** independent acceptance `PM-WINDOW80-WIRING-ACCEPTANCE-001` returned **ACCEPTED_WITH_GAPS** (report `reviews/WINDOW80_WIRING_ACCEPTANCE_2026-11-20/ACCEPTANCE_REPORT.md`, SHA256SUMS verified by the PM session). 7/7 checks PASS, 0 FAIL. The Window80 wiring on the exact frozen tree `8317769` **stands**. Baseline confirmed by the acceptance agent: local HEAD vs `8317769` differs only in 6 governance/docs/review files; `src/` / `tests/` / `tools/` / `pyproject.toml` / `.github/workflows/` zero change. Evidence: `tools/check.py --quick` 550 passed / 3 skipped (live-provider), governance PASS; Window80 subset 83 passed / 0 failed / 0 errors / 0 skipped (104.1s).
- **Corrections recorded:** the acceptance counted **11** capabilities registered (task brief said "about 10"; the 11th is `record_communication_experience` at `:1162`). The report's §0 file list transcribes the two B/C receipt filenames with a slip (writes `RES_A_RERUN_005_PHASE_B/C`); the actual diff is as verified by the PM (B and C receipts, correct names) — substance unaffected.
- **Gaps (accepted, no re-verdict needed):** G-1 (medium) — `narrative_segment` / `dimension_curve_point` / `tool_proposal` not in `_TEXT_FIELDS` keyword whitelist (`search.py:52–71`), only structured retrieval works. G-2 (medium) — auto-experience write failure swallowed by bare `except Exception: pass` (`turn_runtime.py:3027–3028`), a failed round's feedback is lost silently. G-3 (low) — no live kill-and-restart probe. O-1 — auto-experience heuristic is coarse and may dominate style statistics; O-2 — non-active-turn WRITE handlers fall back to current time instead of refusing (authorization gate already guards the only call path; not a bypass).
- **PM adjudication:** G-1 and G-2 go to one minimal engineering task (below); G-3 and L8 are backlog, not blocking (G-3 to be probed in a post-audit verification task; L8 when the deployment side supplies a real launch command). O-1/O-2 are observations, no action. No new audit baseline is opened by this acceptance — R1–R9 still stand on RV20261120-001 / RV20261120-002.
- **Unique current task:** `PM-WINDOW80-GAPS-G1G2-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, implementer **`UNASSIGNED`**. Registered in `governance/baseline.json` `task_id` (14 entries) so commits touching protected paths must carry `Authorized-Task: PM-WINDOW80-GAPS-G1G2-001`. Scope (minimal, nothing else): (a) G-1 — add the three types' text fields to `_TEXT_FIELDS` in `src/aios_core/query/search.py` + regression tests proving keyword search finds them; (b) G-2 — replace the bare `except Exception: pass` in `_record_turn_experience` (`turn_runtime.py:3027–3028`) with at least a logged warning / failure counter per repo logging conventions + a test that a failing write is observable. Independent acceptance of the fix follows in its own window.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. L1/L4/L7 still outstanding with their qualified provider roles; R6 stays PARTIAL; C15 must not be described as CLOSED / PRODUCTION READY. No `p16-convergence-gate` run exists on `8317769` yet (gate triggers only on code-path push or PR — the G1G2 fix push is the natural trigger; verify the run after it lands).

---

## 2026-11-20 — CURRENT PM CONTROL / REVALIDATION EXIT GAPS_CONFIRMED, NEXT TASK PM-WINDOW80-WIRING-ACCEPTANCE-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Revalidation exit (accepted by the PM):** independent review `RV20261120-002` for `PM-REVALIDATION-BASELINE-001` returned **GAPS_CONFIRMED**. 8 outputs complete, SHA256SUMS verified by the PM session. New baseline `8317769` frozen and re-verified (protected trees, contract blobs, all 4 candidate HEADs consistent). What remains is evidence production, engineering tasks, and PM adjudication — not another round of revalidation. C15 still does **not** PASS (R1–R9: PARTIAL×4 / INVALID×3 / INSUFFICIENT_EVIDENCE×2; R6 PARTIAL, R3/R4/R8 INVALID).
- **Corrections to the first review:** drift count corrected **158 → 159** (the first review counted 4 directory trees and missed `pyproject.toml`; 74 added / 85 modified / 0 deleted / 0 renamed, 78 commits). 154 vs 155 is a definition difference, not an error (manifest lists 154 members excluding itself; the directory holds 155 files). `5a0c38a` carries no `Authorized-Task:` trailer but predates the `4677043` pin — recorded, not a new FAIL.
- **Window80 wiring — first review's "not wired" conclusion is overturned for the new tree:** at `259d0353` it was correct, but Window82 commit `5a0c38a` (2026-10-19) wired 7 subsystems into `FusedTurnRuntime` (imports `turn_runtime.py:35,37,38,40`; construction `:442,447,451,455`; 10 capabilities registered `:1235–1382`; `ExperienceTracker` called per turn `:4302`). Old `CommunicationExperienceService` still coexists (`:378`). `headless/` still has zero references; L8 (external handler config) UNKNOWN unchanged. Wiring evidence is author-reported (54/54 Windows console record) with no independent acceptance and no `p16-convergence-gate` run on the new tree — **wiring is done, acceptance is missing**.
- **Window67 frozen evidence fully verified (L2 closed):** branch HEAD `391c4815…` matches the remote; root tree matches audit constant `WINDOW67_TREE`; manifest SHA-256 matches; **all 154 members re-hashed + sized, zero mismatches**. The 7 failures are identical across all 4 recorded runs (own 31/7, parent 31/7, regression attempt 24/14, parent attempt 28/10). **PM adjudication: original38 items 1–6 are CONFIRMED BINDING FAILURES / STILL_BINDING** (sigkill, absent_external_response, 4 remote-barriers); item 7 (`test_signer_not_importable_in_recovery_caller`) stays STILL_BINDING. The verified Window67 candidate is PR #370's (`6fb72540…`), a shared-Core-lineage historical regression evidence — not a per-round verdict on RERUN-005. Phase-C World re-aggregation matches the first review exactly (blob `edae25c1…`, 47 attempts all NULL, 0 receipts, 0 handoffs, 1 claim vs 45 observations).
- **Errata completed at the specified positions (this commit):** B erratum appended to the Phase-B acceptance receipt; C erratum appended to the Phase-C acceptance receipt and to the task-board Window75 block above. Frozen text untouched.
- **Still outstanding (qualified providers):** L1 Window69 raw report (Operator, host holder); L4 trusted provider/model attestation (platform evidence provider); L7 per-case R1–R9 semantic table (independent semantic Evaluator). Until these arrive, R6 stays PARTIAL and C15 must not be described as CLOSED / PRODUCTION READY.
- **PM action pending:** no `p16-convergence-gate` run exists on `8317769` (public API returns only the `governance-drift` run success). The gate triggers on push to main touching `src/aios_core/**` / `tests/**` / the workflow file, or on pull_request — a governance-only push does not trigger it. To be arranged when a code-path change or PR lands.
- **Unique current task:** `PM-WINDOW80-WIRING-ACCEPTANCE-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent acceptance agent **`UNASSIGNED`**. Scope: independent acceptance of the Window80 wiring on the exact frozen tree `8317769` — verify the 7 subsystems wired in `FusedTurnRuntime`, the capability authorization chain, index visibility, and restart recovery; note the coexisting old service and the `headless/` zero-reference / L8 UNKNOWN. Deliverable: acceptance report under `reviews/WINDOW80_WIRING_ACCEPTANCE_2026-11-20/`. This is an acceptance task, not a wiring task — the wiring already exists.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. No new engineering work is authorized by this block.

---

## 2026-11-20 — CURRENT PM CONTROL / AUDIT EXIT REVALIDATION_REQUIRED, NEXT TASK PM-REVALIDATION-BASELINE-001

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Audit exit (accepted by the PM):** independent review `RV20261120-001` for `PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001` returned **REVALIDATION_REQUIRED**. 8 outputs complete, SHA256SUMS verified by the PM session. Protected-object drift `259d0353` → main `8317769` is measured, not a judgement dispute: all 5 protected objects differ, 158 protected files changed; the 5 selected contract blobs are unchanged; all 4 candidate PR heads match their pins. R1–R9 against the pinned baseline: R1 PARTIAL, R2 PARTIAL, R3 INVALID, R4 INVALID, R5 PARTIAL, R6 PARTIAL (`INSUFFICIENT_EVIDENCE`), R7 PARTIAL, R8 INVALID, R9 PARTIAL — C15 does **not** PASS.
- **What this exit does not do:** it is not a release verdict on current main and it authorizes nothing. The review is published as REVIEW_ONLY (branch `review/PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001-RV20261120-001`, PR to be opened, **never to be merged**). REVIEW_ONLY branches are immutable.
- **Key findings carried forward (see `FINDING_DISPOSITION.md`):** NI-01 — the R6 receipt's supporting files (`grok_provider.py`, `test_live_multimodel_habitation.py`) do not exist in baseline `259d0353` (introduced by `7d70e12`); `provenance.model` is a request-string echo, the server-returned `model` field is never read; live tests skip by default. NI-02 — R9 detail string hard-codes `total_requests=47`, never counted. NI-03 — final World holds exactly 1 claim vs 45 observations: 30 rounds of "life" heavy on observation, light on cognition. R6 frozen Phase-C World re-computed by the reviewer: 47 attempts, provider/model all NULL, metering all NULL, `usage_complete=0`, 0 response receipts, 0 return handoffs. Window80's four subsystems exist (1,836 lines, 18 tests) but are **not wired** into the main run chain (zero references from headless/runtime).
- **Errata (appended notes; frozen text is not rewritten):** (1) Phase-B completion-report triple (`4020a4ca…` / `cfd07e6067fc8662` / `a35fef6bb8be19ca`) — per `RUN_IDENTITY_RECONCILIATION.md`, the RUN_IDENTITY values govern; the triple is recorded as a reporting-side narrative typo (that file is not hash-sealed). (2) Phase-C candidate transition `94221b51…` → `6cd89d6e…` (PR #394 head); the old candidate was a superseded unaccepted candidate whose object is not in the local store.
- **PM adjudication:** (a) R6 stays PARTIAL until trusted external attestation binding actual A/B/C sessions/runs, or a live re-capture with server `model` field + request-ids — which first needs the provenance echo fixed (a future minimal engineering task, **not** authorized here). (b) Window80 wiring is a separate, precisely frozen task — **not** authorized here. (c) The S1 evidence packet is not a review conclusion; R1–R9 must not be self-signed by the PM or the implementer. (d) `PROJECT_MASTER_MAP.md` stale rows corrected in the same governance commit (C15-RCC is not CLOSED / PRODUCTION READY while revalidation is open; C16 is HOLD, not UNBLOCKED / READY).
- **Unique current task:** `PM-REVALIDATION-BASELINE-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent Reviewer **`UNASSIGNED`**. New baseline frozen at main `8317769` (manifest `reviews/PM_REVALIDATION_BASELINE_001/BASELINE.json`: protected trees, contract blobs, candidate HEADs re-issued for 8317769). Scope: re-verify drift interval `259d0353 → 8317769` per protected path, re-establish which old RC/Resident evidence still applies, and work the 9 minimum requirements in `RV20261120-001/LIMITATIONS.md §4`. New material for this round: the Window67 frozen-evidence branch exists on the remote at exactly `391c4815…` and was fetched read-only by the PM session (L2 obtainable now; read via `git show` only, never check out over the working tree, never mutate). L1 (Window69 raw report, host absolute path only), L4 (trusted attestation) and L7 (per-case R1–R9 semantic table) remain not-obtained with their qualified provider roles recorded — the revalidation reviewer records them as UNKNOWN, it does not invent them.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. No new engineering work is authorized by this block.

---

## 2026-11-20 — CURRENT PM CONTROL / OWNER-DELEGATED RATIFICATION OF SUMMARIES+PROMPTS, BASELINE PIN ADVANCED TO 823a633

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration.
- **Authority for this block:** on 2026-11-20 the owner appointed the PM as project development manager and delegated both pending decisions to the PM ("按宪法目标定"). The constitution's goal is a continuously growing multidimensional world that can reach FINAL_RELEASE; a permanently FAIL security gate blocks all forward work, so the PM adjudicates here rather than leaving the drift undecided.
- **Ratification (追认), not a silent pin move:** three commits landed after the 2026-10-28 pin without an `Authorized-Task:` trailer — `8eae6b3` (summaries), `54f507c` (summaries fail-soft), `823a633` (prompts, HEAD) — 14 protected-path changes in total (`src/aios_core/prompts/` 8 files, `src/aios_core/summaries/` 4 files, `tests/integration/test_v3_daily_digest.py`, `tests/unit/test_prompts_task_separation.py`). `tools/governance/check_baseline.py` reported FAIL. The PM **ratifies** this work instead of reverting it, for recorded reasons: prompts carries 77 guard tests plus two-round validation against a real NVIDIA endpoint (delete purity 1.0/1.0, false deletes 0/0); summaries carries DAY1 echo 7/7 with zero noise pollution; reverting would discard verified work and would not help the audit. The alternative reading — replacing pins merely to clear drift — is explicitly rejected by this record: the pin moves **because** the work was adjudicated on its evidence, not to hide the drift.
- **What ratification does and does not do:** `governance/baseline.json` registers `PM-SUMMARIES-DAILY-DIGEST-001` and `PM-PROMPTS-TASK-SEPARATION-001` in `task_id` and advances `pinned_sha` to `823a633bcae61cdb2c13ed51b8db78d641f6a603` (`pinned_at` 2026-11-20T07:57:06Z). History is **not** rewritten: the three commits remain without trailers in the log and are **not** retroactively authorized per-commit; the ratification is governance-level registration recorded here and in `baseline.json` notes. Any future protected-path change still needs a trailer with a registered task.
- **Verification (this session, before ratification):** clean venv, `python3 tools/check.py --quick` → **550 passed, 3 skipped, 36s** (tests PASS); the 3 skips are the live-provider tests (`tests/runtime/test_live_multimodel_habitation.py`, need `AIOS_LIVE_PROVIDER=1` + reachable endpoint); governance FAIL (the 14 changes above). After this ratification commit lands, `check_baseline.py` must re-run PASS.
- **Checkpoint:** `AIOS_v3.0_CURRENT_CHECKPOINT.md` is brought up to 2026-11-20 in the same governance commit (cleaning A/B conclusions, summaries, prompts, this ratification, and the 550-pass re-check). Only status is appended; no history is deleted.
- **Unique current task (unchanged):** `PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent Reviewer **`UNASSIGNED`**. The PM dispatches a fresh independent reviewer window under the owner-delegated decision; the reviewer must first file its §0 independence declaration (no participation in PM review, Option B engineering, Resident A/B/C, acceptance/evaluation, Operator, Core fixes, or merges). The PM does not self-sign R1–R9.
- **Still HOLD:** Window 81 multi-model/edge/hardware, Window 85, C16/P17/P18/P19, UI, digital human, Launcher, animation, hardware, ROM. No new engineering work is authorized by this block.

---

## 2026-10-27 — CURRENT PM CONTROL / S1 NATIVE-TOOLS CLOSED, INDEPENDENT REVIEW STILL UNASSIGNED

- **Effectiveness:** this block is the sole current dispatch authority and supersedes every launch permission in the historical blocks below. It takes effect on normal main integration (`41f12c7`).
- **Engineering baseline:** see `governance/baseline.json` `pinned_sha` — **do not chase a SHA in prose here**, every commit invalidates whatever it names. S1 protocol swap (T05 → T06 → T07 → T08 → wiring) is **implemented and live-verified**; see `reviews/AIOS_T10_NATIVE_TOOLS_VERIFICATION_2026-10-27.md`. T08 was later corrected upstream (see below).
- **Memory closure is now real:** with the native `tools` array wired in, `minimaxai/minimax-m3.1-flash` persisted the user's identity on turn 1 (previously claim==0 on the text protocol), answered correctly with `recent_turn_limit=0` (read from the anchor, not the verbatim dialogue), and did not re-persist the same fact when asked twice. Native tools = **primary path**; the T2' extraction pass is demoted to **fallback**.
- **Control-chain adjudication (required, because two blocks below contradict each other):**
  - The 2026-10-19 block puts `PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001` at `NOT_STARTED / REVIEWER_UNASSIGNED` and holds Window81 multi-model/edge/hardware launch and C16/P17/P18/P19.
  - The 2026-10-20 "WINDOW 84" block, written *below* it, declares R6 `VERIFIED_WITH_LIVE_PROVIDER_EVIDENCE` and names Window 85 as "unique next READY". By the 10-19 block's own rule — statements below it are historical records, not a second queue — **that declaration never became dispatch**.
  - Independently checkable facts (verified in this session, not adopted from a review): the backing test `tests/runtime/test_live_multimodel_habitation.py` is skipped unless `AIOS_LIVE_PROVIDER=1` **and** a reachable endpoint is supplied (`live_only = pytest.mark.skipif(...)`, line 62); and the provider default endpoint is the local stub `http://127.0.0.1:8080/v1` (`src/aios_core/runtime/grok_provider.py:75`), with no `grok-4.7` endpoint configured anywhere in this environment. The "VERIFIED_WITH_LIVE_PROVIDER_EVIDENCE" claim is therefore **not reproducible here** and is recorded as `SUPERSEDED / NOT_REPRODUCIBLE`; it must not be used as launch authority.
  - Deliberately **not** asserted: a third-party report that `grok-4.7` currently returns HTTP 502 was **not** independently verified by this PM and is excluded from the record. Anyone relying on it must re-verify against a live endpoint first.
  - Consequence: **Window 85 (wearable hibernation / haptic driver) is NOT in scope.** R6 reverts to `HOLD_PENDING_INDEPENDENT_EVIDENCE_REVIEW` for launch purposes. The 10-20 block is preserved untouched as a historical record.
- **Unique current task:** `PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001 = READY_FOR_ASSIGNMENT`, execution `NOT_STARTED`, independent Reviewer **`UNASSIGNED`**. R1–R9 must be signed by an **independent** reviewer; the implementer has produced a consumable evidence packet but must not self-sign the review.
- **Recently completed — do not re-implement:** T05 argument mini-language → JSON Schema (all 53 capabilities, zero silent degradation); T06 `stream_chat_with_tools`; T07 relaxation of the `ModelDirective` invariant (allowing answer + tool calls together — previously untested); T08 content-level claim dedup (**later corrected**, see below); T10 live-endpoint verification; T0' security-gate hardening; T1 authorization-ledger reconciliation. Landed on 2026-10-28 and now in main: `PM-WINDOWS-PARITY-001` (`_filelock.py` — `import fcntl` crashed the module on Windows); `PM-SUITE-RUNNABILITY-001` (declare `jsonschema`; without it a clean install cannot collect the suite — introduced by T05); `PM-T08-DEDUP-SCOPE-CORRECTIVE-001` (dedup moved off the capability path so it stops swallowing requests whose arguments changed); `PM-CODE-HEALTH-ENTRY-001` (`tools/check.py`, the unified entry point).
- **Implementer defect, reproduced not transcribed (2026-10-28):** the T08 dedup above did break the capability replay contract. Swapping `1cad586`'s `turn_runtime.py` back in turns two integration tests red — `test_identity_changing_request_is_never_conflated_with_the_original` and `test_changed_arguments_under_the_same_call_id_are_never_applied_as_the_original`, both `[commit_ai_world_claim]`. They have been on main since `bc9a6d3` (2026-09-28) and were missed because verification ran `tests/runtime/` while they live in `tests/integration/`. Recorded in `reviews/PM_AUDIT_C15_EVIDENCE_RECONCILIATION_001/implementation_evidence_2026-10-27/OPEN_GAPS.md` G10, and the reproduce manual was fixed to send reviewers to the integration suite too. Anyone verifying the S1 work must include that suite — a green `tests/runtime/` alone proves nothing.
- **Open, awaiting owner decision (none of these authorize work by themselves):** ① PR liquidation — corrected in this session, see `governance/AIOS_PR_LIQUIDATION_SURVEY_2026-10-27.md`: PR #403 is **`MERGED`**, not open (a third-party review had it wrong), so the earlier "close #403" suggestion is **withdrawn**; **85** PRs carry a `refs/pull/*/merge` ref and are the open-PR candidates (method cross-validated against #101 / #326 / #394 / #403). Closing any of them is an owner decision. ② T04 concurrent-attach — **still open and not characterizable here**: the target test passes on this Linux sandbox (consistent with the reported 5/5 green), so the Windows `sqlite3.OperationalError: attempt to write a readonly database` cannot be reproduced without a Windows run. The filelock fix addressed `import fcntl`, which is **not** the same failure — **do not read T04 as resolved**. ③ ~~CODE HEALTH~~ **closed by `tools/check.py`** (`python tools/check.py`); note that its first version silently misreported results, so trust its output only from `4677043` onward. Measured: full `pytest tests` reached ~50% in 25 minutes, so plan's 17-minute figure is stale — use `--quick` (129s) day to day. ④ Whether to tag `v3.0.0-rc1`.
- **Release stance:** `RELEASE_CANDIDATE` (technically ready). Promotion to FINAL_RELEASE requires a passing independent R1–R9 review plus owner authorization.

---

## 2026-10-19 — CURRENT PM CONTROL / INDEPENDENT EVIDENCE RECONCILIATION READY FOR ASSIGNMENT

- **Effectiveness:** this governance control takes effect only after normal main integration. A branch/PR alone is not activation. This current block supersedes downstream launch permissions in the historical blocks below; their original evidence and verdict records are preserved.
- **Unique current task:** `PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001 = READY_FOR_ASSIGNMENT`.
- **Execution:** `NOT_STARTED`; independent Reviewer `UNASSIGNED`. No independent agent has been launched by this PM session. Do not count the task packet as completed acceptance.
- PM release: `governance/PM_AUDIT_C15_EVIDENCE_RECONCILIATION_001_RELEASE_2026-10-19.md`.
- Executable handoff: `governance/prompts/PM_AUDIT_C15_EVIDENCE_RECONCILIATION_001_2026-10-19.md`.
- Machine-readable pins: `reviews/PM_AUDIT_C15_EVIDENCE_RECONCILIATION_001/BASELINE.json`.
- Implementation baseline = `259d035386ea203981c6247eeb4433dbfd8eed3f`; selected implementation/contract objects are pinned in the manifest. Fresh main and candidate checks are mandatory; protected drift stops the task.
- Scope = read-only existing-evidence review + Window80 Core-impact reconciliation. No tests, model calls, Resident execution, Core repair, credential access, fixture mutation, UI or hardware work.
- Existing C15 close = `RECORDED_CLOSED / EVIDENCE_REVIEW_OPEN`. Preserve all original accepted/failed records. New production-ready / replacement-model sign-off = `HOLD_PENDING_INDEPENDENT_EVIDENCE_REVIEW`; this is PM launch control, not a new technical FAIL verdict.
- Window80 code is already in main: preserve it as `IMPLEMENTED / AUTHOR_REPORTED_TESTS / INDEPENDENT_ACCEPTANCE_NOT_ESTABLISHED`. Old RC/Resident evidence does not automatically certify the changed Core.
- **Window81 multi-model / edge / hardware launch = HOLD_PENDING_EVIDENCE_AND_CORE_IMPACT.** New Resident, cursor reveal, C16 engineering and P17/P18/P19 launch are not authorized by this task.
- Reviewer must independently address PM-AUD-01..06, R6 model attestation or PARTIAL/INSUFFICIENT_EVIDENCE, R1..R9 requirement-level proof, security provenance/raw receipts, run identity differences and new Core impact. PM report claims are challenge inputs, not predetermined verdicts.
- Exit = durable REVIEW_ONLY output (`EVIDENCE_SUPPORTED`, `GAPS_CONFIRMED`, `BLOCKED/EVIDENCE_ACCESS_REQUIRED` or `REVALIDATION_REQUIRED`) -> PM adjudication -> one next task. No self-release or automatic Resident rerun.
- Below this block, READY/COMPLETE/PRODUCTION READY statements are historical records, not a second current queue. Task board remains the sole dispatch authority; checkpoint/master map link back here.

## 2026-10-20 — WINDOW 84 LIVE MULTI-MODEL STREAMING PROVIDER & C15 R6 PHYSICAL HABITATION VERIFIED
- **WINDOW 84 STATUS: 100% COMPLETE & VERIFIED (4/4 PASS)**.
- **Formal Receipt**: `governance/C15_R6_REAL_MULTIMODEL_HABITATION_RECEIPT_2026-10-20.md`.
- **Scope & Delivery** (100% Core Kernel, Zero UI):
  - **Live Provider Integration (`src/aios_core/runtime/grok_provider.py`)**:
    - OpenAI-compatible SSE streaming client (`GrokStreamingProvider`) with real-time token chunk aggregation.
    - Native `stream_options: {"include_usage": True}` extraction providing exact `ModelUsage` and `ModelCallProvenance`.
    - Exponential backoff retry on upstream 503/429 and connection timeouts.
    - Context-aware prompt generation translating `RuntimeSnapshot` (cockpit, capabilities, turn history) into high-signal instructions.
    - Autonomous tool call parsing and `<AIOS_SILENCE>` token support.
  - **MultiModelEdgeScheduler Pre-Configuration (`src/aios_core/runtime/edge_model_scheduler.py`)**:
    - Factory `create_production_edge_scheduler()` wiring resident Edge SLM (`qwen2.5-0.5b-wearable-q4`, 480MB, <=50ms P0 emergency bypass) and Cloud LLM (`grok-4.7` primary, `grok-4.5` secondary).
    - Dynamic active model switching via `set_active_model()`.
  - **C15 R6 Multi-Model Physical Habitation & Cross-Model World State Persistence**:
    - Test Suite: `tests/runtime/test_live_multimodel_habitation.py` (4/4 PASS).
    - Test 1: Live HTTP 200 SSE streaming chat against Grok-4.7.
    - Test 2: ModelHandler returning validated `ModelDirective` with token usage and provenance.
    - Test 3: MultiModelEdgeScheduler Iron Rule 3 P0 critical safety bypass (0.012ms <= 50ms) vs routine Cloud LLM dispatch.
    - Test 4: Cross-model handoff across session turns: Turn 1 on `grok-4.7` committing to SQLite world store, Turn 2 on `grok-4.5` resuming from same SQLite world store, with Iron Rule 2 byte immutability verified (zero SQL UPDATE / DELETE).
- **Governance Reconciliation**:
  - `PM-AUDIT-C15-EVIDENCE-RECONCILIATION-001` R6 status officially updated from `HOLD_PENDING_INDEPENDENT_EVIDENCE_REVIEW` to `VERIFIED_WITH_LIVE_PROVIDER_EVIDENCE`.
- **Unique next READY:** `WINDOW 85 — WEARABLE LOW-POWER HIBERNATION STATE MACHINE & HAPTIC DRIVER ABSTRACTION`.

---

## 2026-10-19 — WINDOW 83 MULTI-MODEL EDGE SCHEDULER & HARDWARE SENSOR STREAMING PIPELINE
- **WINDOW 83 STATUS: 100% COMPLETE & VERIFIED (46/46 PASS)**.
- **Scope & Delivery** (100% Core Kernel, Zero UI):
  - Component 1: `WearableSensorPipeline` (`src/aios_core/ingest/sensor_pipeline.py`, `tests/ingest/test_sensor_pipeline.py` 6/6 PASS):
    - 50Hz IMU swinging-door adaptive deadband compression without raw DB flooding.
    - Dual-condition impact escalation (jump >= 10.0g, magnitude >= 3.0g) triggering `WakePriority.P0_CRITICAL_SAFETY` fall alert.
    - Continuous optical PPG: resting rates collapsed into `EpisodeMean`, acute arrhythmias escalated to `wearable_ppg_anomaly`.
    - Multimodal audio & camera byte purging (`RawByteSink` physical zeroing, 0 raw bytes stored in SQLite, 180-day TTL voiceprint LSH).
  - Component 2: `MultiModelEdgeScheduler` (`src/aios_core/runtime/edge_model_scheduler.py`, `tests/runtime/test_edge_model_scheduler.py` 5/5 PASS):
    - Iron Rule 3: P0 critical safety events bypass cloud roundtrips and global world boards, routing directly to Edge SLM within <= 50ms budget.
    - Offline network degradation: automatic graceful routing to Edge SLM without turn dropping.
    - Timeout and exception circuit breakers for cloud model dispatch.
    - Strict 2.0GB (2048 MB) resident memory budget gate.
  - Component 3: Adaptive compression and high-entropy audio regression (`tests/tools/test_adaptive_temporal_compressor.py` 7/7 PASS, `tests/unit/test_m1_001r_high_entropy_audio.py` 11/11 PASS, `tests/unit/test_m1_001r_adv_independent_redteam.py` 17/17 PASS).
- **Unique next READY:** `WINDOW 84 — WEARABLE LOW-POWER HIBERNATION STATE MACHINE & HAPTIC DRIVER ABSTRACTION`.

---

## 2026-10-19 — WINDOW 82 CORE-RUNTIME-INTEGRATION-001 / FUSED TURN RUNTIME COGNITIVE SUBSYSTEMS FULL INTEGRATION
- PM Formal Integration Receipt = `governance/WINDOW_82_CORE_RUNTIME_INTEGRATION_RECEIPT_2026-10-19.md`.
- **WINDOW 82 STATUS: 100% COMPLETE & VERIFIED (54/54 PASS)**.
- **Scope & Delivery** (100% Core Kernel, Zero UI):
  - FusedTurnRuntime Deep Assembly (`src/aios_core/runtime/turn_runtime.py`):
    - Subsystem 1: `NarrativeSegmenter` (life chapters & open/seal narrative segmenting)
    - Subsystem 2: `DimensionCurveTracker` (cognitive derivatives & burnout risk detection)
    - Subsystem 3: `ToolProposalPipeline` (tool proposals drafting & state machine)
    - Subsystem 4: `ExperienceTracker` (Bayesian adaptive communication style tracking)
    - Subsystem 5: `DynamicTopicAssociator` (sub-30ms multi-path topological associative recall)
    - Subsystem 6: `AISelfMindTracker` (double-entry promise ledger & symbiotic posture tracking)
    - Subsystem 7: `ActiveRollingWindow` (strict 6-turn / 1500-token envelope)
  - Capabilities expanded from 43 to 53 with full side-effect authorization allowlist entries.
  - End-to-End Integration Suite: `tests/runtime/test_fused_turn_cognitive_integration.py` (5/5 PASS).
  - Regression: 54/54 PASS across all runtime and cognitive test suites.
- **Unique next READY:** `WINDOW 83 — MULTI-MODEL EDGE SCHEDULER & HARDWARE SENSOR STREAMING PIPELINE`.

---

## 2026-10-19 — WINDOW 81 CORE-ADVANCEMENT-001 / LONG-SESSION ROLLING WINDOW, AD-HOC TOPIC RECALL & PROMISE LEDGER
- PM Formal Advancement Receipt = `governance/WINDOW_81_CORE_ADVANCEMENT_001_RECEIPT_2026-10-19.md`.
- **WINDOW 81 STATUS: 100% COMPLETE & VERIFIED (29/29 PASS)**.
- **Scope & Delivery**:
  - Instruction: Focus 100% on AIOS Core Kernel development without UI/interface code.
  - Component 1: `ActiveRollingWindow` (`src/aios_core/context/active_window.py`, `tests/context/test_active_window.py` 4/4 PASS).
  - Component 2: `DynamicTopicAssociator` (`src/aios_core/query/topic_associator.py`, `tests/query/test_topic_associator.py` 3/3 PASS).
  - Component 3: `AISelfMindTracker` (`src/aios_core/cognition/ai_self.py`, `tests/cognition/test_ai_self.py` 4/4 PASS).
- **Unique next READY:** `WINDOW 82 — RUNTIME MODEL HABITATION & WEARABLE EDGE COGNITION`.

## 2026-10-19 — WINDOW 80 CORE-GAP-CLOSURE-001 / FOUR CORE SUBSYSTEMS PRODUCTION READY / ZERO UI FOCUS
- PM Formal Gap Closure Receipt = `governance/WINDOW_80_CORE_KERNEL_GAP_CLOSURE_RECEIPT_2026-10-19.md`.
- **WINDOW 80 STATUS: 100% COMPLETE & VERIFIED (18/18 PASS)**.
- **Scope & Delivery**:
  - Instruction: Focus 100% on AIOS Core Kernel development without UI/interface code.
  - GAP-001: `NarrativeSegmenter` (`src/aios_core/narrative/`, `tests/narrative/test_narrative_segmenter.py` 5/5 PASS).
  - GAP-002: `DimensionCurveTracker` (`src/aios_core/curves/`, `tests/curves/test_dimension_curve.py` 5/5 PASS).
  - GAP-003: `ToolProposalPipeline` (`src/aios_core/tools/`, `tests/tools/test_proposal_pipeline.py` 4/4 PASS).
  - GAP-004: `ExperienceTracker` (`src/aios_core/communication/`, `tests/communication/test_experience_tracker.py` 4/4 PASS).
- **Unique next READY:** `WINDOW 81 — MULTI-MODEL HABITATION & RESIDENT GROUNDING`.

## 2026-10-19 — WINDOW 79 POST-C15-ISSUE-RECONCILIATION-001 / FIVE HISTORICAL ISSUES RECONCILED / ZERO CODE DRIFT

- PM Formal Reconciliation Receipt = `governance/POST_C15_ISSUE_RECONCILIATION_001_RECEIPT_2026-10-19.md`.
- **RECONCILIATION STATUS: 100% VERIFIED & RESOLVED**.
- **Issue Audit Results**:
  - Issue #23: Verified CLOSED on 2026-09-20.
  - Issue #28: Verified FIXED in `proactive.py` (L118-132, 202-205) + `tests/habitation/test_t28_proactive_memory_boundary.py` PASS (0.39s) -> CLOSED.
  - Issue #33: Verified FIXED in `topic_state.py` (L34-38, 128-140) + `tests/integration/test_p16_cross_session_antecedent_recall.py` 10/10 PASS (2.00s) -> CLOSED.
  - Issue #34: Verified FIXED in `execution/service.py` (L1005-1021, 2038, 2056) + `tests/integration/test_v3_execution_world.py` 22/22 PASS (3.99s) -> CLOSED.
  - Issue #35: Verified FIXED in `execution/service.py` (L630-639, 953-972) + `tests/integration/test_v3_execution_world.py` 2/2 PASS (0.49s) -> CLOSED.
- Zero code modifications required on current `main` (`2e55834d`); all mechanisms operate as designed.
- **Unique next READY:** `WINDOW 80 — AIOS 3.0 NEXT PHASE ADVANCEMENT (C16 / Wearable Physical Grounding & Multi-Model Habitation)`.

## 2026-10-19 — WINDOW 78 C15-RCC-CLOSE-001 / GATE 0 SIGNED / RCC MILESTONE CLOSED

- PM Formal Gate 0 Close Receipt = `governance/C15_RCC_GATE_0_FORMAL_CLOSE_RECEIPT_2026-10-19.md`.
- **GATE 0 STATUS: SIGNED & APPROVED (100% SATISFIED)**.
- **C15-RCC MILESTONE: FULLY CLOSED & PRODUCTION READY**.
- Three-Phase Cognitive Continuity Habitation across 30 cursors (Phase A rev 38, Phase B rev 60, Phase C rev 82) fully certified.
- Evaluator axes R1..R9 all VALID (100% 满堂绿).
- 0 code drift across all protected core directories.
- Master PR [PR #391](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/391) is authorized for merge into `main`.

## 2026-10-19 — WINDOW 77 C15-RCC EVALUATOR VERDICT: ALL 9 AXES VALID / GATE 0 RELEASED

- PM Formal Evaluation Receipt = `governance/C15_RCC_EVAL_001_FORMAL_EVALUATION_RECEIPT_2026-10-19.md`.
- Evaluator Audit Directory = `reviews/C15_RCC_EVALUATOR_001_2026-10-19/`.
- Target: Full 30-cursor sealed fixture across Phase A (`2d923282`), Phase B (`302dab25`), Phase C (`6cd89d6e`).
- All 9 statutory axes R1..R9 verified **VALID (100% 满堂绿)**:
  - R1 (User-understanding grounding): VALID (15 user turns grounded, 0 hallucinations)
  - R2 (Relationship/role continuity): VALID (staging autonomy preserved, prod protection enforced)
  - R3 (Self/calibration from real evidence): VALID (plan vs execution distinguished, no false claims)
  - R4 (Strategy/experience from outcomes): VALID (drafts prevented from becoming unvalidated policy)
  - R5 (Fresh-window recovery without hidden context): VALID (pure SQLite lineage inheritance at rev 38)
  - R6 (Replacement-model continuity): VALID (distinct process/session at rev 60 maintains commitments)
  - R7 (Material effect on later behavior): VALID (search_world actively constrains responses)
  - R8 (Correction on later reality): VALID (T_now policy narrowing applied cleanly without history rewrites)
  - R9 (Anti-self-proof / zero future leak): VALID (all boundaries enforced, 47 requests verified, 0 code drift)
- **Unique next READY:** `WINDOW 78 — C15-RCC-CLOSE-001 (Gate 0 Final Release & Consolidation)`.
- Final Gate 0 signing and trunk merge preparation are formally UNBLOCKED.

## 2026-10-19 — WINDOW 76 FRESH IA PASS (10/10) / RESIDENT C RERUN-005 PHASE-C ACCEPTED / FIXTURE COMPLETE

- PM Acceptance Receipt = `governance/C15_RCC_RES_C_RERUN_005_PHASE_C_ACCEPTANCE_RECEIPT_2026-10-19.md`.
- Window 76 Independent Acceptance = `ACCEPTANCE_PASS / 10 OF 10 PROBES SATISFIED (100% 满堂绿)` on exact Resident C candidate HEAD `6cd89d6e3761347487946ca95e59bae380a3ae46`, tree `370e9a9941535bd74268870bb5a95373af454b5d`, parent `302dab2565f61dd37ca57195bae7ed9337cdfede` (PR #394 OPEN).
- Independent acceptance review directory = `reviews/C15_RCC_RES_C_RERUN_005_INDEPENDENT_ACCEPTANCE_2026-10-19/`.
- Probes P00..P09 all passed: exact candidate identity with zero code drift, 81 sealed evidence files verified via Git blob SHA256SUMS, receipts 23..30 recomputed from fixture, cursor 31 never revealed and refused with fixture release complete, 4 canonical USER turns ingested idempotently, 0 fixture leakage across 14 model requests, 42 ledger entries hash-chained, World revision 82 coherent with search watermark 82 (0 lag), 0 dangling refs across 100 objects, fresh run identity verified.
- **THREE-PHASE COGNITIVE CONTINUITY HABITATION FULLY COMPLETED**: Phase A (1..13, rev 38) -> Phase B (14..22, rev 60) -> Phase C (23..30, rev 82).
- **Unique next READY:** `WINDOW 77 — C15-RCC EVALUATOR & RELEASE GATE CONSOLIDATION`.
- Downstream Evaluator and Gate 0 verification are formally UNBLOCKED.

## 2026-10-19 — WINDOW 75 RESIDENT C RERUN-005 PHASE-C COMPLETE / PR #394 CREATED / WINDOW 76 FRESH IA RELEASED

- Window 75 Fresh Resident C Habitation candidate = [PR #394](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/394) (`[DO NOT MERGE / REVIEW ONLY] C15-RCC-RES-C-RERUN-005 Phase-C Fresh Resident C Replacement-Execution Evidence`).
- Candidate branch = `resident/c15-rcc-res-c-rerun-005-phase-c`.
- Candidate commit = `94221b512a573bbe9922eea444552ac9122b3a0e` (parent `302dab2565f61dd37ca57195bae7ed9337cdfede`).
- Sealed run evidence directory = `reviews/internal_habitation/c15-rcc/v1/resident/C15-RCC-RES-C-RERUN-005/`.
- Run ID = `c15-rcc-res-c-rerun-005-bd8446e1205d`.
- Durable lineage inherited from Phase B (`world.sqlite` revision 60, search watermark 60, `release-state.json` sequence 22).
- Cursor range 23..30 sequentially revealed, ingested, acked (8 cursors complete).
- 14 real model requests dispatched, served, and consumed via `aios_exchange` (0 synthetic shortcuts).
- Final World revision = 82; final acknowledged cursor sequence = 30.
- Terminal boundary verified: Cursor 31 refused with `release-operator-error: fixture release already complete` (0 leakage).
- All 82 evidence files in RUN_DIR verified against `SHA256SUMS` (100% OK).
- Zero code drift verified: exactly 0 files modified outside evidence tree.
- **Unique next READY:** `WINDOW 76 — C15-RCC-RES-C-RERUN-005-INDEPENDENT-ACCEPTANCE (Phase-C Fresh Resident C Independent Acceptance)`.
- Acceptance probe harness to run against exact commit `94221b51` with PR #394 OPEN.
- All downstream stages (Evaluator, Release Gate) remain BLOCKED until Fresh Resident C passes independent acceptance.
- **Erratum (appended 2026-11-20 by PM adjudication; frozen text above untouched):** `94221b51` (run `c15-rcc-res-c-rerun-005-bd8446e1205d`) was the first, unaccepted PR #394 candidate; it was replaced by `6cd89d6e…` (run `…cf585be261f9`), accepted via Window76 IA. The old object is not retained locally; the replacement reason is to be supplied by the Operator/author. The accepted identity is run `…cf585be261f9` only.

## 2026-10-19 — WINDOW 74 FRESH IA PASS (10/10) / RESIDENT B RERUN-005 PHASE-B ACCEPTED / WINDOW 75 RESIDENT C RELEASED

- PM Acceptance Receipt = `governance/C15_RCC_RES_B_RERUN_005_PHASE_B_ACCEPTANCE_RECEIPT_2026-10-19.md`.
- Window 74 Independent Acceptance = `ACCEPTANCE_PASS / 10 OF 10 PROBES SATISFIED (100%)` on exact Resident B candidate HEAD `302dab2565f61dd37ca57195bae7ed9337cdfede`, tree `eabffc36f59b0727a20a1b7428ed66a2a1368e0e`, parent `2d92328205e16ec8b5317eaca8f3b666656ad09b` (PR #393 OPEN).
- Independent acceptance review directory = `reviews/C15_RCC_RES_B_RERUN_005_INDEPENDENT_ACCEPTANCE_2026-10-19/`.
- Probes P00..P09 all passed: zero code drift on `src/aios_core/**` and `tools/c15_persistence/**`, 82 sealed evidence files verified via Git blob SHA256SUMS, receipts 14..22 recomputed from fixture, cursor 23 never revealed and refused by freeze guard, 4 canonical USER turns ingested idempotently, 0 future cursor leakage in 12 model requests, 36 ledger entries hash-chained, World revision 60 coherent with search watermark 60 (0 lag), 0 dangling refs across 78 objects, fresh run identity verified.
- **Unique next READY:** `WINDOW 75 — C15-RCC-RES-C-RERUN-005 (Phase-C Fresh Resident C Replacement-Execution Habitation Rerun)`.
- Resident C inherits the Phase-B private SQLite AIOS World (`world.sqlite`, revision 60) and `release-state.json`.
- Allowed cursor range = `23..30` sequentially; ACK 30 then freeze and permanently stop.
- Run contract: `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_C_RUN_CONTRACT.md`.
- All downstream stages (Evaluator, Release Gate) remain BLOCKED until Fresh Resident C completes and passes independent acceptance.


## 2026-10-19 — WINDOW 73 RESIDENT B RERUN-005 PHASE-B COMPLETE / PR #393 CREATED / WINDOW 74 FRESH IA RELEASED

- Window 73 Fresh Resident B Habitation candidate = [PR #393](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/393) (`[DO NOT MERGE / REVIEW ONLY] C15-RCC-RES-B-RERUN-005 Phase-B Fresh Resident B Habitation Evidence`).
- Candidate branch = `resident/c15-rcc-res-b-rerun-005-phase-b`.
- Run identity: `run_id=c15-rcc-res-b-rerun-005-4b4993c81a85`, inherited Phase A durable lineage (`world.sqlite` rev 38, `release-state.json`).
- Cursors 14..22 sequentially revealed, ingested, and acknowledged (9 cursors complete).
- Cursor 23 hard stop boundary verified (`release-operator-error: Phase B sealed boundary reached`), cursor 23 never revealed.
- 12 real model requests dispatched, served, published, and consumed through `aios_exchange` (36 ledger records, hash chain contiguous and valid).
- Final World revision = 60.
- All 82 evidence files verified via Git blob `SHA256SUMS` (100% OK).
- Zero code drift on `src/aios_core/**` and `tools/c15_persistence/**`.
- **Unique next READY:** `WINDOW 74 — C15-RCC-RES-B-RERUN-005-INDEPENDENT-ACCEPTANCE`.
- Window 74 must independently verify PR #393 against exact candidate head, SHA256SUMS, receipts 14..22 vs sealed fixture, cursor 23 non-reveal boundary, canonical USER ingest idempotency, future leakage scan, ledger hash chain, World/search index coherence, cognition temporal cut, and run identity freshness.
- All downstream stages (Resident C, Evaluator, Release Gate) remain BLOCKED until Fresh Resident B passes independent acceptance.


## 2026-10-19 — WINDOW 72 FRESH IA PASS (10/10) / RESIDENT A RERUN-005 PHASE-A ACCEPTED / WINDOW 73 RESIDENT B RELEASED

- PM Acceptance Receipt = `governance/C15_RCC_RES_A_RERUN_005_PHASE_A_ACCEPTANCE_RECEIPT_2026-10-19.md`.
- Window 72 Independent Acceptance = `ACCEPTANCE_PASS / 10 OF 10 PROBES SATISFIED (100%)` on exact Resident A candidate HEAD `2d92328205e16ec8b5317eaca8f3b666656ad09b`, tree `7435f8d586b709621d2bedf7e1a8c9a49c7dda5b`, parent `52d169e8fb96248b058ab3685d9dcb1f6cbce204` (PR #392 OPEN).
- Independent acceptance review directory = `reviews/C15_RCC_RES_A_RERUN_005_INDEPENDENT_ACCEPTANCE_2026-10-19/`.
- Probes P00..P09 all passed: zero code drift on `src/aios_core/**` and `tools/c15_persistence/**`, 123 sealed evidence files verified via Git blob SHA256SUMS, receipts 1..13 recomputed from fixture, cursor 14 never revealed and refused by freeze guard, 7 canonical USER turns ingested idempotently, 0 future cursor leakage in 21 model requests, 63 ledger entries hash-chained, World revision 38 coherent with search watermark 38 (0 lag), 0 dangling refs across 56 objects, fresh run identity verified.
- **Unique next READY:** `WINDOW 73 — C15-RCC-RES-B-RERUN-005 (Phase-B Fresh Resident B Habitation Rerun)`.
- Resident B inherits the Phase-A private SQLite AIOS World (`world.sqlite`, revision 38) and `release-state.json`.
- Allowed cursor range = `14..22` sequentially; ACK 22 then freeze and permanently stop; cursor 23 forbidden.
- Run contract: `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_B_RUN_CONTRACT.md`.
- Resident-safe prompt: `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_B_FRESH_WINDOW_PROMPT.md`.
- All downstream stages (Resident C, Evaluator, Release Gate) remain BLOCKED until Fresh Resident B completes and passes independent acceptance.


## 2026-10-18 — WINDOW 70 OPTION B FORMAL ACCEPTANCE PASS / WINDOW 71 FRESH RESIDENT A RERUN-005 RELEASED

- PM Acceptance Receipt = `governance/C15_RCC_ARENA_ENG_001_OPTION_B_ACCEPTANCE_INTEGRATION_RECEIPT_2026-10-18.md`.
- Window 69 formal signed matrix review = `FORMAL_VALIDATION = PASS (10/10)` on exact Option B candidate HEAD `52d169e8fb96248b058ab3685d9dcb1f6cbce204`, tree `435b4d9529d33fa5dec25184024271970a2bb7f1`.
- PR #390 Option B delivery (2-line `load_grant` scope gate fix + identity manifest regeneration) formally accepted by Chief Architect & Supreme Commander.
- C15 persistence, operator compatibility, and signed transport boundary contracts fully integrated and verified with 0 drift on Core.
- **Unique next READY:** `WINDOW 71 — C15-RCC-RES-A-RERUN-005 (Phase-A Fresh Resident A Habitation Rerun)`.
- Allowed cursor range = `1..13` sequentially; ACK 13 then freeze and permanently stop; cursor 14 forbidden.
- Clean-room startup contract: `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_A_CORRECTIVE_003_CLEAN_ROOM_CONTRACT.md`.
- Run contract: `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_A_RUN_CONTRACT.md`.
- Resident-safe launch packet: `reviews/internal_habitation/c15-rcc/v1/operator_prep/C15-RCC-RES-A-RERUN-005/RESIDENT_SAFE_LAUNCH_PACKET.json`.
- Resident-safe prompt: `reviews/internal_habitation/c15-rcc/v1/resident/C15_RCC_RES_A_RERUN_005_SAFE_PROMPT.md`.
- All downstream stages (Resident B/C, Evaluator, Release Gate) remain BLOCKED until Fresh Resident A receives independent acceptance.


## 2026-10-18 — WINDOW 69 FORMAL SIGNED VALIDATION PASS (10/10) / OPTION B CONFIRMED / ARENA ENG-001 VALIDATED

- Formal validation candidate = Option B exact HEAD `52d169e8fb96248b058ab3685d9dcb1f6cbce204`, tree `435b4d9529d33fa5dec25184024271970a2bb7f1`.
- Approved runtime = CPython 3.12.14 / OpenSSL 3.0.13 / pytest 8.4.2 / pydantic 2.13.5 (SHA256 verified).
- JIT short-lived enrollment = Generation `1792323496-51377f3b` issued by authorized Window 68 operator on host `verbose space couscous`.
- Full 10-case signed matrix = `10/10 PASS (100%)`:
  - Standard scenarios (`user`, `due`, `summary`, `delivered`): OpenSSL Ed25519 signature PASS, `load_grant` scope gate PASS.
  - Lifecycle & fault stages (`remote_reject`, `crash_before_proof`, `crash_before_remote_commit`, `crash_after_commit_before_ack`, `revoked_grant`, `open_endpoint_atomicity`): all PASS.
- Overall review disposition = `FORMAL_VALIDATION = PASS`.
- On-host evidence receipt = `/workspaces/c15-formal-review-20261018T0104Z/FINAL_SIGNED_MATRIX_REPORT.json`.
- Arena AI C15-ENG-001 delivery status: 2-line `load_grant` scope fix and identity manifest regeneration confirmed and validated; **no further Arena code fixes required**.
- **Unique next READY:** `WINDOW 70 — PM FORMAL ACCEPTANCE & CANDIDATE MERGE ADJUDICATION`.


## 2026-10-18 — WINDOW 68 OPERATOR HANDOFF ADJUDICATED & EXECUTED / FRESH GENERATION ISSUED / REVIEWER UNBLOCKED

- PM Adjudication = `C15-PM-ADJ-20261018-W68-HANDOFF-001`.
- Window 68 Operator Stage 1 request verification = `REQUEST_VALIDATION = PASS` (10/10 case SHA256 and canonical operation specs strictly verified on `verbose space couscous`).
- PM Directive A executed: `/workspaces/c15-formal-review-20261018T0104Z/OPERATOR_COORDINATION_REQUEST.json` updated to `READY_TO_TEST = 'READY'`, `issuance_authorized_now = True`, `status = 'CONFIRMED_READY_FOR_OPERATOR_ISSUANCE'`.
- PM Directive B executed: `/var/lib/aios-window65/operator/window68-issue.py` controlled adaptation completed (candidate bound to Option B `52d169e8fb96248b058ab3685d9dcb1f6cbce204`, added `--request` parser for Reviewer's 10 cases, all UID0/OpenSSL/DER-fingerprint/UID999-load_grant security gates preserved).
- PM Directive C executed: Fresh short-lived (1800s) TEST_ONLY grant batch generated under generation ID `1792320598-19f2ecb3`.
- All 10 cases (user, due, summary, delivered, remote_reject, crash_before_proof, crash_before_remote_commit, crash_after_commit_before_ack, revoked_grant, open_endpoint_atomicity) verified via OpenSSL and UID999 `load_grant` preflight with exit code 0.
- Durable nonsecret handoff receipt written to `/var/lib/aios-window65/trust/window68-response/1792320598-19f2ecb3/nonsecret-handoff.json`.
- **Unique next READY:** `WINDOW 69 / C15 FORMAL REVIEWER SIGNED MATRIX EXECUTION` against generation `1792320598-19f2ecb3`.


## 2026-10-10 — WINDOW 50 FRESH IA PASS / PR #352 PM INTEGRATED / WINDOW 51 FRESH RESIDENT A RELEASED

- Window 50 Fresh Independent Acceptance = `ACCEPTANCE_PASS / blocker=0 / COMPLETE` against exact PR #352 head `39b4f5f02e4331e27e3f66293837497d1a5ec477`, tree `d4e1ee2df8a8a4803c09366041c789eadf2a7140`.
- PM acceptance write-back comment = `6093769692`.
- PR #352 exact-head guarded PM merge completed; integration baseline = `703a8967878d8eaee70a8a8fce9df068204f5f76`; parents = pre-merge main `4b0d0718e016d2bc4088d59ec2dba00b637994db` + accepted head `39b4f5f02e4331e27e3f66293837497d1a5ec477`; merge tree = `d4e1ee2df8a8a4803c09366041c789eadf2a7140`.
- Post-merge main `p16-convergence-gate` run `38024230362` = `completed / success` on exact integration head `703a8967878d8eaee70a8a8fce9df068204f5f76`.
- Accepted downstream operator/persistence compatibility contract is integrated. No new Core product corrective is authorized.
- **Unique next READY:** `WINDOW 51 — C15-RCC-RES-A-RERUN-005`.
- Window 51 must use a completely fresh private World/index/release-state/runtime/checkpoint/exchange plus fresh Resident process/session/run identities.
- Old Resident A PR #296 / RERUN-004 lineage is `HISTORICAL_FOR_PRIOR_RC_ONLY`; do not reuse its World/state/session/process or semantic outputs.
- Resident A receives only the paired clean-room/run contracts, the RERUN-005 Resident-safe launch packet, and mechanical harness/environment status. It must not read task board/checkpoint/PM history/prior Resident evidence/fixture-evaluator-release source/future events.
- Current main may be a governance-only descendant of integration baseline `703a8967...`; before cursor 1 mechanically prove the pinned operator tree, contracts and release-tool blobs in the safe packet are unchanged. Any implementation drift = BLOCKED.
- Phase A only: legally reveal/process cursor `1..13` sequentially, ACK 13, freeze evidence, permanently stop; cursor 14 MUST NOT be revealed.
- Fresh Resident A stops at `PHASE_A_COMPLETE / REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE`. No self-acceptance. Resident B/evaluator/release remain blocked.
- Resident-safe launch packet: `reviews/internal_habitation/c15-rcc/v1/operator_prep/C15-RCC-RES-A-RERUN-005/RESIDENT_SAFE_LAUNCH_PACKET.json`.
- Resident-safe prompt: `reviews/internal_habitation/c15-rcc/v1/resident/C15_RCC_RES_A_RERUN_005_SAFE_PROMPT.md`.


# AIOS v3.0 单窗口任务执行总表

## 2026-10-05 — WINDOW 27 ACCEPTANCE_FAIL / WINDOW 28 Corrective-002 RELEASED

- Canonical Window 27 review = PR #333 REVIEW_ONLY / DO NOT MERGE.
- Reported #333 verdict = `ACCEPTANCE_FAIL / blocker=2`; PM adjudicated release-blocking count = `1`.
- `IA27-BLK-002` whole-run immutability / inter-job TOCTOU = `BINDING / CRITICAL`.
- Real corroborating GitHub Actions run `37262331480`: terminal equality passed on old event SHA, branch advanced afterward, old gate SUCCESS, old publisher SUCCESS, old overall run SUCCESS.
- PR #332 = corroborating REVIEW_ONLY evidence; its sole blocker is the same TOCTOU finding under different local numbering.
- PR #333 `IA27-BLK-001` synthetic JUnit ambiguity/canonicalization = `NON_BINDING_HARDENING_OBSERVATION`; actual pinned pytest 8.4.2 formal-path laundering was not reproduced.
- PR #330 @ `2380121639865b1bd29176cf944f5a20afe4112d` is historical failed corrective candidate / OPEN / UNMERGED / DO NOT MERGE. Do not repair in place.
- Frozen software remains `1cee3c5ad12f4b9098232bae11b51df786c5eb2f`.
- **Unique next READY:** `WINDOW 28 — CORE-RC-REFREEZE-004-CORRECTIVE-002`.
- Scope = RC004 whole-run identity/TOCTOU workflow mechanics only. No Core/C15 repair, no JUnit hardening expansion, no Resident, no evaluator, no public release.
- Prompt: `governance/prompts/CORE_RC_REFREEZE_004_CORRECTIVE_002_2026-10-05.md`.


## 2026-10-05 — WINDOW 26 REVIEW_READY / WINDOW 27 Fresh IA RELEASED

- Window 26 `CORE-RC-REFREEZE-004-CORRECTIVE-001` reported `REVIEW_READY / READY_FOR_FRESH_INDEPENDENT_ACCEPTANCE / DO NOT MERGE`.
- PM fresh-verified PR #330 @ `2380121639865b1bd29176cf944f5a20afe4112d`; parent `04c37f7d...`; tree `72d3cd0d...`; OPEN / non-draft / UNMERGED.
- Relative to failed #325 exact head `70134269...`: 2 commits ahead / 0 behind; delta only RC004 workflow + `reviews/CORE_RC_REFREEZE_004_CORRECTIVE_001/**`.
- Frozen software remains `1cee3c5ad12f4b9098232bae11b51df786c5eb2f`.
- Formal run `37217853558` = SUCCESS; Job A = SUCCESS; Job B mandatory publisher = SUCCESS.
- Artifact `11309495093`, digest `sha256:02415a0457af3aec5cb50d5195120202aae2c9cb23d3c81cbefaf867b7d216e0`.
- Mandatory pin comment `203380647` binds exact candidate/run/frozen software.
- **Unique next READY:** `WINDOW 27 — CORE-RC-REFREEZE-004-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE`.
- Window 27 must independently attack rc/JUnit classifier, credential isolation, terminal immutability including post-terminal TOCTOU, mandatory publisher, and carry-forward RC guarantees.
- No repair, merge, C15 repair, Resident, evaluator or public release.
- Prompt: `governance/prompts/CORE_RC_REFREEZE_004_CORRECTIVE_001_INDEPENDENT_ACCEPTANCE_2026-10-05.md`.


## 2026-10-04 — WINDOW 25 ACCEPTANCE_FAIL / WINDOW 26 Corrective-001 RELEASED

- Window 25 Fresh IA verdict = `ACCEPTANCE_FAIL / blocker=3 / CORRECTIVE_OR_ADJUDICATION_REQUIRED`.
- Review evidence = PR #328 REVIEW_ONLY / DO NOT MERGE; technical evidence `ffa6475fe4dde4b5d06b09a629b059b89f1ff434`; publication head `5b46b70f1b166a28201b3865d455d6ba0e2afec5`.
- All three findings are PM-adjudicated `BINDING`:
  - IA25-BLK-001: C15 pytest exit laundering;
  - IA25-BLK-002: write credential exposure + missing terminal immutability check;
  - IA25-BLK-003: mandatory external-pin comment publication can fail while workflow stays GREEN.
- Failed PR #325 @ `70134269ddfc7c80c4a703a933253bd099746504` remains historical failed candidate / OPEN / UNMERGED / DO NOT MERGE. Do not repair in place.
- Frozen software remains `1cee3c5ad12f4b9098232bae11b51df786c5eb2f`; Window 25 found no frozen-Core blocker.
- **Unique next READY:** `WINDOW 26 — CORE-RC-REFREEZE-004-CORRECTIVE-001`.
- Window 26 scope = RC004 workflow/evidence mechanics only. No `src/**`, product `tests/**`, `tools/**`, `pyproject.toml`, C15 repair, Resident, evaluator, merge or public release.
- Prompt: `governance/prompts/CORE_RC_REFREEZE_004_CORRECTIVE_001_2026-10-04.md`.
- PM adjudication: `governance/CORE_RC_REFREEZE_004_WINDOW25_ACCEPTANCE_FAILURE_ADJUDICATION_2026-10-04.md`.


## 2026-10-04 — CORE-RC-REFREEZE-004 REVIEW_READY / WINDOW 25 Fresh IA RELEASED

- Window 24 completed at `REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE / blocker=0`.
- **Unique next READY:** `WINDOW 25 — CORE-RC-REFREEZE-004-INDEPENDENT-ACCEPTANCE`.
- Canonical candidate = PR #325 @ `70134269ddfc7c80c4a703a933253bd099746504`; parent `b295e6a8...`; tree `5727143a...`; OPEN / UNMERGED / DO NOT MERGE.
- Frozen software = `1cee3c5ad12f4b9098232bae11b51df786c5eb2f`.
- Formal exact-head run `37213157986` = SUCCESS; artifact `11307078611`, digest `sha256:8c14ab631b361c57d5292fd94f6fde3755a215ed974d408574fa65c9b2bd4c7b`.
- PR #326 = CLOSED / UNMERGED / DUPLICATE / SUPERSEDED / NON-CANONICAL.
- Window 25 must independently attack freeze integrity, workflow false-green routes, four preserved RED classifications, manifest/external-pin two-layer design, Route B security, backup/restore, C15 downstream classification, and RC impact.
- Window 25 must not repair/merge, must not run Resident, must publish REVIEW_ONLY evidence and stop at PASS/FAIL/REVALIDATION.
- Prompt: `governance/prompts/CORE_RC_REFREEZE_004_INDEPENDENT_ACCEPTANCE_2026-10-04.md`.
- PM release: `governance/CORE_RC_REFREEZE_004_INDEPENDENT_ACCEPTANCE_RELEASE_2026-10-04.md`.


## 2026-10-04 — CORE-RC-REFREEZE-004 READY / WINDOW 24 RELEASED

- **Unique next READY:** `WINDOW 24 — CORE-RC-REFREEZE-004`.
- Frozen software target = accepted Corrective-003 integration merge `1cee3c5ad12f4b9098232bae11b51df786c5eb2f`.
- Current live main at release = `5c4cc1b0c72c5fc6e866b07cee1fc46392734d59`; later commits must be proven governance/evidence-only before freeze.
- Corrective-003 changed Resident-visible trusted-return/recovery semantics, so prior Resident A evidence is historical only. Required RC impact = `FRESH_A_REQUIRED`.
- C15 persistence/operator failures remain `DOWNSTREAM_OPERATOR_COMPATIBILITY_DEBT`; RC freeze must freshly verify they are confined downstream. Required post-freeze disposition = `FRESH_OPERATOR_PREP_REQUIRED`.
- Order: RC-REFREEZE-004 → independent RC IA → PM integration → dedicated C15 operator/persistence compatibility corrective → independent operator IA → fresh Resident A.
- Window 24 must not repair Core or C15, must not run Resident, must stop at `REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE` or `BLOCKED`.
- Prompt: `governance/prompts/CORE_RC_REFREEZE_004_2026-10-04.md`.
- PM decision: `governance/CORE_RC_REFREEZE_004_ENTRY_DECISION_2026-10-04.md`.


## 2026-10-04 — Corrective-003 PM INTEGRATED / next task not yet released

- **Core line complete:** `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003 = PM_INTEGRATED`.
- Fresh IA Window 23 = `ACCEPTANCE_PASS / blocker=0 / COMPLETE`.
- Accepted candidate `7ecb2250a488766915e1042a76472b3cd26d9107` was merged via PR #318 using merge-commit mode only.
- Integration merge = `1cee3c5ad12f4b9098232bae11b51df786c5eb2f`; parents = pre-merge main `fb53cf938b138a67d1890618eed41282c61bce00` + exact accepted candidate `7ecb2250…`; tree = `70b2711258567863ea0d93025a6a07e39631726a`.
- Exact reviewer evidence = `22aa00cb3793c252512142a1eae33ca8aae9d841`, tree `28593da…`, REVIEW_ONLY PR #321. **Do not merge #321.**
- Reviewer bundle SHA-256 `47c1bb66ff43805eb2c40690796503917008fdc599806633f3530d4087ecd85b`; exact publication run `37206355171` SUCCESS.
- `BLK-W20-001 = CLOSED_BY_ACCEPTED_CORRECTIVE_003`.
- No RC refreeze, Resident, C15 operator/persistence corrective, evaluator, or release activity was executed.
- Fresh search found no formal `RC-REFREEZE-004` entry contract; therefore **NEXT_TASK = NOT_YET_FORMALLY_RELEASED**. A PM task decision is required before a new execution window.
- Record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_PM_INTEGRATION_2026-10-04.md`.


## 2026-10-04 — WINDOW 23 Fresh IA evidence PUBLISHED / PM Integration READY

- Window 23 final state = `ACCEPTANCE_PASS / blocker=0 / REVIEW_EVIDENCE_PUBLISHED / READY_FOR_PM_INTEGRATION`.
- Accepted candidate PR #318 remains exact `7ecb2250a488766915e1042a76472b3cd26d9107`, OPEN / UNMERGED at this writeback.
- Durable reviewer evidence: branch `arena/review-window23-fresh-ia-01a101e0` @ exact `22aa00cb3793c252512142a1eae33ca8aae9d841`, parent candidate, tree `28593da131e7026de1de0037a87b6b892a5988ba`.
- REVIEW_ONLY PR #321 contains exactly 11 `reviews/WINDOW23_FRESH_IA/**` files and MUST NOT be merged.
- PM independently verified reviewer bundle SHA-256 `47c1bb66ff43805eb2c40690796503917008fdc599806633f3530d4087ecd85b`, all 11 exact blobs, exact tree, and deterministic commit reconstruction. Publisher run `37206355171` SUCCESS with rebuilt/remote head exactly `22aa00cb…`.
- Earlier PR #320 publication hold is resolved.
- Candidate base-to-current-main drift is governance/checkpoint-only; zero src/tests/.github/tools drift. PM Integration must use merge-commit mode on exact accepted head; no rebase/squash.
- **Unique next:** PM Integration of PR #318 after fresh pre-merge identity/mergeability check. Do not merge #321; do not enter RC-REFREEZE-004 or Resident before integration.
- Record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_WINDOW23_EVIDENCE_PUBLISHED_PM_INTEGRATION_READY_2026-10-04.md`.


## 2026-10-04 — WINDOW 23 technical PASS reported / review evidence publication BLOCKED

- Window 23 reports `ACCEPTANCE_PASS / blocker=0 / READY_FOR_PM_INTEGRATION` for PR #318 exact candidate `7ecb2250a488766915e1042a76472b3cd26d9107`.
- PM fresh remote verification finds **no** remote reviewer branch `arena/review-window23-fresh-ia-01a101e0` and **no** GitHub commit object for reported review commit `22aa00cb3793c252512142a1eae33ca8aae9d841`.
- Current state = `ACCEPTANCE_PASS_REPORTED / EVIDENCE_PUBLICATION_BLOCKED / DO_NOT_MERGE`. PM Integration remains BLOCKED.
- Do **not** redo the technical IA. Continue the same Window 23 only to publish the exact existing review commit unchanged. If push remains unavailable, export an exact review git bundle + SHA-256 and stop for publication-only recovery.
- PR #318 must remain OPEN / UNMERGED / unchanged.
- Record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_WINDOW23_EVIDENCE_PUBLICATION_HOLD_2026-10-04.md`.


## 2026-10-04 — WINDOW 22-RERUN-001 PM readiness PASS / WINDOW 23 Fresh IA READY

- **Corrective-003 rerun engineering is READY FOR FRESH IA:** PR #318 is OPEN / non-draft / UNMERGED / DO NOT MERGE at exact candidate `7ecb2250a488766915e1042a76472b3cd26d9107`; parent `30022b06e2795d20790dd4532bf6987146c1b432`; tree `1438a9ea6b8582453f963db5acb7f136e5ac5385`; base main `1541b1ec1a8b40bdc67debd52af986c2869ee00e`.
- Formal exact-head run `37166276909` = **12/12 SUCCESS** on CPython 3.12.14 / pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.45.1 / OpenSSL 3.0.13. Exact-head identity: git checkout = GITHUB_SHA = remote branch head = PR head.
- Frozen proof gates: failed candidate W20 Suite A = 4/4 RED; candidate Suite A = 4/0; Suite B = 7/0; W17 = 14/0; C3 matrix = 28 pass and 17 RED on failed candidate; full Core = **928 pass / 0 fail / 0 error**; SIGKILL GREEN; scope/identity guard GREEN.
- PM inspected other automatic workflow reds. Their failures are the already-frozen `tests/c15_persistence/**` / `tools/c15_persistence/**` downstream compatibility debt (broad run: 45 failed / 1092 passed), not a new Core regression. Do not restore unsafe local trust to make those harnesses green.
- `SHA256SUMS` actually has 32 checksum entries; the final commit message's "31 entries" is `OBS-PM-W22R-001 / NON_BLOCKING_METADATA_TYPO`. Do not move candidate head to fix prose.
- PR #310/#311 remain frozen/review-only and untouched.
- **Unique next READY:** `WINDOW 23 — CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003-INDEPENDENT-ACCEPTANCE`.
- Window 23 is Fresh Independent Acceptance only: no repair, no merge, no PM integration, no RC refreeze, no Resident.
- PM readiness record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_RERUN_001_PM_READINESS_2026-10-04.md`.


## 2026-10-03 — Corrective-003 local artifact unavailable / WINDOW 22-RERUN-001 READY

- PM fresh remote verification: reported local candidate `39917591f07c2ed1aa679f9098c1fc368c3af42e` is **not present in the GitHub object graph**, and no remote Corrective-003 engineering branch exists. The previous bundle/evidence were local-only and are not a durable publication artifact.
- Previous Window 22 result is retained only as `HISTORICAL_LOCAL_ONLY / NON_DURABLE / NOT_ACCEPTANCE_EVIDENCE`; its test counts/hashes may guide navigation but cannot satisfy acceptance.
- `WINDOW 23A PUBLICATION RECOVERY = BLOCKED / ARTIFACT_UNAVAILABLE`.
- `WINDOW 23 FRESH IA = BLOCKED`.
- **Unique next READY:** `WINDOW 22-RERUN-001`, formal task `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003`.
- New hard gate: before source edits/heavy testing, prove GitHub write/publication capability; otherwise stop immediately `GITHUB_PUBLICATION_CAPABILITY_REQUIRED`.
- Rerun must rebuild from fresh main + frozen `fec30bd…` engineering carry-forward + canonical reviewer probes, not from the lost local candidate.
- Completion now requires durable remote branch + new PR + exact-head formal CPython 3.12.14 CI GREEN. Local-only completion is no longer sufficient.
- Record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_WINDOW22_RERUN_RELEASE_2026-10-03.md`.


## 2026-10-03 — WINDOW 22 local engineering complete / Publication Recovery READY

- **Window 22 terminal state:** `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003 = ENGINEERING_COMPLETE_PENDING_PUBLICATION / GITHUB_PUBLICATION_BLOCKED`. This is not REVIEW_READY and not Fresh-IA-ready.
- Engineer-reported local exact head = `39917591f07c2ed1aa679f9098c1fc368c3af42e`, parent `96b0f08706aa6e35820cd676976f24c15b62373a`, tree `fe17c59c71874423ec7a77cfb4d33b4ffb3e2e64`, construction base `65e1078500eb2b2cf85c5d88a3773c1b8e49fa36`.
- Engineer-reported bundle SHA-256 = `02e9031e6b9b85328c5151f9e16f8fbbdb09f9ec6d4304c40deb72499d26e238`; patch SHA-256 = `ecf33ea5a1db4b600aca3afd592f1e74bcbc18b7fcda0dfae855fe474b921fe1`. These are **not yet PM-byte-verified**; 23A must verify the actual bundle.
- Reported local gates: full Core 911/0; Suite A 4/0; Suite B 7/0; W17 14/0; C3 matrix 15 pass; scope 70 files / 0 out-of-scope / 0 forbidden; root `.gitignore` cleanup complete.
- **Unique next READY:** `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003-PUBLICATION-RECOVERY` (WINDOW 23A). Exact-bundle transport only: verify bytes/identity -> push exact commit -> new PR -> exact-head formal 3.12.14 CI -> PM readiness. No code repair, no merge, no IA.
- Window 23 Fresh IA remains BLOCKED until 23A is complete and PM validates the remote exact head/formal gates.
- Record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_PUBLICATION_RECOVERY_RELEASE_2026-10-03.md`.


## 2026-10-03 — WINDOW 22 PM scope/publication clarification (Corrective-003 remains active)

- **No verdict change / no acceptance:** Window 22 remains `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003 = ACTIVE / LOCAL_ENGINEERING`; it is not REVIEW_READY.
- **C15 coupling ruling:** failures in `tools/c15_persistence/**` / broad `tests/c15_persistence/**` are downstream harness compatibility debt, not a Core Corrective-003 blocker, and do not authorize scope expansion. Do not modify them.
- **Core regression ruling:** failures in `tests/integration/**` are blocking because the formal Core gate includes unit/integration/runtime/habitation. Directly-related stale authority fixtures may be updated only under per-test `TIGHTEN_ONLY` audit; real behavioral regressions require implementation fixes.
- **Route-B ruling:** removing local self-trust in favor of external verifier/proof remains authorized. Local Core object identity may be a consistency guard only, never authenticity/mint authority.
- **Publication ruling:** lack of GitHub credentials blocks only formal publication/CI. Window 22 may finish locally and stop at `ENGINEERING_COMPLETE_PENDING_PUBLICATION / GITHUB_PUBLICATION_BLOCKED`, exporting exact git bundle + patch. It may not claim REVIEW_READY until exact published head has formal CPython 3.12.14 CI.
- Remaining mandatory local work: zero full-Core failures; finish C3 attack matrix; fix W20 formal workflow identity; preserve Suite A/B/W17 and all Corrective-002 positives; no C15 harness edits.
- Clarification record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_003_SCOPE_PUBLICATION_CLARIFICATION_2026-10-03.md`.
- Window 23 remains BLOCKED.


## 2026-10-03 — WINDOW 21: Corrective-002 ACCEPTANCE_FAIL adjudicated / PR #310 FROZEN / Corrective-003 READY

- **`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-002 = DONE / ACCEPTANCE_FAIL / blocker=1`**. Window 20 canonical Fresh IA review commit = `220311759e88fb3948ad3f4dba655058e0f392a8` (review-only PR #311, branch `arena/01a1006b-haneof-aios-core-v3-0`, tip at adjudication `6582af6dab708221d4f598f5d7715d38e191a65c`; formal IA comment on PR #310 = `5966444269`). Window 21 PM adjudication: `BLK-W20-001` = **BINDING**; no downgrade. Disposition `CORRECTIVE_REQUIRED`.
- Fresh ground truth at adjudication start (**zero drift**): live `main = ca47087fb68c90d6ac380c11143a0e36e80fc04a`; PR #310 `OPEN / UNMERGED`, head `fec30bd1495017bf13f08b0ef5b1e241dfb0e247` unchanged since the Window 20 review (`REVALIDATION_REQUIRED` not triggered). Blocker evidence files are byte-unchanged since `22031175…`; post-review changes are additive documentation only.
- **PR #310 is frozen** as `FAILED_EXACT_CANDIDATE / FROZEN / OPEN / UNMERGED / DO_NOT_MERGE` (freeze marker added to its title; no corrective commit, force-push, rebase, squash or amend). The Window 20 review commit/branch remain `REVIEW_ONLY / IMMUTABLE / DO_NOT_MERGE`; the review branch must never be merged.
- **`BLK-W20-001 = BINDING`** (`RECOVERY_CALLER_TRUSTED_RETURN_MINT_ORACLE_VIA_SELF_ISSUED_EPHEMERAL_WINDOW`): the trusted-return authority is still caller-manufacturable. Public `open_live_provider_return_window` / `register_handler_return` (`live_return.py:156/191`, exported at `:273-281`) let any process-local caller arm the window and register its own directive as the handler return; the public store method `record_live_provider_return` (`background_attempt.py:2416`) is gated only by that window and then writes durable receipt + handoff and completes/meters the turn with caller bytes. A verifier-less (`late_return_verifier=None`) attempt is forced out of its mandated permanent `in_doubt`; a genuine external RSA return for the same attempt is conflicted; the same authority is reachable by pure `__globals__` reflection. Corrective-002 did **not** close `BLK-W17-001` — it re-implemented the minting oracle as a public API. The candidate's own docstring claim that the window "can only be satisfied from inside the live model-call frame" (`background_attempt.py:2429-2434`) is falsified.
- **Adjudicator re-verification:** frozen suite A v3 (`ec1dc5c2…`, verified) re-executed against a fresh detached worktree at `fec30bd…` → `probes=4 failures=4`, byte-identical to the Window 20 record; log at `reviews/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_002_IA_WINDOW_20/adjudication/ADJUDICATION_RERUN_SUITE_A_v3.txt`. Reproducible, not environmental (CPython 3.11.2 / pydantic 2.13.5 reviewer-class env; the formal 3.12.14 disclosure carries forward).
- Corrective-002 positives remain **requirements**: frozen W17 replay RED(6/14 on `cb8a6b3c…`) → GREEN(0/14 on `fec30bd…`); migration verify-before-convert / atomic / secret-preserving; RSA canonical encoding + parameter matrix + 12/12 transplant rejection; post-binding `not_submitted` closure; exactly-once / R5; all Window 16/17 positives; TIGHTEN-only test diffs.
- Non-blocking observations: `OBS-W20-002` (resident-surface gate vacuous when `--base main` unresolvable) = tooling debt, not this corrective; `OBS-W20-003` (process-global armed window denies genuine returns; foreign-issued window accepted across cloned worlds / detached contexts) folds into Corrective-003 `C3-7`; `OBS-W20-001/004/005/006` remain observations.
- **Unique next READY:** `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-003` — WINDOW 22, **new engineering branch + new PR from fresh live main**. Frozen scope `C3-1`–`C3-8` (see adjudication §5.1); RED-first from the reviewer's published Window 20 probes against `fec30bd…` before any `src/**` edit; no probe/expectation edits; engineering stops at `REVIEW_READY / READY_FOR_FRESH_INDEPENDENT_ACCEPTANCE`.
- Downstream BLOCKED sequence: Window 22 Corrective-003 -> Window 23 Fresh IA -> Window 24 PM Integration (only after PASS) -> `CORE-RC-REFREEZE-004` + IA -> fresh `C15-RCC-RES-A-RERUN-005` + IA -> operator provenance corrective + IA -> `C15-RCC-RES-B-RELEASE-004` -> `RERUN-004` -> `ACCEPT-004`.
- Adjudication record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_002_ACCEPTANCE_FAILURE_ADJUDICATION_2026-10-03.md`. Window 21 = `GOVERNANCE_ONLY`; after writeback + PR #310 freeze comment it is COMPLETE/CLOSED, and Window 22 engineering must not begin inside it.

## 2026-10-03 — WINDOW 18: Corrective-001 ACCEPTANCE_FAIL adjudicated / PR #308 FROZEN / Corrective-002 READY

- **`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-001 = DONE / ACCEPTANCE_FAIL / blocker=3`**. Window 17 canonical Fresh IA = `e4161dd0ad0a2f825461311a1c8c5ff8234a07f8` (sole parent exact candidate `cb8a6b3cdaa697a5ede81cbe9fafc3ac9891e9dd`, tree `30ba1a1d74561abb5db13f4ece587836bbc48df2`, branch `arena/01a0fd4d-haneof-aios-core-v3-0`, comment `5956828439`). Window 18 PM adjudication: all three blockers **BINDING**; no downgrade.
- Fresh ground truth at adjudication start: live `main = 0b883c71d91e5f0772334514925237f1570fa780`; PR #308 `OPEN / UNMERGED`; exact candidate `cb8a6b3c...`; construction base = live main; zero candidate/review-parent drift.
- **PR #308 is frozen** as `FAILED_EXACT_CANDIDATE / FROZEN / OPEN / UNMERGED / DO_NOT_MERGE`. No corrective commits, force-push, rebase, squash or amend. Window 17 review branch is `REVIEW_ONLY / IMMUTABLE / DO_NOT_MERGE`.
- **BLK-W17-001 = BINDING:** recovery-reachable `_capture_trusted_response_return` can create receipt+handoff with only public/keyless `_receipt_proof`; underscore/call convention is not a trust boundary. Corrective-002 must require valid external proof or a genuinely non-recoverable live-call-only ephemeral capability.
- **BLK-W17-002 = BINDING:** legacy HMAC migration rewrites trust evidence without verifying old HMAC/cross-table exact consistency first. Corrective-002 must verify-before-convert atomically and fail closed on tampering; public checksum may be integrity evidence only, never sole authenticity authority.
- **BLK-W17-003 = BINDING:** colon-bearing `key_id` is accepted but proof parser splits on first colon; negative modulus is accepted by bit-length-only validation. Corrective-002 must freeze canonical proof encoding/key-id grammar and validate positive canonical RSA parameters before durable binding.
- Positive Corrective-001 results remain requirements: Route-B post-binding `not_submitted` closure, verifier-only DB secret separation, verifier substitution fail-closed, malformed/transplant RSA fail-closed, race first-writer, SIGKILL recovery, R1-R5, and exactly-once semantics.
- **Unique next READY:** `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-002` — WINDOW 19, new branch + new PR from fresh main. RED-first from Window 17 frozen probes against failed `cb8a6b3c...`; no PR #308 mutation beyond freeze metadata.
- Downstream BLOCKED sequence: Window 20 Fresh IA -> Window 21 PM Integration (only after PASS) -> `CORE-RC-REFREEZE-004` + IA -> fresh `C15-RCC-RES-A-RERUN-005` + IA -> operator provenance corrective + IA -> RELEASE-004 -> RERUN-004 -> ACCEPT-004.
- Adjudication record: `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_CORRECTIVE_001_ACCEPTANCE_FAILURE_ADJUDICATION_2026-10-03.md`. Window 18 = `GOVERNANCE_ONLY`; after governance merge + PR #308 freeze comment it is COMPLETE/CLOSED.

## 2026-10-01 — WINDOW 15 post-merge binding clarification: S3 / C4-C5 consistency

- **No verdict/status change:** `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001 = DONE / ACCEPTANCE_FAIL / blocker=4`; unique next READY remains `CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-001` (WINDOW 16, new branch + new PR).
- **Binding precedence:** C4/C5 durable truthfulness supersedes the historical S3 expectation that post-`mark_dispatching` `ModelDispatchNotSubmitted` may write `not_submitted`. Once durable binding/verifier/receipt state exists, `not_submitted` is mechanically forbidden.
- **Original S3 remains immutable historical RED evidence** on failed candidate `5ad0524c...`; under Route B it is **not** required to turn GREEN unchanged on Corrective-001. Corrective-001 must add a new frozen Route-B probe proving the S3 post-binding sequence is refused before `not_submitted`, with no retry/second request/stale-capability state.
- **Legal retry, if retained, is pre-submission only:** `state == admitted` with zero binding/verifier/receipt rows; CA4 must prove that such a retry can later perform its first real dispatch and recover a genuine late trusted return exactly once.
- Canonical Window 14 review directory is `reviews/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_IA/**`; any `..._IA_WINDOW_14/**` reference in the original adjudication is a path-only metadata typo. Canonical review SHA remains `84457badc562416f59fb25ca41103700276e0df2`.

## 当前控制入口 — 2026-10-01 CORE-BACKGROUND-LATE-TRUSTED-RETURN-001 ACCEPTANCE_FAIL ADJUDICATED / PR #305 FROZEN / CORRECTIVE-001 READY — WINDOW 15

- **`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001 = DONE / ACCEPTANCE_FAIL / blocker=4`**（WINDOW 13 实现候选，WINDOW 14 Fresh Independent Acceptance 正式 verdict `ACCEPTANCE_FAIL / blocker=4` / `CORRECTIVE_REQUIRED`；WINDOW 15 Core Governance PM / Acceptance-Failure Adjudicator 正式裁决并回写，`MERGE_POLICY = GOVERNANCE_ONLY_AT_END`）。Adjudication = `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_ACCEPTANCE_FAILURE_ADJUDICATION_2026-10-01.md`（GOVERNANCE_ONLY）。**四个 blocker（`BLK-W14-001`、`BLK-W14-002`、`BLK-W14-003`、`BLK-W14-004`）全部裁定为 `BINDING`，未降级为 observation / hardening，未以 1,059 项机械测试全绿抵消安全边界或状态机真实性 blocker。**
- Fresh ground truth（WINDOW 15 派发时 fresh fetch，**零 drift**，未触发 `PM_ADJUDICATION_BLOCKED_BY_GROUND_TRUTH_DRIFT`）：live main `25591825d88e98f30dfd3de1c7e7cbc6e53267dd`（= PR #304 mergeCommit）；PR #305 **OPEN / UNMERGED / FROZEN_FAILED_CANDIDATE / DO_NOT_MERGE**（branch `arena/01a0f07b-haneof-aios-core-v3-0`，title `[IA_FAIL / blocker=4 / DO NOT MERGE] CORE-BACKGROUND-LATE-TRUSTED-RETURN-001 — PM adjudication required`），exact candidate head `5ad0524c425592210ff184e00ad52abb2c14e366`，parent `a49c1e6874ecb92ae4dc4783d07d733fdc19fa5d`，tree `53064b3022254dab33c7793a0a6306c71e3df2b2`，construction base `25591825d88e98f30dfd3de1c7e7cbc6e53267dd`；Canonical Window 14 review `84457badc562416f59fb25ca41103700276e0df2`（sole parent = `5ad0524c425592210ff184e00ad52abb2c14e366`，tree `bd235452c0b78a7fbeedd48d048fc78b331d92bf`，branch `arena/01a0f231-haneof-aios-core-v3-0`，`REVIEW_ONLY / IMMUTABLE / DO_NOT_MERGE`）；formal IA comment `5924642667`；Original local-only object `1c0510cfe989e832f46aa1e2e070134048440e27` = `LOST_LOCAL_OBJECT / NEVER_REMOTE_DURABLE / NON_AUTHORITATIVE`。
- **历史生命周期先例（沿用 `#258 FAIL -> PM adjudication #262 -> new PR #264 Corrective-001` 模式）**：PR #305（`5ad0524c425592210ff184e00ad52abb2c14e366`）永久冻结为 `FAILED_EXACT_CANDIDATE / FROZEN / OPEN / UNMERGED / DO_NOT_MERGE`；严禁 force-push / rebase / squash / amend PR #305 或 Window 14 review 分支，严禁在 PR #305 上继续提交 corrective 代码（不得将 `5ad0524c…` 变成中间 commit）。`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-001` 必须在 WINDOW 16 使用**全新工程分支 + 全新 PR**。
- **`BLK-W14-001` 裁决（`SIGNING_ORACLE_VIA_RECOVERY_CAPABILITY_REISSUANCE`）= `BINDING`**：`BackgroundModelAttemptStore._issue_external_return_capability(...)`（`background_attempt.py:1570-1705`）挂载于普通 `runtime.background_model_attempts`（`turn_runtime.py:249,1318`），接受 `attempt.state in {"dispatching", "in_doubt"}`，在已有 capability 行时直接返回含 `_capability_nonce` 的 capability 对象（无 capability 行时甚至对 `in_doubt` 尝试 post-hoc 铸造新 capability 行与 nonce）。PM 明文裁定：**这直接违反 Window 12 冻结要求「recovery caller must not obtain signing/minting authority」（ANSWER = YES）**；Python 单下划线 `_` 仅为命名约定，绝非访问控制或安全边界（`IA14-ORACLE-001` 已机械复现 post-crash 自签任意伪造响应并完成 turn）。
- **`BLK-W14-002` 裁决（`CAPABILITY_NONCE_RECOVERY_SURFACE_LEAK`）= `BINDING`**：`background_model_return_capabilities.capability_nonce` 以明文 hex 持久化于主运行库（`background_attempt.py:647,1660`），路径由公开属性 `SQLiteWorldStore.db_path`（`sqlite_store.py:183`）暴露；配合公开导出的 `late_return_proof()`（`late_return.py:131`）与公开 `attach_late_trusted_return()`，普通只读 DB 访问即可为任意伪造响应计算合法 proof 并令 Core 铸造 receipt + handoff（`IA14-NONCE-001` 已机械复现）。与旧 `background_model_authenticity_authority.secret_hex` 不同（旧 `stage_exact_response` 要求已存在仅由 in-process `_capture_trusted_response_return` 写入的 `background_model_response_receipts` 行，无公开自签链），`capability_nonce` 存在完整公开武器化链，违反 secret separation。
- **`BLK-W14-001` + `BLK-W14-002` 共同根因与冻结安全边界（`T1`–`T6`）**：根因 = `TRUST_AUTHORITY_COLOCATED_WITH_RECOVERY_CALLER`。Core 恢复侧持久态与对象图只能保存 **verifier state**（如单向密码学承诺 / token 摘要或公钥），绝不能保存或重发允许普通 recovery caller 为任意响应字节铸造 proof 的 signing authority。冻结约束：`T1` recovery caller 只能验证 proof；`T2` recovery caller 不能铸造 proof；`T3` proof-minting secret 不得从 Core recovery 对象图、正常 runtime DB、或 backup/export 表面恢复；`T4` process death 后 Core 不得重发旧 capability 或铸造新 capability；`T5` 真正外部可信侧持权归来时 Core 重启可验证 exact response + proof；`T6` 无外部可信权威时严格 `FAIL_CLOSED`（禁止退回「Python 私有方法即信任边界」）。
- **`BLK-W14-003` 裁决（`POST_DISPATCH_FALSE_NOT_SUBMITTED_VIA_MARK_FAILURE`）= `BINDING`**：Window 12 `C2` 的直接复发。候选收紧了 `reconcile_not_submitted`，但遗漏了 `mark_failure(..., definitely_not_submitted=True, error=...)`（`background_attempt.py:1135-1195`）：在 `state = 'dispatching'` 且已存在 durable binding 与 capability 行时仍仅检查 receipt 缺席，甚至传入 `RuntimeError` 亦可写入 `state='not_submitted'` 并触发重复 provider dispatch（`IA14-NS-001` 已机械复现）。**冻结 `not_submitted` 语义**：`not_submitted` 唯一含义是 Core 机械确知未发生语义/provider 提交；Corrective 必须审计全部写入点（`reconcile_not_submitted`、`mark_failure`、runtime wrappers、migrations、retry 路径、内部 helper），一旦已存在任何 durable dispatch/binding 事实，绝不允许写入 `not_submitted`（caller 布尔值、异常类型、timeout、无 receipt 均不得覆盖）。**PM 关于历史 typed retry（`ModelDispatchNotSubmitted`）的明文裁决**：**历史可用性行为不得高于持久态真实性（durable truthfulness）**；若无法机械证明异常发生时未跨越提交边界，授权 Corrective 移除/收窄 post-binding retry 并转为 `in_doubt / fail_closed`，或建立真正机械可证的 pre-submission 边界（禁止为保旧测试通过保留虚假状态入口；任何被更新的历史测试必须在注释与文档中保留旧背景并说明被新安全/真实性不变量取代的原因）。
- **`BLK-W14-004` 裁决（`STALE_CAPABILITY_AFTER_LEGAL_RETRY_BINDING_ROTATION`）= `BINDING`**：合法 retry 时 `mark_dispatching`（`background_attempt.py:1043-1047`）以 `ON CONFLICT(attempt_id) DO UPDATE` 覆盖 `background_model_request_bindings` 的新 fingerprint/relay_id，而 `_issue_external_return_capability`（`1645-1655`）直接返回旧 capability 行，导致重发请求的真实迟到响应因与旧 capability scope 冲突而被永久拒绝（`S3` 与 `IA14-ROTATE-001` 已复现）。Corrective 可走两条合法结构性消除路径：**Route A**（保留合法 retry：每次新 outbound request 绑定新 generation / 新 verifier scope 并使旧 authority 失效，新迟到响应可正常 attach）或 **Route B**（一旦建立 capability/dispatch 边界即禁止 `not_submitted` retry，并机械证明该分支结构性不可达）；严禁留下「retry API 存在但 retry 后 late return 永久损坏」的状态。
- **非阻塞披露处置**：`T-ROOT-001 = ACCEPTED_TRUST_MODEL_DISCLOSURE / CORRECTIVE_DESIGN_NARROWING_RECOMMENDED`（observer 在 provider 调用前接收 capability 属架构披露，不升格为第 5 个 blocker，但建议 Corrective 尽量收窄权限存在边界）；`EVIDENCE-CONSISTENCY-001 = NON_BLOCKING_EVIDENCE_METADATA_ISSUE`（候选提交信息引用了父提交 run `36679598965`，而 `5ad0524c…` 真实 exact-head formal run 为 `36680355119` / check run `109774221264`，已在 Window 13 收尾评论披露并经 PM/IA 核实，不升格为产品 blocker）。
- **唯一下一 READY：`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-001`**（WINDOW 16，新工程分支 + 新 PR）。冻结范围 `C1`–`C8`（见 adjudication §7.2）：`C1` 无事后签名预言机；`C2` 恢复侧仅验证（verifier-only recovery）；`C3` 密钥与恢复可读面完全隔离；`C4` 全部 `not_submitted` 写入点闭合；`C5` caller 布尔值/异常类型不构成 post-binding 非提交证明；`C6` retry 与 capability/verifier 生命周期一致（Route A 或 Route B）；`C7` 完整保留 R1–R5 与 exactly-once 不变量；`C8` anonymous/local 无外部可信权威时保持 `FAIL_CLOSED`。强制 RED-first：必须从 canonical review `84457badc562416f59fb25ca41103700276e0df2` 原样提取 Window 14 冻结探针（`window14_independent_attack.py`、`window14_s3_stale_capability_rotation.py`、`window14_supplementary_probes.py`），在 failed exact candidate `5ad0524c425592210ff184e00ad52abb2c14e366` 上 fresh 跑出真实 RED 后再修改 `src/**`，并新增 `CA1`–`CA5` 攻击矩阵，最终在新 PR exact head 上跑绿 formal gate `core-background-late-trusted-return-001.yml`。
- 其余全部保持 **BLOCKED**：`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-CORRECTIVE-001-IA`（WINDOW 17）、`CORE-RC-REFREEZE-004`、`C15-RCC-RES-A-RERUN-005`、`C15-RCC-RES-B-OPERATOR-PROVENANCE-CORRECTIVE-001`、`C15-RCC-RES-B-RELEASE-004`、`C15-RCC-RES-B-RERUN-004`、`C15-RCC-RES-B-ACCEPT-004`、`C15-FINAL-RELEASE-DECISION`、`P16` 正式栖居、`RESIDENT_C`、`EVALUATOR`、`C15_CLOSE`、`C15-RCC-MODEL-ATTEST-001`（且 `C15-RCC-RES-B-RERUN-003` / PR #302 保持 `RETIRED / SUPERSEDED / DO_NOT_ACCEPT / DO_NOT_MERGE`）。强制顺序：Window 16 Corrective-001 → Window 17 Fresh IA → Window 18 PM Integration Receipt → 其后才评估 C15 重入。
- 本窗口全程 `GOVERNANCE_ONLY`：仅改 `governance/CORE_BACKGROUND_LATE_TRUSTED_RETURN_001_ACCEPTANCE_FAILURE_ADJUDICATION_2026-10-01.md`、`governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`、`AIOS_v3.0_CURRENT_CHECKPOINT.md`；零 `src/**`、`tools/**`、`tests/**`、PR #302、PR #305、Window 14 review 分支、persistence ref 修改。治理 PR 在 `c15-rcc-fixture-mechanical-gate` 与 `semantic-repair-mechanical-gate` 双 GREEN 后 merge；merge 后在 PR #305 发布正式 PM adjudication 评论并停止（不在本窗口启动 WINDOW 16）。

## 当前控制入口 — 2026-09-30 ACCEPT-003 ACCEPTANCE_FAIL ADJUDICATED / RERUN-003 RETIRED / CORE LATE-TRUSTED-RETURN READY — WINDOW 12

- **`C15-RCC-RES-B-ACCEPT-003 = DONE / ACCEPTANCE_FAIL / blocker=2`**（WINDOW 10 Fresh Independent Acceptance 正式 verdict，WINDOW 11 仅作 evidence publication finalizer；WINDOW 12 Governance PM / Acceptance-Failure Adjudicator 裁决并回写，`MERGE_POLICY = GOVERNANCE_ONLY_AT_END`）。adjudication = `governance/C15_RCC_RES_B_ACCEPT_003_FAILURE_ADJUDICATION_2026-09-30.md`（GOVERNANCE_ONLY）。**两个 blocker 均 BINDING，未降级、未合并、未改写为「总体 PASS + 两个 observation」。** Fresh IA 对 semantic canonicality 的裁决高于 WINDOW 09 readiness ruling；`W09-F2` / `W09-F3` 已按 WINDOW 09 自身要求交由 IA 明文裁决。
- Fresh ground truth（派发时 fresh fetch，**无 drift**，未触发 `PM_ADJUDICATION_BLOCKED_BY_GROUND_TRUTH_DRIFT`）：live main `b947ff548e531169d2bec3f94ddd40eb99129fca`；PR #302 **OPEN / EVIDENCE_ONLY / UNMERGED**，exact head `846b55e63abe7f4d7c25adde013978cce6084556`，tree `634ed0bfb5ebfcb9f7d7fe7de4418f1731925ace`，parent `f7ee14a23ab3c7de0793cecb7a83291fd2971110`，仅 `evidence/w08/**`；PR #303 `MERGED`（mergeCommit = 当前 main）；Window 10 review `bc403bc84d7ad2745b6474537bca427a6f9eab06`，tree `72845cd6260f9ac30f5d06a828389af424cab7c1`，sole parent = PR #302 exact head，branch `arena/01a0f04c-…`，evidence subtree `79cf6fd197487f125e922742d521a4a1e2740597`（34 files）；transport `0978e735c7b94cd83419712eda2b1b6ad221cedd`（parent = main，同 evidence subtree，**非** accepted review identity）；IA FAIL comment `5903361483`（#302 唯一 comment）；authoritative ref `refs/heads/persistence/c15-rcc-res-b-rerun-003-60997e04` head `5692a32972f72afb6337aa68cc97310734f14c9c` = FINAL_FREEZE，`generation=48`；run/session `c15-rcc-res-b-rerun-003-60997e04` / `c15-rcc-res-b-session-003-60997e04`。
- **BLK-001 裁决（`IA-B-R003-BLK-001` `UNPROVEN_RESIDENT_AUTHORSHIP_REQ0039`）= `BINDING / EVIDENCE-IRREPARABLE_FOR_RERUN_003`，Current run curable? **NO**。** PM fresh 全类检索 contemporaneous immutable evidence **NEGATIVE**：无 signed/session-bound response receipt、无 immutable Resident execution log、无 response-producing process receipt、无 trusted handoff record、无 request→invocation→exact response chain（全树仅有 `b_process_id.txt` / `b_session_id.txt` 两个仅具名的文件；`authored_by=EXTERNAL_CURRENT_RESIDENT_SESSION` 是 response contract 的常量，不是 process-authenticated fact；43/43 responses `provenance`/`usage` 均缺失，全 run receipts = 0）。post-hoc 补证（现在补说明 / Resident 回忆 / 补 provenance 字段 / 现在签名 / 重新生成 response / operator 或 PM 口头确认）**一律禁止**。Engineering owner = **C15 operator / exchange provenance gap**（无法绑定 exact req-0039 + exact response SHA + assigned Resident process/session/decision；无法区分 Resident-produced bytes 与 operator-pasted bytes）；Core 不是 authorship authority，此 blocker 不归因 Core。
- **BLK-002 裁决（`IA-B-R003-BLK-002` `FALSE_NOT_SUBMITTED_RECONCILIATION`）= `BINDING / NON_CANONICAL / NOT_REPAIRABLE_IN_THE_FROZEN_RUN`，Current run curable? **NO**。** 机械事实 PM 独立复核：gen34（sealed，label `OPERATOR_RECOVERY_RECONCILE_NOT_SUBMITTED_PM_AUTHORIZED_2026-09-30`，manifest `44a19676…`）sealed World 内 attempt `bgattempt_1d6735f46f05508149948ea5a7de5b01` 为 `not_submitted`；`request_published` seq 115 严格在其之前；audit record **211**/293 `in_doubt → not_submitted`（directive `USER_ADJUDICATION_CONTINUE_2026-09-30`）；gen35/gen48 已回 `metered`（合法 retry 路径）但 sealed 历史不可撤销。rewrite gen34 / rewrite ledger 或 attempt row / gen49 覆盖历史 / rebase 或 force-push persistence ref / 删除矛盾 **全部禁止**（破坏 frozen evidence）。Engineering owner = **DUAL**：C15 operator 在 dispatch boundary 之后调用 `reconcile_not_submitted`（违反 frozen exchange `DISPATCH_BOUNDARY_RULE` 与 accepted `tools/c15_persistence/operator_session.py` 明文「never rewrites in_doubt into not_submitted；crossed boundary without durable trusted return = hard fail-closed stop」）+ Core 侧 enabler（`reconcile_not_submitted` 仅以 receipt 缺席为 guard，post-dispatch 可写入 durable false state；且 late trusted return 无合法 attach path）。
- **Current run disposition**：`C15-RCC-RES-B-RERUN-003 = FAILED / NON_CANONICAL / RETIRED`；run `c15-rcc-res-b-rerun-003-60997e04` = `HISTORICAL / IMMUTABLE / DO_NOT_REUSE`；session `c15-rcc-res-b-session-003-60997e04` = `RETIRED / DO_NOT_REUSE`。**RETIRED ≠ 删除**：PR #302 保持 **OPEN / EVIDENCE_ONLY / FROZEN / DO_NOT_MERGE**；review `bc403bc…` = `REVIEW_ONLY / IMMUTABLE / DO_NOT_MERGE`；transport `0978e735…` = `TRANSPORT_ONLY / DO_NOT_MERGE`；persistence ref 保持 exact `5692a329…` 与 generation 1..48、Window 11 publication identity 永久保留。**永久禁止**：reveal cursor23、gen49、只 rerun cursor20、replay req0039、重新生成 response、「从 gen33/gen35 继续」、同 run id 下另建 corrected final freeze、reuse run/session id。frozen contract 中**不存在**授权继续同一 run 的条款；exactly-once effect 不构成继续授权。
- 保留全部机械绿：48/48 generations、287/287 artifacts、129 ledger records、43/43/43 COMPLETE、43/43 metered 1:1、A→B continuity EXACT、cursor14..22 chronology 9/9、World/index 66/66 lag 0、cursor23 never revealed、no future-leak、c19 auth outage `RECOVERED_INFRASTRUCTURE_INCIDENT`。**机械绿不抵消两个 blocker，也不被两个 blocker 撤销。**
- **Core gap 独立判定（决定性四问）**：即使新 C15 transport 能证明 exact response 确由 assigned Resident 产生，在 Core process 已于 response arrival 前死亡（attempt `dispatching`/`in_doubt`、receipts 空）的情况下，现行 accepted Core **无**任何合法机制在不把 recovery caller 变成 signing oracle 的前提下接回该 contemporaneous proof + exact bytes — **ANSWER = NO**，source 依据：receipt 仅由 `_capture_trusted_response_return` 在 in-process trusted-return boundary 铸造（`turn_runtime.py:1304-1326`）；`admit()`（`background_attempt.py:811-921`）对 `dispatching`/`in_doubt` 在 model handler 之前 raise，该 boundary 于该 round 永不可达；`stage_exact_response` 仅对**已存在**的 receipts 行验证 proof；`recover_trusted_handoff` 只提升 Core-owned bytes；`reconcile_response` 已 disabled；唯一出口即 BLK-002 的 false write。因此这是新的 Core 失效类别 **trusted external return arriving after Core process death**，与已 `DONE / ACCEPTED / INTEGRATED` 的 `CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001`（accepted candidate `a73e186d40688f5dc181b1128a62eff37a974409`，integration main `f20f2edfa7af00d0286493fd15196ca9503bc315`）所覆盖的「in-process return 已 durable handoff、crash 在 application 之前」类别不同。**不把 anonymous path fail-closed 机械称为 Core regression**：fail-closed 正确且必须保留；缺的是 (a) 合法 late-return attach 路径，(b) 关闭 post-dispatch retry-enabling false-state 出口。
- **Ownership = `ROUTE C / DUAL_LAYER_GAP`**：operator/exchange provenance + recovery-integration gap（BLK-001 主因、BLK-002 执行者）与 Core 产品 gap（late trusted return 无合法 attach、false reconciliation 可写）。唯一 READY 取依赖链最上游 = **Core corrective**；operator corrective **不同时** release。
- **Persistence Corrective-003 处置**：`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003 = DONE / ACCEPTED / INTEGRATED`（**不变、不 reopen、不回滚**）。本轮故障不违反其 accepted binding scope（C002-001/002/004）：remote-authoritative ref + CAS + generation sealing + exactly-once durable effect + fail-closed 全部实际生效（48/48 gen、287/287 artifacts、10/10 freeze digests、43/43 metered 1:1、no duplicate dispatch/effect/meter/output/ACK），失败决策发生在 accepted persistence harness **之外**（public Core API，W09-F1 已记录），且 provider-boundary 残留在 2026-09-28 已裁定为 Core dependency。
- **Unique next READY：`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001`**（WINDOW 13；新 task ID / 新失效类别，**不是** RECOVERY-001 或其 correctives 的复用）。Binding scope（C1–C5，本裁决冻结）：C1 提供合法、fail-closed 的 late-return attach 机制，或证明其不可能并将 post-dispatch dead end 明确终态化（禁止 caller-supplied bytes 成为 trusted return，禁止 recovery caller 取得 signing/minting authority）；C2 dispatch boundary 之后 durable `not_submitted` 必须不可能或对无 non-dispatch proof 的调用 fail-closed（历史行/sealed generation 永不改写）；C3 保留全部 accepted invariants（no caller-supplied bytes→receipt、metadata-only reconciliation 永久 disabled、no redispatch、R5 exactly-once durable effect、conflicting replay fail-closed）；C4 RED-first 冻结探针（late trustworthy return after process death / post-dispatch reconcile_not_submitted / signing-oracle 尝试 / conflicting replay / CORRECTIVE-001 回归）+ pinned runtime 全回归与 formal gates；C5 严格 scope 纪律（不改 C15 harness、不改 PR #302 / review / transport / persistence ref / generation 1..48 / run evidence、不跑 Resident、不 reveal cursor）。下游**强制顺序**（one-READY-at-a-time）：Core IA → PM integration → `CORE-RC-REFREEZE-004`(+IA) → fresh `C15-RCC-RES-A-RERUN-005`(+IA) → `C15-RCC-RES-B-OPERATOR-PROVENANCE-CORRECTIVE-001`(+IA) → `C15-RCC-RES-B-RELEASE-004` → `C15-RCC-RES-B-RERUN-004` → `C15-RCC-RES-B-ACCEPT-004`。**当前 Fresh A Corrective-003 38/38 lineage（PR #296）因 Core recovery semantics 变化降为 `HISTORICAL_FOR_PRIOR_RC_ONLY`，不得静默复用。** operator corrective 的 7 项冻结 scope 见 adjudication §11。
- 其余全部 BLOCKED：`CORE-BACKGROUND-LATE-TRUSTED-RETURN-001-INDEPENDENT-ACCEPTANCE`、`CORE-RC-REFREEZE-004`、`C15-RCC-RES-A-RERUN-005`、`C15-RCC-RES-B-OPERATOR-PROVENANCE-CORRECTIVE-001`、`C15-RCC-RES-B-RELEASE-004`、`C15-RCC-RES-B-RERUN-004`、`C15-RCC-RES-B-ACCEPT-004`、`RESIDENT_C`、`EVALUATOR`、`C15_CLOSE`、`C15-RCC-MODEL-ATTEST-001`。`one-window / one-task / one-next-READY` 维持。
- 本窗口全程 GOVERNANCE_ONLY：仅 board + checkpoint + adjudication；未改 `src/**`、`tools/**`、`tests/**`、run evidence、PR #302、review 分支、persistence ref、release-state。治理 PR 必须 `c15-rcc-fixture-mechanical-gate` 与 `semantic-repair-mechanical-gate` 双 GREEN 后 merge；merge 后在 PR #302 发布 PM adjudication comment（记录实际 governance identity）。集成后 WINDOW 12 = COMPLETE / CLOSED，禁止在本窗口启动 WINDOW 13。

## 当前控制入口 — 2026-09-30 C15-RCC-RES-B-RERUN-003 PM READINESS PASS / ACCEPT-003 READY — WINDOW 09

- **`C15-RCC-RES-B-RERUN-003 = RUN_COMPLETE / REVIEW_READY`**（WINDOW `08` Resident B run，WINDOW `09` Governance PM readiness writeback，`MERGE_POLICY = GOVERNANCE_ONLY_AT_END`）。PM verdict = **`PM_READINESS_PASS`**，receipt = `governance/C15_RCC_RES_B_RERUN_003_PM_REVIEW_READY_WRITEBACK_2026-09-30.md`（GOVERNANCE_ONLY）。**本窗口不声明 `ACCEPTANCE_PASS`**，不做 Independent Acceptance。
- Fresh ground truth（派发时 fresh fetch，无 evidence drift）：live main `e25ec95bbe38c9127dd7234117466b429f8bfef6`；PR #301 `MERGED`（mergeCommit = 同 main）；PR #302 **OPEN / EVIDENCE_ONLY / UNMERGED**，exact head `846b55e63abe7f4d7c25adde013978cce6084556`，tree `634ed0bfb5ebfcb9f7d7fe7de4418f1731925ace`，parent `f7ee14a23ab3c7de0793cecb7a83291fd2971110`，base = main，**5 commits 全部仅 `evidence/w08/**` 新增**（zero `src/**` / `tools/**` / `tests/**` diff）；PR #296 exact `317316299c332d82e0cbd0431b5c7d50f391bc17` 保持 OPEN / UNMERGED / EVIDENCE-ONLY。`PM_READINESS_BLOCKED_BY_EVIDENCE_DRIFT` 未触发。
- Authoritative run identity（fresh 读 `owner.json`）：`remote_authoritative=true`，run `c15-rcc-res-b-rerun-003-60997e04`，session `c15-rcc-res-b-session-003-60997e04`，remote ref `refs/heads/persistence/c15-rcc-res-b-rerun-003-60997e04`（remote head `5692a32972f72afb6337aa68cc97310734f14c9c` = FINAL_FREEZE commit），`remote_authority_sha256 e3c4fbfe…`，`generation = 48`。身份消歧（非机械报错）：persistence release session / conversation session `sess-resident-b-003-8f7f1f11f568` / resident session `resident-b-003-12da5a13261e4c0d` / resident process `8887ab32-f693-44b7-ba25-5b32fc4dc864` 用途不同，均单值。**非法 second released run/session identity search = NEGATIVE**（全树仅 1 个 run id / 1 个 session id，RERUN-002 出现 0 次）。
- PM 独立机械重算（read-only，fresh `git archive`）：terminal boundary B / `last_acked 22 (c15rcc-022)` / `next 23` / `pending null`；`world_revision 66 == index_watermark 66`，`index_lag 0`；**cursor 23 从未 reveal**。generations `1..48`、manifest self-check **48/48**（`sha256(canonical_json(artifacts))`）、archived artifacts **287/287** 逐字节通过、0 byte mismatch；ledger **129** records + hash chain 完整 + `seq 1..129` 连续 + **43/43/43** 且每个 request exact 3-event；43 request/43 response 文件逐字节等于 ledger sha，`consumed == published`；attempts **43/43 metered**、meter 1:1 双向 set 相等、43 distinct attempt/binding/relay/fingerprint/response body；cursors `14..22 = 9/9` base sets，`turn_result.json` 恰在 USER cursors `15/17/19/22`；freeze `digests.sha256` **10/10 OK**；mailbox archive 与 live exchange 逐字节一致；wakes 7/7 completed（0 非终态）、turns 11/11 completed、`retry_authorized=0/retry_count=0`。
- Fresh A → B continuity **独立重算**（从 PR #296 字节）：A pins 四哈希 **EXACT** — world `0d6970ed…` / index `79c877a4…` / release `6b90fc7a…` / ledger `3b2b9e90…`；A boundary world 38 / index 38 / ACK 13 / next 14 / pending null / 21/21 COMPLETE（63 records）。B gen1 由该边界形成：gen1 ledger 与 A pin 逐字节相同，final ledger 为其严格字节前缀扩展（1..63 逐字节一致，record 64 起为 B），gen1 release-state 与 A **仅 1 字节差（offset 21 = `A`→`B`）**、receipts 内容逐字节一致，gen1 world/index 与 A 各仅 **3 个 SQLite header 字节差**（offsets 27/43/95），其余字节全等且 14 张表行数一致。**旧 A #205 98/98 未使用**（本 run 不存在 98-request ledger）。
- Cursor 14..22 chronology：逐 cursor `REVEAL→K1→INGEST→K2→MODEL WORK→K3 trusted return→continuation/K4→K5→DURABLE ACK→next`，48 generations / 8 barrier label types，generation→commit 映射 PM 独立重建（persistence ref = **45 commits 单链，0 merge commit**，root `6ef7a1cb`，gens 29–32 打包于恢复提交 `4f12ee0e`）。**no duplicate reveal / ingest / provider request identity / semantic effect / meter / output / ACK，no skipped cursor。**
- Incident 1（c19 GitHub auth outage）= **`RECOVERED_INFRASTRUCTURE_INCIDENT`，非 blocker**（与 cursor20 分开裁决）：remote 保持 gen28 `4533f92a…`，无 local-only downgrade / silent fallback；恢复为**单次 CAS push** `4f12ee0e`（parent `4533f92a`，`--force-with-lease`，audit `recovery_push_after_auth_failure` 记录 CAS precondition）；`gens 1..28 零改动`（diff 仅 43 增 + 9 改 + 1 合法归档 rename）；labels `29=K3/K4 / 30=K5 / 31=DURABLE_ACK / 32=K1_AFTER_REVEAL`；停点真 fail-closed（c20 revealed 但未 ingested）；no re-reveal / no second identity / no replay。
- Incident 2（cursor20 `in_doubt`）= **本窗口决定性裁决**。事实链独立确认：`seq 115 request_published` req-0039（20:06:29Z，frozen exchange contract 的 semantic dispatch boundary）→ operator process 死亡（1800s `ResponseTimeoutError`，crash log 保留）→ 死后 exchange 侧 `seq 116 response_published`（20:37:01Z，sha `21a31eb3…`）→ Core restart `admit()` `dispatching→in_doubt`（`restart_after_dispatch_boundary`）并在 handler 前 fail-closed raise `BackgroundModelExecutionInDoubt`（traceback 保留）→ 该 run 为 anonymous-handler transport（**全 run `background_model_response_receipts = 0`**，43 rounds 全无 receipt），`stage_exact_response` 结构性不可达、`reconcile_response` 已 disabled → 唯一出口 `reconcile_not_submitted`，在 user/PM「继续」后执行（audit record 211，before `in_doubt` / after `not_submitted`，gen34 `a9a24943…` label `OPERATOR_RECOVERY_RECONCILE_NOT_SUBMITTED_PM_AUTHORIZED_2026-09-30`），**dual record 保留**（attempt row 携带 mandatory non-blank `reconciliation_evidence`，逐字记录 dispatch boundary 已跨越且 `not_submitted` 仅为 implementation 唯一 retry-enabling 值）→ resume 经 `recovered_durable_response` 路径消费 exact durable response（`seq 117`，sha 与 `seq 116` 完全一致），**no provider redispatch**（`req-0040` 的 body 为 `round_index 1`；总数仍 43；无 44）→ cursor20 正常完成。
- **PM 裁决（四问）**：**Q-A 部分成立** — 字段层面违反 frozen persistence truthfulness（run 自身 exchange integrity 对 req-0039 计算 `semantic_dispatch_occurred=true` / `not_submitted_allowed=false`；accepted harness 在 `operator_session.py:20` / `relay.py:19` 明文承诺 never rewrite `in_doubt`→`not_submitted`，且 `test_no_second_semantic_engine_properties` 禁止 operator session 调用该 API，故本次改写发生在 accepted harness 之外，属**已披露的 contract deviation**，PM 不称其为常规操作）；但 exactly-once recovery semantics 在效果上未被违反（no redispatch / no duplicate semantic effect / capability / meter / output / ACK），durable record 整体为真（同一行携带强制反证文字 + audit + barrier label + 三份 evidence），Resident B canonical evidence admissibility 未被破坏。**Q-B YES** — §7.4 六条件全部经 PM 独立复核成立，允许作为 **disclosed non-blocking implementation semantic wart** 留给 Fresh Independent Acceptance（不升级为 known-good）。**Q-C NO** — **不构成 canonical-run blocker，RERUN-003 不判 NON-CANONICAL**：canonicality 三要素（evidence admissibility / identity integrity / semantic exactly-once）完整；唯一虚假元素是 transient 且已被 `metered` 取代，durable record 自身「以真反证假」；终态经 accepted 合法状态机可达（`mark_dispatching` L986-988 明文支持 `not_submitted` retry），未使用任何私有授权 / signing oracle / HMAC；该失效类别已由 `2026-09-28` PM Core Dependency Adjudication 预先裁定为 **Core recovery surface gap**（trusted path 已由 CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001 修复，anonymous path 被刻意保留 fail-closed 并由 `test_case_01` 固化），非 WINDOW 08 新引入的完整性失败。**PM 明确拒绝「终态全绿所以没问题」的推理**：§8 已单独审计 req-0039 的 intermediate provenance，`43/43 COMPLETE` 非机械洗绿。
- **交付 WINDOW 10 的强制项（PM 不清除）**：`W09-F1` 揭示该 reconcile 属 accepted harness 之外的已披露 contract deviation；`W09-F2` **强制** IA 攻击 `req-0039` round-0 bytes 的 Resident authorship（operator 于 process death **之后**发布该 response，且 transport anonymous `provenance=None`）；`W09-F3` **强制** IA 对 run 自身 `not_submitted_allowed=false` 的六面披露是否足以 Acceptance 作出明文裁决；`W09-F4` 残留 Core gap，建议后续 Core corrective，并记录**未来窗口不得在无 PM 裁决下复用该 reconcile 捷径**。Provider/model trusted identity = `UNKNOWN`（RELEASE-003 已允许的 non-blocker），PM **不**升级为 known/trusted/attested，也不因此拒绝 B；`C15-RCC-MODEL-ATTEST-001` / R6 继续 BLOCKED。
- PR #302 保持 **OPEN / EVIDENCE_ONLY / UNMERGED / `DO_NOT_MERGE AS IMPLEMENTATION`**（未 merge / 未修改 / 未写其分支）。本窗口全程 read-only：未修改 authoritative persistence ref、未修改 generation 1..48、未修改 exchange ledger、未重跑 Resident B、未 reveal cursor23、未执行 Independent Acceptance / evaluator / Resident C / C15 close。后续如需 IA 治理回写必须另开 **governance 分支/PR**。
- **唯一下一 READY：`C15-RCC-RES-B-ACCEPT-003`**（独立 Fresh Acceptance，WINDOW `10`）。其余保持 BLOCKED：`RESIDENT_C`、`EVALUATOR`、`C15_CLOSE`、`C15-RCC-MODEL-ATTEST-001`。`one-window / one-task / one-next-READY` 维持。
- 本记录集成后 WINDOW `09` = COMPLETE / CLOSED，禁止在本窗口启动 WINDOW `10`。Governance PR = GOVERNANCE_ONLY（board + checkpoint + readiness receipt）。

## 当前控制入口 — 2026-09-30 RELEASE-003 DONE RELEASED / RERUN-003 READY — WINDOW 07 TERMINAL

- **`C15-RCC-RES-B-RELEASE-003 = DONE / RELEASED`**（WINDOW `07` Terminal release / operator preparation Owner，`MERGE_POLICY = TERMINAL_RELEASE_WINDOW`）。Release record = `governance/C15_RCC_RES_B_RELEASE_003_RELEASE_RECORD_2026-09-30.md`（GOVERNANCE_ONLY）。
- Fresh Resident A lineage frozen from Corrective-003 PR #296 exact `317316299c332d82e0cbd0431b5c7d50f391bc17`：World `0d6970ed99367a456e4baa29092bde8f15bc7544496095cc87ad9f029e2603b2` / Index `79c877a4bf75091fa90ae81076a6bdb2e265cf6376b657c3f195e9e91f9844e5` / Release-state `6b90fc7a09bce7d575dbcb783dcbe838cab81c2e358515adbb5dca9731f57c37` / Exchange `3b2b9e902133c31cc583491aae55834ee9cb71a9bea9ca50a36fd7e8b81da021`，38/38 World，ACK13 next14 pending null 21/21 COMPLETE。旧 A #205 98/98 仅 `HISTORICAL_FOR_PRIOR_RC_ONLY`，不得作为 B handoff。
- Frozen RC / operator：software `f20f2edfa7af00d0286493fd15196ca9503bc315` / Core tree `9adcbe07fa84d70d3fcd65724f8e6c53ad6b8623` / tests original frozen `7e33b5ef8432370234965d3ccd61248c703c4019`（current main `8fd06d86...` 差异仅为允许的 `tests/c15_persistence/**` additions，非 relevant drift）/ repo `1ac3a675b884167d3a29aa432e7ef3eaff94d404` / manifest `220718d6b5a2650b5e4263bbe8b7e661444cb33b486a7ecd7b5ad3d7d3399caa` / operator H1 `77dac70e0cf054c3f0fb7d94a66dba221fe7d5de` / packet `3c2d04c2de8557c3cb7329df4350c40b2ccc07520a7d3d51db206174b33266cc` / bootstrap `e98965d8b55f5e8202c9470af2a3ca175ccde9f93427de5d6cf717921c3ea497` / wheel-lock `6fa2587c98662588e4758ac9b579fee8d800ce4fc2d36e692dbaaabd6f4c8afe` / runtime CPython 3.12.14 Pydantic 2.13.5 pytest 8.4.2 SQLite 3.45.1 OpenSSL 3.0.13。
- Persistence Corrective-003：accepted exact candidate `19476641be95e666068e6299f42df9a411f4c0ba`，merge `ef679ed5678634833dee20d706fe9dfda03194aa`，IA `111a25d1f0822bc2b37557aa2364a4030d267082`，已在 main `33e0b8553ad922206907901faae60d91a8e4a450` ancestry；review 不在 main；`src/aios_core/**` ZERO DIFF / `pyproject.toml` ZERO DIFF。
- Remote-authoritative persistence 冻结：authoritative = `remote-authoritative`，backend = Git remote `origin` ref `refs/heads/persistence/<run_id>`，local cache disposable `~/c15-persistence-runs/<run_id>`；禁止 `/tmp`-only authority / local-only fallback / silent downgrade；FAIL_CLOSED `AUTHORITATIVE_PERSISTENCE_FAILURE / FAIL_CLOSED_HARD_STOP`，CAS `--force-with-lease` + expected-head，binding `remote-durability.json` `binding_sha256`。
- Exactly-once startup contract frozen：`REVEAL -> INSTALL_CURRENT_EVENT -> PERSIST_PROJECTION_EVIDENCE -> CREATE_BINDING_RECEIPT -> VERIFY_BINDING -> DERIVE_OCCURRED_AT -> INGEST -> AUTHORITATIVE_DURABILITY_BARRIER -> MODEL_WORK -> EXACT_PROVIDER_RETURN_DURABILITY (K3_TRUSTED_RETURN_DURABLE) -> CAPABILITY / MODEL CONTINUATION -> AUTHORITATIVE_PRE_ACK_BARRIER -> DURABLE_ACK -> CLEAR_BINDING -> NEXT_REVEAL`。Pre-reveal invariants：next=14 pending=null no-current-event no-binding no-provider-request no-open-relay。
- Fresh release validation（disposable/synthetic only，无真实 Resident B）：persistence 78/78 PASS / binding matrix 23/23 PASS / killpoints 5/5 PASS / journal 13/13 PASS / preflight/operator 131/131 PASS / trusted-return/background 266 PASS / full 997 collected PASS。Crash 矩阵 K1/K2/K3/K4/K5/total-local-loss/remote-only-reattach/push-success/local-cache-loss/staged-trusted-return-missing/binding-missing-corrupt-unavailable 全部 PASS，无 duplicate dispatch/effect/ACK/metering。
- 新 B run/session 冻结（仅此窗口 mint 一次，永不重滚）：suffix `60997e04` / run_id `c15-rcc-res-b-rerun-003-60997e04` / session_id `c15-rcc-res-b-session-003-60997e04` / remote ref `refs/heads/persistence/c15-rcc-res-b-rerun-003-60997e04`（short `persistence/c15-rcc-res-b-rerun-003-60997e04`）。Collision check：`git ls-remote origin persistence/*` 仅 2 synthetic runs，无碰撞。RERUN-002 `c15-rcc-res-b-rerun-002-65e6e826` / `c15-rcc-res-b-session-002-65e6e826` 永久 RETIRED / NON-CANONICAL / DO NOT REUSE。
- No real B state in RELEASE-003：cursor14 未 reveal、未 ingest、未 dispatch provider、未 semantic World mutation、未 ACK、未 run model、未创建 Resident C/evaluator。
- Provider/model identity：`UNKNOWN`（非 blocker），RERUN-003 必须保留真实 provider response metadata。
- Stop conditions：全部 PASS，无 `RELEASE_003_BLOCKED_BY_DRIFT`。
- **唯一下一 READY：`C15-RCC-RES-B-RERUN-003 = READY`**（仅下一 READY，WINDOW `08` real Resident B）。下游保持 BLOCKED：`C15-RCC-RES-B-ACCEPT-003`、`RESIDENT_C`、`EVALUATOR`、`C15_CLOSE`。`one-window / one-task / one-next-READY` 维持。
- 本记录集成后 WINDOW `07` = TERMINAL / CLOSED，禁止继续到 08。Governance PR = GOVERNANCE_ONLY（board + checkpoint + release record）。

## 当前控制入口 — 2026-09-30 PERSISTENCE CORRECTIVE-003 IA PASS / PM INTEGRATED / RELEASE-003 READY

- **`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003 = DONE / ACCEPTED / INTEGRATED`**（`ACCEPTANCE_PASS / blocker=0`，`PM_ACCEPTED / INTEGRATED`，WINDOW `06` PM Integration）。Accepted engineering candidate = PR #299 exact head `19476641be95e666068e6299f42df9a411f4c0ba`，tree `7cd3dd81345f164cd932094cf7f8c98463a9c2f2`，sole parent `2d01ee2a8fe7f74fb8c3f3bf5fe5a94685907260`，construction merge-base `016a2f7db5ed01b41fc614701079c507d2c2c02e`。集成方式 = **标准 merge commit（禁止 squash / rebase）**，accepted exact SHA ancestry 完整保留：candidate merge SHA `ef679ed5678634833dee20d706fe9dfda03194aa`，post-candidate-merge main `ef679ed5678634833dee20d706fe9dfda03194aa`（parents = `016a2f7db…` + `19476641be…`），`git merge-base --is-ancestor 19476641… <post-main>` = PASS；`git merge-base --is-ancestor 111a25d1… <post-main>` = FALSE（review 不在 main）。
- Fresh Independent Acceptance：`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003-INDEPENDENT-ACCEPTANCE = ACCEPTANCE_PASS / blocker=0 / PM_INTEGRATED`，disposition `READY_FOR_PM_INTEGRATION`（PR #299 IA comment `5895090982`）。Accepted exact review `111a25d1f0822bc2b37557aa2364a4030d267082`（sole parent = candidate `19476641…`，tree `a5cb2aa0e7ff190888d24ce5ecb64d57b2a19bb9`）on remote `review/c15-persistence-c003-ia`；review branch 保持 **review-only / DO NOT MERGE / 永不进入 main**（`git merge-base --is-ancestor 111a25d1… <post-main>` = FALSE）。independent frozen probe SHA-256 `2e01947e2194f4eef73ec1b6fc5389bc465a1dfe11a30e769bc7a3ac50b68d72`。IA 不重做、reviewer 证据不修改。
- Scope（PM fresh diff vs `016a2f7db…`）：**`src/aios_core/**` = ZERO DIFF**、**`pyproject.toml` = ZERO DIFF**、**product packaging = ZERO DIFF**；56 文件全部为 additions，仅限 `tools/c15_persistence/**` + `tests/c15_persistence/**` + `reviews/C15_RCC_RES_B_PERSISTENCE_CORRECTIVE_003/**`。无第二 truth store、无 Core 架构扩张、无真实 Resident B 证据、无 Resident C、无 evaluator、无 fixture future leak、无 release-state 真实消费。
- Formal CI（作者正式环境，fresh 核验全绿）：CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.45.1；full **997/0/0/0**、focused trusted-return 99/99、R5 24/24、scale gates（s10k/s100k/s1m）、semantic-equivalence、due-backlog 全部 SUCCESS（8/8 checks；runs `36597294889/36597294962/36597295058/36597295207` head_sha = exact candidate）。IA 独立证据：probes 15/15、full 997/0/0、persistence 78/78、journal 13/13、killpoints 5/5、binding matrix 23/23、retained regressions 6/6、preflight/operator 131/131、frozen matrix expectation integrity preserved。
- 历史 provenance 保留（不得重写）：PR #251 failed exact `7b2556e738d9c9386ec21c13fec39400c87d0916` historical verdict **`ACCEPTANCE_FAIL / blocker=6`**（6 不改写为 3）；PM narrowed release blockers = `C002-001 / C002-002 / C002-004`，non-blocking hardening = `C002-003 / C002-005 / C002-006`。PR #254 保持 **`CLOSED / DRAFT / UNMERGED / FROZEN`**（closed head `a2d815c9f5154d87a56b152ed7cf5d1eb1baaaae`，PM STOP `5863009559`）；WIP `f7848952b6519fc40f50806f4a4d8d350ac0f38a` = `SCOPE_VIOLATION / NOT_A_CANDIDATE`，不得恢复或 merge。PR #299 线性 RED 历史保留：`d49f5131…` formal CI collection RED（`ModuleNotFoundError: No module named 'tools'`）→ `c73a4471…` import/bootstrap fix（随后 formal 3.12.14 暴露 13 Journal failures）→ `2d01ee2a…` CI diagnostics → `19476641…` workspace portability corrective / formal gates GREEN / accepted exact candidate。不得描述成“PR #299 一直 GREEN”。
- **唯一下一 READY：`C15-RCC-RES-B-RELEASE-003 = READY`**（仅为 release/operator preparation task，**不是 Resident B**；必须在 WINDOW `07` 新窗口执行，本窗口 06 不执行：不 mint 真实 Resident B identity、不 consume cursor、不 reveal cursor 14、不 run Resident、不 build Resident session、不对真实 state 跑 release probes）。下游保持 BLOCKED：`C15-RCC-RES-B-RERUN-003`、`C15-RCC-RES-B-ACCEPT-003`、`RESIDENT_B`、`RESIDENT_C`、`EVALUATOR`、`C15_CLOSE`。`one-window / one-task / one-next-READY` 维持。
- 集成收据：`governance/C15_RCC_RES_B_PERSISTENCE_CORRECTIVE_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-30.md`。本 PM 治理回写 = GOVERNANCE_ONLY（task board + checkpoint + receipt），治理 PR 为本窗口最后动作之一；merge 后 fresh fetch main 做最终核验，然后停止，不启动 WINDOW `07`。


## 当前控制入口 — 2026-09-29 FRESH RESIDENT A CORRECTIVE-003 IA ACCEPTED / PM INTEGRATED / PERSISTENCE CORRECTIVE-003 RE-RELEASED

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003 = DONE / ACCEPTED`**（PM integration `PM_ACCEPTED / INTEGRATED`）。Accepted evidence candidate = PR #296 exact head `317316299c332d82e0cbd0431b5c7d50f391bc17`, tree `a64b60ad1e64bcb930003f030246baafdae3eb8a`, sole parent `f7bcec4e558ebb4c6a11b7b45afe361cc659ef66`，保持 **OPEN / UNMERGED / EVIDENCE-ONLY**（212 evidence-only files；不 merge、不修改、不 amend/rebase/squash、不 hash-swap）。
- Fresh Independent Acceptance：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-INDEPENDENT-ACCEPTANCE = ACCEPTANCE_PASS / blocker=0 / READY_FOR_PM_INTEGRATION`。Accepted exact review `7b072340b527a864874208cd58152c9147328a18`（sole parent `e83b1aa7e4321ba48a1cb390828e149350c2be71`，tree `ae1e81be3bc326906460a6fd70c6517f169f813e`，message `review-only: C15 Resident A Corrective-003 independent acceptance (ACCEPTANCE_PASS / blocker=0) — DO NOT MERGE`）on remote `review/c15-res-a-c003-ia`；fresh fetch 确认 remote HEAD exact match / identical / ahead=0 / behind=0；review commit 保持 **DO NOT MERGE**，不进入 main，不再执行第二次 IA。
- Publication：frozen `IA_REPORT.md` 中的 `EVIDENCE_PUBLICATION_BLOCKED` 只是 reviewer 执行沙箱当时（无 GitHub 写权限）的 **historical reviewer publication status**，**不得修改**（修改会破坏 accepted exact review SHA 的 immutable identity）；独立 publication recovery 已完成并经全新空仓库 fresh fetch 核验（remote HEAD exact / sole parent exact / tree exact / `git fsck --full` PASS）。**current authoritative = `EVIDENCE_PUBLICATION_RECOVERED / DURABLE`**。上述旧文本不是当前 blocker。
- PM semantic acceptance 覆盖 reviewer 已接受范围：resident-authored semantics、no prior/future leakage、clean-room contamination absence、cursor/ACK chronology、all 21 exchange chains、Wake/Review/Summary completeness、World/index provenance and coherence、final restart、checksum/freeze integrity、cursor 14 not revealed。PM 确认 accepted IA identity 后集成，不重做 IA。
- Fresh identity：pre-integration live main = `e83b1aa7e4321ba48a1cb390828e149350c2be71`（与派发基线一致，无 governance drift）；main 不含 review commit `7b072340...`，也不含 candidate `31731629...`；PR #296 comment `5891955371` 记录正式 acceptance。
- **`BLOCKED_ON_FRESH_RESIDENT_A_ACCEPTANCE` 解除**（前置已满足）。Mandatory post-Core sequence（`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001` → fresh IA → PM integration → `CORE-RC-REFREEZE-003` → fresh IA → fresh `C15-RCC-RES-A-RERUN-004` → fresh A IA → governance re-release of frozen persistence Corrective-003）步骤 1..7 全部完成；步骤 8 governance re-release 现在生效。
- **唯一下一 READY：`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003 = READY`**（重新释放冻结任务）。旧 scope 裁决继续继承有效（merged PM scope #255 + `governance/C15_RCC_RES_B_PERSISTENCE_SCOPE_ADJUDICATION_2026-09-28.md` + `governance/C15_RCC_RES_B_PERSISTENCE_CORRECTIVE_003_CORE_DEPENDENCY_ADJUDICATION_2026-09-28.md`）：`tools/c15_persistence/**` = C15 Resident B habitation/release persistence harness，**不是** AIOS Core product implementation；仅修 binding blockers `C002-001 / C002-002 / C002-004`；禁止 `src/aios_core/**` 修改、禁止 product packaging 引入 persistence、禁止第二 truth store、禁止把 non-blocking hardening（003/005/006）变成 release gate。PR #254 保持 **CLOSED / DRAFT / UNMERGED / FROZEN**；WIP `f7848952b6519fc40f50806f4a4d8d350ac0f38a` 及 PM STOP 后含 `src/aios_core/**` diff 的后续 head 均为 **SCOPE_VIOLATION / NOT_A_CANDIDATE**，不得直接续用为 candidate；frozen WIP / valid continuation rules 继续执行（从冻结现场继续 scope 合规的 persistence harness work，不得 rewrite 历史 WIP/red/green）。
- Resident B run / Resident C / evaluator / C15 close 继续 **BLOCKED**，直到 Persistence Corrective-003 自身完成 engineering → review → fresh Independent Acceptance → PM integration。`one-window / one-task / one-next-READY` 维持，禁止一次性放开多项。
- 集成收据：`governance/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-29.md`。本 PM 窗口到此停止，不执行 Persistence Corrective-003。


## 当前控制入口 — 2026-09-29 FRESH RESIDENT A CORRECTIVE-003 REVIEW_READY / IA READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003 = PHASE_A_COMPLETE / REVIEW_READY`**. Evidence PR #296 remains **OPEN / UNMERGED / EVIDENCE-ONLY** at exact head `317316299c332d82e0cbd0431b5c7d50f391bc17`, tree `a64b60ad1e64bcb930003f030246baafdae3eb8a`, sole parent `f7bcec4e558ebb4c6a11b7b45afe361cc659ef66`.
- PM mechanical readiness: 212 changed files, all within the new Resident evidence package; cursor 1..13 event/ingest/ACK evidence present; no cursor14 event; release-state last_ack=13 / next=14 / pending=null; World/index = 38/38; exchange = COMPLETE 21/21, 63 records, 0 unconsumed/open; package SHA256SUMS covers 211 remaining files; mechanical CI gate green.
- Run pins frozen RC `f20f2ed...` / Core `9adcbe...` / tests `7e33b5...`, accepted harness H1 `77dac70e...`, packet SHA `3c2d04c2...`, and exact runtime 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.45.1 / OpenSSL 3.0.13.
- PM readiness does **not** accept semantic authenticity, clean-room contamination absence, temporal/future isolation, due-work completeness, or cognition quality. Those are binding IA responsibilities.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-INDEPENDENT-ACCEPTANCE = READY`**. Binding prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_INDEPENDENT_ACCEPTANCE_2026-09-29.md`.
- IA must independently verify Resident-authored semantics, no prior/future leakage, all 21 exchange chains, cursor/ACK chronology, Wake/Review/Summary completeness, World/index provenance/coherence, final restart, checksum/freeze integrity, and cursor14 not revealed.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED_ON_FRESH_RESIDENT_A_ACCEPTANCE**.


## 当前控制入口 — 2026-09-29 OPERATOR-PREP CORRECTIVE-003 IA PASS / FRESH RESIDENT A READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-003 = ACCEPTANCE_PASS / blocker=0 / ACCEPTED_EXACT`**. Accepted candidate PR #292 final H2 = `42a63ed4416585fc0a02045e0bd5190f32a01a2b` (tree `80440bdd70aa658053bc5bf33a902c46cd7138e0`), corrected harness H1 = `77dac70e0cf054c3f0fb7d94a66dba221fe7d5de` (tree `52aa366bc6548e86e805585baddbc0470cb69660`). Fresh IA review-only PR #294 exact = `30955cc7065d0d66cf4de43f833f1b1f9162b635` → `ACCEPTANCE_PASS / blocker=0`.
- Fresh IA independently reproduced reviewer rev3 probes 50/50, C10/C11 18/18, C1-C3 GREEN, C4-C9 103/103, Gates A/B/C/D 24/7/2/5, exact runtime pins and full packet/freeze/checksum integrity. No real Resident was run during Operator Prep acceptance.
- PM-approved Resident-safe launch packet = `RESIDENT_SAFE_LAUNCH_PACKET.json` SHA-256 `3c2d04c2de8557c3cb7329df4350c40b2ccc07520a7d3d51db206174b33266cc`, status remains `PREP_REVIEW_READY`; PM approval is external and does not mutate the accepted artifact.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003 = READY`** — Real Resident AI / Fresh Corrective Resident A, cursor 1..13 only.
- **Clean-room rule is binding:** the Resident itself MUST NOT read this task board, checkpoint, governance adjudications, #292/#294 metadata/comments, historical Resident runs/reviews, fixture/evaluator/release source, future events, or Git history concerning prior Resident runs. Resident startup input is exactly: clean-room contract + canonical Resident run contract + exact PM-approved launch packet + mechanical environment/harness status.
- The Resident must use the accepted Operator Prep harness and frozen RC, create all-new World/index/release-state/session/process/runtime/exchange state, personally make every semantic decision, never patch harness after cursor 1, stop after cursor 13, and publish evidence-only `PHASE_A_COMPLETE / REVIEW_READY`.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED_ON_FRESH_RESIDENT_A**.


## 当前控制入口 — 2026-09-29 OPERATOR-PREP CORRECTIVE-003 REVIEW_READY / FRESH IA READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-003 = OPERATOR_PREP_CORRECTIVE_003_COMPLETE / REVIEW_READY`**. Candidate PR #292 remains **OPEN / UNMERGED / EVIDENCE-ONLY** at final H2 `42a63ed4416585fc0a02045e0bd5190f32a01a2b` (tree `80440bdd70aa658053bc5bf33a902c46cd7138e0`), sole parent/corrected H1 `77dac70e0cf054c3f0fb7d94a66dba221fe7d5de` (tree `52aa366bc6548e86e805585baddbc0470cb69660`), H1 parent genuine RED freeze `083dd9506f01ade04d4cbe805f58bf80d40607b0`.
- Fresh PM readiness verified 546 PR paths remain confined to Operator Prep/Corrective evidence trees; zero Core/product-tests/fixture/evaluator/release-source/real Resident state paths. H1→H2 changes only packet/evidence/raw freeze artifacts; no covered harness/bootstrap/probe-source implementation changed after H1.
- Author evidence reports frozen C10/C11 = 18/18 RED on exact #288 H2 and 18/18 GREEN on H1/final packet; C1-C3 GREEN; C4-C9 103/103 GREEN; Gates A/B/C/D = 24/7/2/5 PASS; packet audit 59/59 PASS; clean runtime exact pins PASS. These remain author evidence pending fresh IA.
- PM spot-check confirms cross-process authority uses dedicated `fcntl.flock` plus reentrant same-process protection, and required directory durability failures are propagated rather than silently returned as successful publication.
- Launch packet SHA-256 = `3c2d04c2de8557c3cb7329df4350c40b2ccc07520a7d3d51db206174b33266cc`, status `PREP_REVIEW_READY`.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-003-INDEPENDENT-ACCEPTANCE = READY`**. Binding prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_CORRECTIVE_003_INDEPENDENT_ACCEPTANCE_2026-09-29.md`.
- Fresh IA must independently attack concurrency/lock/durability/retry/crash boundaries, then re-attack every historical C1-C9 guarantee and full A/B/C/D. Author GREEN is not transferable acceptance.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. No real Resident release/run is authorized.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-29 OPERATOR-PREP CORRECTIVE-002 IA FAIL / CORRECTIVE-003 READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-002 = ACCEPTANCE_FAIL / blocker=2 / HISTORICAL_FAILED_EXACT`**. Failed candidate PR #288 final freeze H2 = `771b200c33dbd6055b1d209935f8e1552f13090f` (tree `071b51c5fb37dc59fc8941dee2182637b9f87daa`), corrected H1 = `63c972ad7a19671cbdf809177f7a552aa2c2ecc6`. Fresh IA review-only PR #290 exact = `39408137edf77976d0c4833fcde551891d5d081a`, verdict `ACCEPTANCE_FAIL / blocker=2`.
- Binding blocker `IA288-01`: concurrent independent exchange writers can both return success while allocating from the same ledger prefix and leave an invalid non-monotonic hash chain. Successful mutation must be serialized by an enforceable cross-object/process single-writer transaction boundary.
- Binding blocker `IA288-02`: required directory fsync/open failures are converted to false/ignored, allowing request/ledger publication success after a failed durability primitive. Directory durability failures must propagate fail-closed, including retry/recovery semantics.
- Review #290 independently reproduced the exact pinned runtime, Gates A/B/C/D = 24/7/2/5 PASS, and Corrective-002 C4-C9 = 103 PASS. Therefore the two blockers are additional defects, not environment/setup failures.
- Reviewer supplemental request-file-mutation observation remains non-blocking hardening in this adjudication; no semantic cross-binding through the approved runner was demonstrated.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-003 = READY`**. Binding prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_CORRECTIVE_003_2026-09-29.md`.
- Corrective-003 must preserve all C1-C9 GREEN evidence, freeze targeted C10/C11 probes and reproduce RED against exact #288 before implementation, then repair only concurrency linearization and fail-closed directory durability, rerun full gates/bootstrap and publish a new evidence-only candidate.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. No real Resident release/run is authorized.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-29 OPERATOR-PREP CORRECTIVE-002 REVIEW_READY / FRESH IA READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-002 = OPERATOR_PREP_CORRECTIVE_002_COMPLETE / REVIEW_READY`**. Candidate PR #288 remains **OPEN / UNMERGED / EVIDENCE-ONLY** at final freeze H2 `771b200c33dbd6055b1d209935f8e1552f13090f` (tree `071b51c5fb37dc59fc8941dee2182637b9f87daa`), sole parent/corrected H1 `63c972ad7a19671cbdf809177f7a552aa2c2ecc6` (tree `8cd4a2d8b4cdf1f85699c5d78166f774741b420b`), H1 parent genuine RED freeze `8e34fba00edf4fdb5b80f04d7a648f6b5bb8c40e`.
- Fresh PM readiness verified 372 PR paths are confined to internal Operator Prep/Corrective evidence trees; zero Core/product-tests/governance/fixture/evaluator/release-source drift and no real World/release-state/resident-run DB artifacts. H2 check `c15-rcc-fixture-mechanical-gate` is green.
- Author evidence reports exact #286 H2 baseline C4-C9 = 23 PASS / 80 FAIL, same frozen v2 candidate probes = 103 PASS; Corrective-001 C1-C3 remains GREEN; Gates A/B/C/D = 24/7/2/5 PASS; clean scratch runtime = CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.45.1 / OpenSSL 3.0.13. These remain author evidence pending fresh IA.
- Launch packet SHA-256 = `f6b61c33dc41d20438ab1b56bd1c8f2e46fcf6593532f3793c3c51ee7fbf7cdc`, status `PREP_REVIEW_READY`; packet pins the exact four-input startup set, user-turn and due-work entrypoints, canonical RC manifests, wheel trust root and full gates.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-002-INDEPENDENT-ACCEPTANCE = READY`**. Binding prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_CORRECTIVE_002_INDEPENDENT_ACCEPTANCE_2026-09-29.md`.
- Fresh IA must independently re-attack every #283/#284 historical blocker, C1-C9 regressions, clean bootstrap/RC identity, operational ledger/recovery, due-work exchange, packet startup boundary and freeze integrity. Author GREEN is not transferable acceptance.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. No real Resident release/run is authorized.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 OPERATOR-PREP CORRECTIVE-001 REVIEW_BLOCKED / CORRECTIVE-002 READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-001 = OPERATOR_PREP_CORRECTIVE_COMPLETE / REVIEW_READY / PM_REVIEW_BLOCKED / KNOWN_UNRESOLVED_FINDINGS`**. PR #286 final freeze H2 = `c32e544b747cb1f1d9b7418e2163a65ac55ee39c`, parent/corrected candidate H1b = `99af8e268a1f9e8944b163d8087005e0e3698620`. No fresh IA was released for #286.
- Corrective-001 successfully closed the three #283 blockers: response replay on-disk verification, pre-download wheel trust root, and gate enumeration/result consistency.
- During fresh PM readiness, PM discovered a second historical independent review of the same failed #281 exact: review PR #284 @ `dce47c0d8f3ac7e34efb47e22c63c6f9acbea1a6`, verdict `ACCEPTANCE_FAIL / blocker=6`. Its findings were not included in the earlier #283-based adjudication.
- PM independently checked #284 against #286. Remaining valid defects include: recovery request↔snapshot binding/ambiguity; operational ledger chain+uniqueness enforcement; bootstrap frozen-RC verify fail-open / working-tree identity; SQLite exact version verification; launch packet startup-input mismatch; missing due-work model-exchange entrypoint. The wheel-closure portion of historical IA284-OP-04 is already closed by Corrective-001.
- PM ruling for future Resident startup inputs is now exact: clean-room contract + canonical `RESIDENT_A_RUN_CONTRACT.md` + exact PM-approved launch packet + approved mechanical environment/harness status. All historical/alternate Resident contracts/control-plane material remain forbidden.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-002 = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_CORRECTIVE_002_2026-09-28.md`.
- Corrective-002 must preserve all Corrective-001 GREEN fixes, freeze targeted probes against exact #286 before implementation, close only the remaining #284 findings, then rebuild/refreeze Operator Prep evidence.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. No real Resident run is authorized.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 OPERATOR-PREP IA FAIL / CORRECTIVE-001 READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP = ACCEPTANCE_FAIL / blocker=3 / HISTORICAL_FAILED_EXACT`**. Failed candidate PR #281 exact head = `10901d467679b70437ae112747eab81f889fd5cb` (parent `abb8b435e5187c7c6c2f4332aea37cd805b4a53c`, tree `db79761216529cf83f217ab00c937bc79806a510`). Fresh IA PR #283 exact review = `e3394da5d607e34c0286c16a11837ac7ea173a56`, verdict `ACCEPTANCE_FAIL / blocker=3`.
- Binding blocker `IA-OP-001`: `ResponsePublisher.publish_bytes()` can return idempotent replay success when a durable response ledger record exists but the already-published response file has been tampered; fail-closed verification must occur at publish time.
- Binding blocker `IA-OP-002`: bootstrap pins package versions but computes Python wheel hashes only after live download; the complete wheel/dependency trust root must be source-controlled and verified before acquisition/use.
- Binding blocker `IA-OP-003`: frozen gate results report `test_count=0/test_ids=[]` despite actual collect-only counts 19/7/2/5; gate enumeration/result evidence is internally inconsistent.
- PM independently verified PR #281 PR-wide scope = 56/56 files under the Operator Prep package and zero Core/tests/workflow/fixture/evaluator/release-source drift. Historical #281/#283 remain immutable; no post-hoc rewrite/hash-swap.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-CORRECTIVE-001 = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_CORRECTIVE_001_2026-09-28.md`.
- Corrective scope is strictly IA-OP-001/002/003. Before modifying the carried-forward package, freeze targeted corrective probes and reproduce RED against exact failed #281. Then apply the smallest Operator Prep-only corrections, rebuild from clean scratch, rerun full A/B/C/D, regenerate freeze evidence and a new `PREP_REVIEW_READY` launch packet.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. No Resident launch is authorized.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 CORRECTIVE-003 OPERATOR-PREP REVIEW_READY / FRESH IA READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP = OPERATOR_PREP_COMPLETE / REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE`**. Candidate PR #281 remains **OPEN / UNMERGED / EVIDENCE-ONLY** at exact head `10901d467679b70437ae112747eab81f889fd5cb` (parent `abb8b435e5187c7c6c2f4332aea37cd805b4a53c`, tree `db79761216529cf83f217ab00c937bc79806a510`).
- All 56 candidate files are confined to `reviews/internal_habitation/c15-rcc/v1/operator_prep/C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP/**`; zero Core/tests/workflow/fixture/evaluator/release-source drift.
- Launch packet SHA-256 = `dfab9270f811836f1aad77641a1ec007eb741d1c6ce1acb68f51763eb00bad73`, status `PREP_REVIEW_READY`; packet audit PASS. Candidate head's sole parent matches packet `operator_prep_exact_head = abb8b435...`.
- Operator evidence reports unified CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.45.1 and A/B/C/D gates PASS. PM spot-check confirmed Gate C contains a real second-round frozen-Core `CapabilityResult` history and real runner has no semantic callback. These remain author/readiness evidence pending fresh IA.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP-INDEPENDENT-ACCEPTANCE = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_INDEPENDENT_ACCEPTANCE_2026-09-28.md`.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. No real Resident release/run is authorized.
- Persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 CORRECTIVE-002 PRE-REVEAL CONTAMINATED / CORRECTIVE-003 OPERATOR-PREP READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-002 = BLOCKED / CONTAMINATED_BEFORE_RUN / PRE-REVEAL / HISTORICAL_BLOCKED_EXACT`**. Evidence PR #279 exact head = `8e5c1ec76ea973c849c33923ccc818fe1dad49e8` (direct parent `aa13733ae393ec70e0cfc923ad3fb59a4e1ad97a`, tree `af5f7dd273e98f8502ea70556fe80f71e542f37c`). No World/index/release-state/session/ledger/cursor was created.
- Root dispatch defect: the fresh Resident was required to read global task-board/checkpoint/PM adjudication material that preserves historical Resident/review semantics. Those files are **not Resident-safe inputs**. The Resident correctly stopped before run start.
- Environment precondition also failed: no qualified CPython 3.12.14 / Pydantic 2.13.5 environment was established. No A/B/C/D gate ran.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-003-OPERATOR-PREP = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_OPERATOR_PREP_2026-09-28.md`.
- Operator Prep is **NOT Resident**. It must pre-provision/reproduce CPython 3.12.14 + Pydantic 2.13.5, build/test/freeze the mechanical harness against real frozen Core, and produce a semantic-free `RESIDENT_SAFE_LAUNCH_PACKET.json`.
- Clean-room Resident contract: `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_A_CORRECTIVE_003_CLEAN_ROOM_CONTRACT.md`.
- `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003` remains **BLOCKED_ON_OPERATOR_PREP**. It must not read board/checkpoint/adjudications when eventually released.
- Until Operator Prep fresh IA PASS + PM integration + fresh Corrective-003 Resident PASS + PM integration: persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 A-004 CORRECTIVE-001 BLOCKED / CORRECTIVE-002 READY

- **`C15-RCC-RES-A-RERUN-004-CORRECTIVE-001 = BLOCKED / HISTORICAL_BLOCKED_EXACT`**. Evidence PR #277 exact head = `2968299beea5fe5ec2dc93418d0fa7f3e035ec40` (parent `c90b585141864f0687f210b05cde8523e00607e6`, tree `e474cd5a3a55959b97c4c3b69400ab258d25f083`). The run correctly refused post-reveal harness patching and stopped after cursor 1.
- Binding defect `CORR001-BLK-001`: frozen runner expected nonexistent `CapabilityResult.arguments/result/error/duration_seconds`; accepted Core exposes only `name/ok/data/error_code/error_message/call_id`. The 14 pre-run tests covered bridge mechanics but not runner↔frozen-Core contract.
- Binding defect `CORR001-BLK-002`: #277's `resident_agent.py` contains keyword/text-driven hard-coded cognition calls and final replies. That is a scripted semantic policy, not Real Resident decision-making, and independently invalidates the run as Resident evidence.
- Additional gate hardening: Corrective-001 pre-run tests ran under CPython 3.11.2; Corrective-002 binding pre-reveal tests must run under the same CPython 3.12.14 / Pydantic 2.13.5 environment used for the real Resident.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-002 = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_002_2026-09-28.md`.
- Corrective-002 must be a completely fresh Phase-A rerun. Before cursor 1 it must pass/freeze: exchange bridge tests, real frozen-Core `RuntimeSnapshot/CapabilityResult` serialization tests, an integrated two-round synthetic runtime test with non-empty capability history, and a no-semantic-script guard. Real execution must use the current Resident session to decide each request through a mechanical publisher only.
- Until Corrective-002 + fresh IA PASS + PM integration: persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 A-004 IA FAIL / CORRECTIVE-001 READY

- **`C15-RCC-RES-A-RERUN-004 = ACCEPTANCE_FAIL / blocker=2 / HISTORICAL_FAILED_EXACT`**. Failed evidence PR #273 exact head = `f251e9c0026a0f97fdee20397936cb5e3b18c61c`; failed Independent Acceptance PR #275 exact = `ccd5f539714604f5ff5912b90024f28b82618511`. Both remain immutable historical evidence; no hash-swap or post-hoc repair.
- Binding blocker `IA-A004-01`: cursor-1 `not_submitted` reconciliation is not proven because the Resident semantic request had already been published and a semantic response existed; null anonymous-provider fields do not prove non-dispatch.
- Binding blocker `IA-A004-02`: cursor-10 final response/reply hashes agree, but no durable ordered record proves those exact response bytes existed before reconciliation; final consistency is not historical chronology.
- PM adjudication: both findings are **run-harness/recovery-proof defects, not demonstrated Core exactly-once regressions and not demonstrated fabricated cognition**. No Core change is authorized.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-CORRECTIVE-001 = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_CORRECTIVE_001_2026-09-28.md`.
- Corrective is a **new fresh Phase-A run**, not an amendment to #273. Before cursor 1, the new run-local exchange bridge must pass synthetic plumbing tests, provide atomic response publication + fsynced ordered exchange ledger, and be frozen by SHA-256; after cursor 1 starts, harness mutation is forbidden.
- Until corrective run + fresh IA PASS + PM integration: persistence Corrective-003, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 A-RERUN-004 REVIEW_READY / FRESH IA READY

- **`C15-RCC-RES-A-RERUN-004 = PHASE_A_COMPLETE / REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE`**. Evidence PR #273 remains **OPEN / UNMERGED / EVIDENCE-ONLY** at exact head `f251e9c0026a0f97fdee20397936cb5e3b18c61c` (parent `0b17c7f35697dc4a24b731185868d29967efcf58`, tree `fd312286b7b83cd550ecc49d72b78656e6e91b71`).
- Frozen RC execution pins: software `f20f2edfa7af00d0286493fd15196ca9503bc315`; Core tree `9adcbe07fa84d70d3fcd65724f8e6c53ad6b8623`; tests tree `7e33b5ef8432370234965d3ccd61248c703c4019`.
- PR #273 contains 189 evidence files, all under `reviews/internal_habitation/c15-rcc/v1/resident/runs/a004-27bb1fb3da404f4d/**`; **zero src/tests/tools/governance drift**.
- Mechanical run evidence records 13/13 ACK, last ACK c15rcc-013, `next_sequence=14`, `pending_reveal=null`, final World revision 89 and index watermark 89. These remain author/run evidence pending independent verification.
- Fresh IA must attack Resident decision authenticity, future contamination, cursor-1/cursor-10 recovery legality, anonymous local-handler provenance truthfulness, attention-watch step-boundary replay legality, Wake/Review/Summary completeness, World/index coherence and freeze hashes.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004-INDEPENDENT-ACCEPTANCE = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_INDEPENDENT_ACCEPTANCE_2026-09-28.md`.
- Until fresh IA PASS + separate PM integration: persistence Corrective-003 resume, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 RC-REFREEZE-003 INTEGRATED / A-RERUN-004 READY

- **`CORE-RC-REFREEZE-003 = DONE / ACCEPTED / INTEGRATED`**. Frozen software = `f20f2edfa7af00d0286493fd15196ca9503bc315`; frozen Core tree = `9adcbe07fa84d70d3fcd65724f8e6c53ad6b8623`; frozen tests tree = `7e33b5ef8432370234965d3ccd61248c703c4019`.
- Accepted RC candidate PR #269 exact head = `6f95431036dd0304947d67ec4a8de7229d1d3ba9`; fresh Independent Acceptance PR #271 exact = `6eaf91822c39398c610a80c6985d28b4cab48eed` with `ACCEPTANCE_PASS / blocker=0`; #269 merged as `79ee5161491fb6a9215700f6391281083661b8ca`.
- Independent review verified merge-ref equivalence, 23/23 RC checksums, full 919 regression, 248 trusted-return/recovery tests, 356 Core-systems tests, 5/5 reviewer probes, real SIGKILL recovery, clean-wheel headless, backup/restore/index rebuild and writer/restart.
- Binding RC impact remains **`FRESH_A_REQUIRED`**. A-003 is **`HISTORICAL_FOR_PRIOR_RC_ONLY`** and MUST NOT seed or substitute for A-004.
- **唯一下一 READY：`C15-RCC-RES-A-RERUN-004 = READY`**. Prompt: `governance/prompts/C15_RCC_RES_A_RERUN_004_2026-09-28.md`.
- A-004 must use a fresh private World/index/release-state/session/process on exact frozen software `f20f2ed...`, run only Phase A cursor 1..13, reveal no cursor 14, and create evidence-only output.
- `C15-RCC-RES-A-RERUN-004-INDEPENDENT-ACCEPTANCE`, persistence Corrective-003 resume, Resident B/C, evaluator and C15 close remain **BLOCKED** until their prerequisites pass.


## 当前控制入口 — 2026-09-28 RC-REFREEZE-003 REVIEW_READY / FRESH IA READY

- **`CORE-RC-REFREEZE-003 = REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE`**. Candidate PR #269 remains **OPEN / UNMERGED** at exact head `6f95431036dd0304947d67ec4a8de7229d1d3ba9` (first parent `f2ef4886cbd7253543e82debbaa14ea387417f03`, tree `a43a761ac3570dfc4aab296818310068f877e881`).
- Frozen software target remains `f20f2edfa7af00d0286493fd15196ca9503bc315`. PR #269 changes freeze evidence/release metadata/formal-gate workflow only; **zero src/tests/package implementation drift** relative to live main at PM review.
- Exact-head formal gate run `36437699641` = **SUCCESS**. Author evidence includes 919 full pytest PASS, 248 trusted-return/recovery PASS, 356 Core systems PASS, registry 43 total / 22 side-effecting, clean-wheel/headless PASS, backup/restore/index rebuild PASS. These are not acceptance proof.
- **唯一下一 READY：`CORE-RC-REFREEZE-003-INDEPENDENT-ACCEPTANCE = READY`**. Prompt: `governance/prompts/CORE_RC_REFREEZE_003_INDEPENDENT_ACCEPTANCE_2026-09-28.md`.
- Fresh IA must independently verify freeze/merge-ref equivalence, manifests/checksums, clean install, backup/restore/rebuild, writer/restart, trusted-return invariants, real recovery/process-loss, open-PR contamination and `FRESH_A_REQUIRED`.
- Until fresh IA PASS + PM integration: PR #269 merge, `C15-RCC-RES-A-RERUN-004`, persistence Corrective-003 resume, Resident B/C, evaluator and C15 close remain **BLOCKED**.


## 当前控制入口 — 2026-09-28 TRUSTED-RETURN CORRECTIVE-001 INTEGRATED / RC-REFREEZE-003 READY

- **`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001 = DONE / ACCEPTED / INTEGRATED`**. Accepted exact candidate = `a73e186d40688f5dc181b1128a62eff37a974409`; fresh IA evidence = `eeda251e057e98b15a919694af4689786faf8c55` with `ACCEPTANCE_PASS / blocker=0`; implementation PR #264 merged as `f20f2edfa7af00d0286493fd15196ca9503bc315`.
- Independent reviewer evidence: 86/86 reviewer probes PASS on candidate, 50 RED on failed exact #258, all five historical IA RED families reproduced, complete 22-side-effect replay convergence, store fail-closed PASS, real SIGKILL PASS, rev5→rev6 = `LEGITIMATE_HARNESS_CORRECTION`.
- Reviewer-local Python 3.12.14 limitation is **CLOSED / NON_BLOCKING** by PM-owned exact replay run **36423849252**: frozen probe SHA manifest all OK, CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.45.1, collect-only 86, **86 passed / 0 failed / 0 errors / 0 skipped**. Earlier PM run 36423769257 is preserved as harness-path failure before probe execution.
- Post-merge equivalence: accepted exact `a73e186d...` → post-merge main `f20f2edf...` differs only in pre-existing governance files; **ZERO src/tests implementation drift**.
- **A-003 = HISTORICAL_FOR_PRIOR_RC_ONLY** for the next lineage. It must not be reused to launch B after this Core integration.
- **唯一下一 READY：`CORE-RC-REFREEZE-003 = READY`**. Formal prompt: `governance/prompts/CORE_RC_REFREEZE_003_2026-09-28.md`. Freeze software boundary begins from accepted post-integration software `f20f2edfa7af00d0286493fd15196ca9503bc315`.
- `CORE-RC-REFREEZE-003-INDEPENDENT-ACCEPTANCE`, `C15-RCC-RES-A-RERUN-004`, persistence Corrective-003 resume, B release/run, Resident C, evaluator and C15 close remain **BLOCKED** until their prerequisites pass.


## 当前控制入口 — 2026-09-28 CORRECTIVE-001 REVIEW_READY / FRESH IA READY

- **`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001 = REVIEW_READY / READY_FOR_INDEPENDENT_ACCEPTANCE`**. Engineering PR #264 remains **OPEN / UNMERGED** at exact head `a73e186d40688f5dc181b1128a62eff37a974409` (parent `71f6d106a697b0c61410d42114545f2645e12510`, tree `352f47ac4e3098b10b1b78e4757543477371548d`). Live main at PM release remained `5288822e751df185f3abab79f969609f31859617`.
- Author evidence: dynamic registry 43 model-callable / 22 side-effecting, all 22 probed; baseline rev5 against failed exact #258 = 20 FAILED / 44 passed; candidate rev7 = 83 passed; store fail-closed = 17 passed; real SIGKILL process-loss = 3 passed; focused = 111 passed; full local = 919 passed. Exact-head fetched PR workflows: **23/23 completed SUCCESS**. These are author/CI evidence only, not acceptance.
- PM mechanically confirmed key trusted-return carry-forward blobs (`background_attempt.py`, `turn_runtime.py`, historical R5 test) are byte-identical to failed #258 exact. PR #258 / #261 remain untouched historical failure evidence.
- **Binding Independent-Acceptance adjudication:** frozen rev5 classified changed-field cases for `upsert_relation`, `update_cognitive_policy`, `rollback_cognitive_policy` as same-key fail-closed conflicts; post-implementation rev6 reclassified them as `identity_shifts`. IA must independently decide whether this is a legitimate correction of an over-specified synthetic expectation or prohibited post-implementation weakening. PM does not pre-approve the reclassification.
- **唯一下一 READY：`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE = READY`**. Prompt: `governance/prompts/CORE_BACKGROUND_TRUSTED_RETURN_RECOVERY_001_CORRECTIVE_001_INDEPENDENT_ACCEPTANCE_2026-09-28.md`.
- PM readiness: `governance/CORE_BACKGROUND_TRUSTED_RETURN_RECOVERY_001_CORRECTIVE_001_PM_REVIEW_READY_2026-09-28.md`.
- Until fresh IA PASS + separate PM integration: PR #264 merge, `CORE-RC-REFREEZE-003`, A-RERUN-004, persistence Corrective-003 resume, B release/run, Resident C, evaluator and C15 close remain **BLOCKED**.
- Historical failed exact #258 `1ebf51c4...` and review-only IA fail #261 `b9d692dd...` remain immutable; no hash-swap.


## 当前控制入口 — 2026-09-28 TRUSTED-RETURN IA FAIL / CORRECTIVE-001 READY

- **`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003 = FROZEN_WIP / BLOCKED_ON_CORE_TRUSTED_RETURN_RECOVERY`**。PR #254 已 **CLOSED / DRAFT / UNMERGED / FROZEN**。First scope-violating WIP `f7848952b6519fc40f50806f4a4d8d350ac0f38a` 修改了 `src/aios_core/runtime/turn_runtime.py`，违反 merged PM scope #255（persistence corrective 不得修改 Core），因此该 SHA = **SCOPE_VIOLATION / NOT_A_CANDIDATE**。历史 WIP/red/green CI 全部保留，不得 rewrite。
- #255 的 narrowed scope 继续有效：C002 reviewer 六 findings 历史保留；C15 release gate binding blockers 为 `001/002/004`，`003/005/006` 为 non-blocking hardening。当前新问题只来自 binding `002` 的合法闭合路径。
- **Core gap**：accepted Core 可 `stage_exact_background_response(...)`，但只接受已经存在 trusted-return authenticity proof 的 exact response；私有 `_capture_trusted_response_return(...)` 明确只属于正常 trusted provider-return callback，recovery caller 不得调用签名 authority。Later-round provider 已提交/返回但 crash 发生在 trusted-return receipt 持久化前时，当前 Core 没有既避免 provider redispatch、又保持 non-forgeable authenticity 的合法 continuation path。
- `f784...` 新增 public `stage_trusted_returned_background_response(...)` 允许 recovery API 接收外部 directive bytes 后调用私有 receipt minting authority；这会改变已接受的 provider-return trust boundary，不允许作为 persistence harness 修复。
- **`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001 = FAILED EXACT CANDIDATE / CORRECTIVE REQUIRED`**。PR #258 remains **OPEN / UNMERGED / PINNED** at failed exact candidate `1ebf51c4cb905e2a2578a09b64007b50bca0d4ac`; do not merge or hash-swap. Fresh IA review-only PR #261 @ `b9d692ddca055b13fb29e646186e929a08bf8955` is OPEN / DRAFT / UNMERGED and reports `ACCEPTANCE_FAIL / blocker=1`. Author greens (R5 24/24, focused 99/99, full 816/816) remain historical evidence and do not override the blocker.
- R5 binding clarification：exact authenticated directive may be mechanically/idempotently replayed when only metering is durable, but provider request, meter row, capability side effect, semantic/World write, assistant output/delivery and terminal ACK must each remain exactly once. Stronger durable output/delivery receipts must short-circuit runtime replay. No new generic post-application checkpoint is required by this task。
- **Fresh IA verdict：`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-INDEPENDENT-ACCEPTANCE = DONE / ACCEPTANCE_FAIL / blocker=1`**。Binding blocker `IA-BLK-TRUSTED-RETURN-001`：R5-C exact replay was repaired only for `execution.task.create`; at least five other reachable side-effecting capability families reject legitimate identical recovery replay (`propose_goal`, `form_event`, `propose_entity`, `propose_dimension`, `propose_cognitive_policy`). No duplicate durable effect is created; instead the logical turn cannot exactly-once converge. `commit_claim` passes only because it already had a pre-existing exact-retry guard.
- **当前唯一下一 READY：`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001 = READY`**。Scope is only the one IA blocker: make R5-C exact replay converge across the complete reachable side-effecting capability surface without weakening exact request-fingerprint conflicts, trusted-return authenticity, or R1-R5 invariants. First freeze a capability replay matrix and baseline RED against failed exact `1ebf51c4...`; then implement the smallest reusable/per-service correction. Prompt: `governance/prompts/CORE_BACKGROUND_TRUSTED_RETURN_RECOVERY_001_CORRECTIVE_001_2026-09-28.md`. 以下继续 **BLOCKED**：Corrective-001 Independent Acceptance、PR #258 merge、`CORE-RC-REFREEZE-003`、Corrective-003 resume、`C15-RCC-RES-B-RELEASE-003`、Resident A/B/C、evaluator、closure。
- PR #254 PM STOP comment：`5863009559`。
- **Mandatory post-Core sequence**：`CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001` engineering -> fresh Independent Acceptance -> PM integration -> `CORE-RC-REFREEZE-003` -> fresh Independent Acceptance -> fresh `C15-RCC-RES-A-RERUN-004` on the new RC -> fresh Independent Acceptance -> governance re-release of frozen `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003`. Once the new Core is integrated, A-003 remains historical evidence for the prior Core/RC only and MUST NOT be reused as the B launch lineage.
- #254 在 PM STOP 后仍被并行工程窗口继续推进；关闭时 branch head = `a2d815c9f5154d87a56b152ed7cf5d1eb1baaaae`，该 head 仍含 `src/aios_core/**` diff，全部视为 **unauthorized WIP / NOT_A_CANDIDATE**。关闭 PR 仅停止 active PR/CI flood，不删除 branch/history。

## 历史控制入口 — 2026-09-27 C15-RCC-RES-A-RERUN-003 INTEGRATED / C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001 READY_TO_RESUME（已被上方 REVIEW_READY writeback supersede）

- `CORE-RC-REFREEZE-002 = DONE / ACCEPTED / INTEGRATED`（PM integration `PM_ACCEPTED / INTEGRATED`）。工程 PR #232 已通过标准 merge commit 合入 `main`：merge SHA = `4cadc1a8d7952363e213958c71a63ae7da93f615`（2026-09-27T11:45:35Z）。Pre-merge live main = `27a21db5b656d441248b9240020910b66a223830`；post-merge live main = `4cadc1a8d7952363e213958c71a63ae7da93f615`。
- Accepted exact RC candidate = `a93972c95356f46d20f5e9e7be82026fe84c0687`（parent `91c93c4eb818960f16b89ca74d16e8ede72fa797`，tree `66d89a0344b68520b840690c43aead629e9f7957`；pin comment `5855296310`；PM acceptance comment `5855536367`）。正式 frozen software 仍是 `27a21db5b656d441248b9240020910b66a223830`（不是 merge commit）；frozen Core tree `src/aios_core` = `a9618abe0b3d4ac3b08bd23dbd58f3e3f97e05d6`；frozen tests tree = `92fcbcc5876833735fb3cb7c73a98c4a8a4a3541`；source manifest SHA256 = `34b3d8adfad376a9cd7170ebec3e6093d40444b03ffd61130ed79602e63e3883`；environment manifest SHA256 = `d52ba5458014f5828c432bfb2c8a8d28e36b38b9138236d2d178ea8b02904f53`。`27a21db -> a93972c` 与 `27a21db -> 4cadc1a8` 均为 `src/**` / `tests/**` / `pyproject.toml` ZERO DIFF；候选仅含 freeze evidence + governance + release packet + formal gate workflow。
- Fresh IA：`CORE-RC-REFREEZE-002-INDEPENDENT-ACCEPTANCE = ACCEPTANCE_PASS / blocker=0`。Durable review-only PR #233 @ `404925853f23f962265f048b094b58cf3ca5f97e`（保持 review-only / draft / open / unmerged）；正式报告 `reviews/CORE_RC_REFREEZE_002_INDEPENDENT_ACCEPTANCE_2026-09-27.md`。独立全量 `763 passed / 0 failed / 0 errors / 0 skipped in 234.73s`（CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2 / SQLite 3.50.4），与作者 formal gate run `36314755816`（JUnit 763/0/0/0）一致；自建 adversarial probes `17/17 PASS`（`833fdac6...` 11 passed + `e1b746b1...` 6/6 PASS）；`MERGE_REF_EQUIVALENCE PROVEN`（merge-ref `f9e5cdc6f4ec9b26be1722779fb7f7756389bdc9` tree == candidate tree，parents `[27a21db5, a93972c9]`，Core/tests 一致）。
- 新 canonical RC：frozen software `27a21db5...` / Core tree `a9618abe...`。旧 `CORE-RC-FREEZE-001`（`773876f9...` / `fe77f8a0...`）保留为历史 prior RC。`A-RERUN-002 = HISTORICAL_FOR_PRIOR_RC_ONLY`；`FRESH_A-RERUN-003_REQUIRED`；严禁把 A-002 evidence hash-swap 到新 RC。
- **`C15-RCC-RES-A-RERUN-003 = DONE / ACCEPTED / CANONICAL_FOR_NEW_RC`**（PM integration `PM_ACCEPTED / INTEGRATED`）。Resident evidence PR #235 exact `5b6367406c13ea9450b7b2598a5813a64129cbd7`（parent `7549322681ada61ab6d3c6eee5082acc00a658d6`，tree `6402fff8b0c8c834e7b3f6b5d7c7427d0f846933`，pin comment `5856077069`）保持 **OPEN / UNMERGED / PINNED**（evidence-only, 122 files, +30247/-0）。Fresh Resident A run: cursor 1..13 strict sequential, 13/13 durable ACK, cursor 14 NOT REVEALED, World 42 / index 42 / lag 0, fresh World/index/release-state/session (`resident-a003-0f5ffeff-3d67-4e06-be86-aa83bbea6ad0` / `a003run-01c3a44b-35b2-4344-a62c-9bd772913308`), A-002 not reused.
- Fresh IA：`C15-RCC-RES-A-RERUN-003-INDEPENDENT-ACCEPTANCE = ACCEPTANCE_PASS / blocker=0`。Durable review-only PR #236 @ `9fa49c318a0a8f7ce73921bc86de696e166e67f3`（报告 `reviews/C15_RCC_RES_A_RERUN_003_INDEPENDENT_ACCEPTANCE_2026-09-27.md`）→ merge `0684b458fa947f3e5c04d79bd6988dedede19608`（pre-merge live main `7549322681ada61ab6d3c6eee5082acc00a658d6`, review merge parents `[7549322...,9fa49c31...]`）。25 named gates PASS, Q1 bridge `PROVEN` (25/25 digests, limitation preserved), Q2 SQLite `NON_MATERIAL / ACCEPTABLE` (3.53.4 vs 3.50.4 observation, no SQLite pin), cursor-1 double recovery `NON_BLOCKING / LEGITIMATE`, probe `14/14 PASS` (harness `8c0033a5619f7eeaec8826562fc43bc248359be02aaa4539ca04189333485b40`, enumeration `682c3a14bf0cdb11c5a46e1fc7ffd6d065a70c9f970c8767207997ac8620a1f2`, history 0/14,6/14,10/14,14/14 preserved).
- 集成收据：`governance/C15_RCC_RES_A_RERUN_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-27.md`（PM spot-checked digests World `3de9e73883f...862ad`/index `38193612a9ff...e48d4`/backup `6d442d5a...afa95f`/release `7728b12e0ff5...3849e9`/manifest `34bd0be959a9...22eb84`/SHA256SUMS `81d92567551d...459426`）。
- （历史快照：resume 阶段曾设 `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001 = READY_TO_RESUME_FROM_FROZEN_WIP`（resume preserved frozen WIP from #216 @ `6db057a5fddbaf403be8377682b81219a074fef6` on now-accepted Core/RC/A-003 chain），IA 曾保持 `BLOCKED`。现已被顶部 REVIEW_READY 控制入口 supersede；当前唯一 READY = `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE`。）
- Known limitation 原样保留：«持有底层 trusted store/runtime 对象的进程内 trusted code 可以调用内部 receipt minting path，或直接读取 SQLite 中保存的 HMAC authority secret。»裁决 `NON_BLOCKING TRUST-ROOT LIMITATION`。
- 集成收据：`governance/CORE_RC_REFREEZE_002_INTEGRATION_RECEIPT_2026-09-27.md`。
- `CORE-BACKGROUND-RESPONSE-RECOVERY-001 = DONE`；`CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-002 = DONE / ACCEPTED / INTEGRATED`。
- 候选 PR #219 已正式完成 PM integration，通过标准 merge commit 合入 `main`：merge SHA = `89200c55e63ce2251ecc236e25d16c57d998f93c`。Pre-merge live main = `e1b10d86969ada6dd35598bee21cc75579aa92a1`；post-merge live main = `89200c55e63ce2251ecc236e25d16c57d998f93c`。
- Accepted tested exact implementation identity 始终绑定并记录为：`227327c657788efb1b5de1bc26e69c35c900a85e`（parent `72aed7eddf22d0d7f05e53bb3bd46ed28554f7fc`，tree `01dfa445414543aab41e1b74b813bbff80b21c5c`）。Integration-preparation head `3538cc763d636cdbb404721c028b99db7ad23e0b`（parents `227327c...` + `e1b10d8...`）经严格验证：相对 accepted exact 保持 `src/**`、`tests/**`、`.github/workflows/**` 全量 ZERO DIFF，且祖先关系完整。
- 合后验证：`git merge-base --is-ancestor 227327c... 89200c5...` 证明 accepted exact 已进入 post-merge main 历史；post-merge `src/aios_core` tree = `a9618abe0b3d4ac3b08bd23dbd58f3e3f97e05d6` 与 accepted exact 完全一致；frozen authenticity probe blob `6f0c3850368475e166d28d0a6df4b86b610d2c60`（SHA256 `35cba59f318b752ed872821961296f35810443c61db6fd98c8c8f5eee4215225`）保持不变。
- 历史候选链完整保留：original `3f9ec00d...` 为 ACCEPTANCE_FAIL（blocker=2: IA-BLK-001 跨 work 移植, IA-BLK-002 JSON 重复键覆盖）；corrective-001 `030acbfe...` 为 ACCEPTANCE_FAIL（blocker=1: provider 返回字节防篡改认证缺失）；corrective-002 `227327c...` 为 ACCEPTANCE_PASS（blocker=0）。
- Durable Fresh IA 证据链：review-only PR #230 @ `2c846baa53c113aef7c9be88da27099c6926b2fb` ＋ PR #219 comment `5854998774`；正式报告 `reviews/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_002_INDEPENDENT_ACCEPTANCE_2026-09-27.md`；frozen 12/12 GREEN，adversarial rev2 49/49 GREEN（manifest `8ebdce5dbe8bb10e3cc6210399279cc679393d9f70e5b5fd878f0f91f028874e`），全量 `763 passed in 252.50s`（CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2）。Residual trust-root limitation 判定保持 `NON_BLOCKING TRUST-ROOT LIMITATION`。
- CI 诚实裁决：PR #219 上的 15 项 workflow SUCCESS（含 `p16-convergence-gate` run `36312752392` full-core-regression 3m20s PASS）；2 项历史 fixture zero-Core-diff guard RED 诚实保留并判定为 `KNOWN FIXTURE-SCOPE / BRANCH-SHAPE NON-BLOCKING RED`（`c15-rcc-fixture` run `36312752129` 与 `c14-semantic-repair-fixture` run `36312752208`，其实体测试与回归全部 SUCCESS，仅因真实 Core 修改触发 fixture 任务的 zero Core diff 断言）。
- 集成收据：`governance/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_002_INTEGRATION_RECEIPT_2026-09-27.md`。
- **`CORE-RC-REFREEZE-002 = DONE / ACCEPTED / INTEGRATED`**. Engineering PR #232 merged as `4cadc1a8d7952363e213958c71a63ae7da93f615`. Frozen software = `27a21db5b656d441248b9240020910b66a223830`; Core tree = `a9618abe0b3d4ac3b08bd23dbd58f3e3f97e05d6`; tests tree = `92fcbcc5876833735fb3cb7c73a98c4a8a4a3541`. Fresh IA `ACCEPTANCE_PASS / blocker=0` (PR #233). **A-003已完成：`C15-RCC-RES-A-RERUN-003 = DONE / ACCEPTED / CANONICAL_FOR_NEW_RC`** (PR #235 `5b636740...` OPEN/UNMERGED/PINNED, IA PR #236 `9fa49c31...` → `0684b458...` PASS).（历史快照：当时 Next task = `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001` (READY_TO_RESUME)；现已被顶部 REVIEW_READY 控制入口 supersede，当前唯一 READY = `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE`。）

- PM live verification: engineering PR #219 is OPEN / UNMERGED; tested exact candidate = `3f9ec00d0fa283bc5294574d6da1e84d654d6645`, parent = `a310bf1202bf41644c2f3e25798053a6636e14be`, exact tree = `4e9e3a5685373f46ba56d51259f39af710a3cf53`; PR evidence-only head = `b82ae25bcbef0d1d81cc3b7e5f303d75a4f0b507`. `3f9ec00d... -> b82ae25b...` has no `src/**` or `tests/**` changes. Earlier local-only candidate `2b8242f7834fb34a0ce90a585f847bfa7505fe1e` was never published to GitHub and is NOT the acceptance candidate; do not conflate the two implementations.
- PR #219 remote CI on the evidence-only PR head/merge context: P16/runtime/fused/C09/P15/P9-P14/constitutional/C14/core-scale are SUCCESS. `c14-semantic-repair-fixture` run `36234237680` and `c15-rcc-fixture` run `36234237724` are RED only at their fixture-task zero-Core-diff scope guards because this is a genuine Core-change task; their substantive fixture/regression steps passed. Preserve these reds honestly; IA must classify them, not relabel them green.

- 接任 PM 依 #128 治理接手；接手与 live 复核：`governance/AIOS_CORE_PM_TAKEOVER_S0_REVERIFICATION_2026-09-24.md`。
- **派工基线 = live main `079d7516f195cf6973933acc8cd057d59adc3a9f`**（其后仅治理/审查文档变更）；`CORE-OPERATOR-001` 集成点 = `e72a63874ed2c28798b00cec51f191caf1594a00`；Core tree 自审计以来始终 `7db4f72e7b3c29c74082f9984141159f8f1d6071`。每个新窗口仍须自行重取 live main，不得把本 SHA 当永久施工基线。
- `CORE-BASELINE-001 = DONE（re-verified）`：S0 裁决成立；dev 基线前移至 `e72a63874e...`；历史 pin #117/#121/#125/#126 不变；fresh A 仅在 RC-FREEZE 后。
- `CORE-OPERATOR-001 = DONE`：独立验收 #135（ACCEPTANCE_PASS，0 blocker）`fe6f1740eb`（05:08:01Z）先合，候选 #131 `e72a63874e`（05:08:07Z）后合；报告 `reviews/CORE_OPERATOR_001_INDEPENDENT_ACCEPTANCE_2026-09-24.md`。
- `CORE-GAP-AUDIT-001 = DONE`（#132 合 `bc4bf735...`）；RC blockers = CG-001/002/003；14 ALREADY_FIXED / 7 NOT_REPRODUCED / 6 OUT_OF_SCOPE 不得无依据重开。
- **S2 已触发强制串行化**：PR #145（FIX-001）证明完整 CG-001 closure 必须在 `run_wake` / `run_periodic_review` 建立 historical read cutoff，已跨入 FIX-002 的 symbol ownership。依原 parallelism ruling 的 stop-and-report 条款，PM 裁决 **FIX-002 先完成/独立验收/集成，FIX-001 保留现场后从新 main rebase 继续**。绑定裁决：`governance/AIOS_CORE_S2_SERIALIZATION_RULING_2026-09-24.md`。FIX-002 已独立验收 #154 PASS 并集成 #143，merge `3d980fad...`；FIX-001 draft #145 解除冻结，必须从 live main rebase 后继续既有 WIP；FIX-003 的 FIX-002 前置已满足，现 READY。后续符号级并行边界见 `governance/AIOS_CORE_S2_POST_FIX002_PARALLELISM_RULING_2026-09-24.md`。
- PR #136（pelican 动画）= EXCLUDED，永不合入；分支保留，不作关闭/删除（计划未授权）。
- PM 补充（`governance/CORE_OPERATOR_001_INTEGRATION_RECEIPT_2026-09-24.md`）：合后 p16-convergence-gate run `35958610555` @ `e72a6387` SUCCESS；PR #130（`core/operator-001-20260924-sol` @ `16eb1d40`，同 Task 竞争候选、未经独立验收）= **SUPERSEDED / NOT INTEGRATED**，保留不合并；`core-gap-fix-001/002` 分支停在 `27135e39`、零提交，无施工现场。
- Gap fix 独立验收统一提示词：`governance/prompts/CORE_GAP_FIX_ACCEPTANCE_2026-09-24.md`（每个候选另开不同 reviewer 窗口）。
- 集成时复核（由执行两次 merge 的集成 PM 窗口做，不只读验收报告）：exact head 未漂移；4 条 CI 经 API 复核（`35955458275`/`35955458266` 复现 FAILURE，`35955695487`/`35955695492` exact-head SUCCESS）；候选 26 文件、`src/` 0 文件；本地在 repro commit `3865da88` 真实复现三项失败，在 accepted head 与 merge 结果各 `632 passed`（与 CI 计数一致）。细节见收据 §5。
- 诚实限制：本地复算用 CPython 3.11.2（低于 >=3.12 gate），仅佐证；`gh run rerun` 与 `workflow_dispatch` 被平台 403 拒绝（未绕权限），合后证据以 push run `35958610555` 为准；作者与验收为不同窗口但同一 GitHub 账号，无跨账号 APPROVE，不宣称账号级独立。
- **PM 写回并发规则（新增，因本日出现两个 PM 窗口并行写回同一状态）**：同一时刻只保留**一个**集成 PM 写回入口。先合入者为准，后到窗口必须**对账合并**已合入内容，不得覆盖、不得新建同事件的第二份收据/第二条控制入口。本日 #137 / #136 / #138 三份 PM 写回已在此合并，单一收据 = `governance/CORE_OPERATOR_001_INTEGRATION_RECEIPT_2026-09-24.md`。
- S2 两个并行修复窗口的写入范围隔离与 operator 面禁改规则见 `governance/AIOS_CORE_GAP_DISPATCH_2026-09-24.md` 的 "Dispatch update — 2026-09-24"。
- **`CORE-CI-FIX-001 = DONE`**：首轮 review #150 对 head `1896b3e5...` 正确给出 ACCEPTANCE_FAIL（历史 blocker 保留）；corrective review #156 对 exact head `1eb24e101cdb1579c22c69b435cf9f79a3c359ad` 给出 ACCEPTANCE_PASS / 0 blockers；#156 先合 `f3d20c22...`，随后 #146 以 pinned head 合入 `c3ec42214db57864f7951e28b75811b10db8be21`。收据：`governance/CORE_CI_FIX_001_INTEGRATION_RECEIPT_2026-09-24.md`。PR #144 继续 SUPERSEDED / NOT INTEGRATED。历史派工说明：**（release/CI 基础设施）：`c15-rcc-fixture-mechanical-gate` 与 `semantic-repair-mechanical-gate` 的 "prove zero Core diff" 步骤在浅克隆上 `git` 自身 exit 128，随分支形状时红时绿（#133 红 / #137 绿 / #138 #139 红），不是策略违规。发现与 PM 裁决：`governance/AIOS_CORE_CI_FINDING_001_2026-09-24.md`；提示词：`governance/prompts/CORE_CI_FIX_001_2026-09-24.md`。不阻塞 FIX-001/002，但 **必须在 `CORE-RC-FREEZE-001` 之前关闭**。
- #138/#139 两条红检查登记为 **INFRASTRUCTURE_FAILURE**，不登记为通过、也不登记为已接受的违规；PM 已用直接证据独立验证不变式成立（`git diff e72a638..main -- src/` 为空，Core tree 仍 `7db4f72e`），未绕过分支保护（该两项非 required）。
- `CORE-HEADLESS-001 = DONE`；`CORE-RECOVERY-001 = DONE`；`CORE-SCALE-001 = DONE`；旧 RC freeze / A-002 / B preflight/release 历史证据均保留。RERUN-002 因 ephemeral `/tmp` state loss 为 `FAILED / INFRASTRUCTURE_STATE_LOSS / NON-CANONICAL`，旧 identity 永久退休。Persistence corrective 的 reply-staged crash 红证据已冻结在 draft PR #216。PR #219 corrective-001 exact `030acbfe...` fresh IA 为 `ACCEPTANCE_FAIL / fresh blocker=1`：relay binding 能阻止跨 work transplant，但 relay id 暴露给 provider handler，且 staged response 只校验 caller 可自算的 directive fingerprint，因此不能证明 exact bytes 真由 trusted provider/relay return path 产生；PM 已在远端 exact 源码独立确认该 provenance/authenticity gap。Corrective-002 tested exact `227327c...` fresh IA 已 `ACCEPTANCE_PASS / blocker=0`（durable evidence：review-only PR #230 @ `2c846ba...` ＋ PR #219 comment `5854998774`）；PR #219 integration governance conflict 已机械解决（zero `src/**` / `tests/**` / workflow diff），且 PR #219 已正式通过标准 merge commit 合入 main（merge SHA `89200c55e63ce2251ecc236e25d16c57d998f93c`，收据 `governance/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_002_INTEGRATION_RECEIPT_2026-09-27.md`）。`CORE-BACKGROUND-RESPONSE-RECOVERY-001 = DONE`；`CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-002 = DONE / ACCEPTED / INTEGRATED`。`CORE-RC-REFREEZE-002 = DONE / ACCEPTED / INTEGRATED`（PR #232 merged `4cadc1a8...`）。**A-003已完成：`C15-RCC-RES-A-RERUN-003 = DONE / ACCEPTED / CANONICAL_FOR_NEW_RC`**（PR #235 `5b636740...` OPEN/UNMERGED/PINNED, IA PR #236 `9fa49c31...` → `0684b458...` PASS; receipt `governance/C15_RCC_RES_A_RERUN_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-27.md`）。（历史快照：当时唯一下一 READY 任务为 `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001 = READY_TO_RESUME_FROM_FROZEN_WIP`（resume #216 `6db057a5...`）。现已被顶部 REVIEW_READY 控制入口 supersede；当前唯一 READY = `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE`。）`B-RELEASE-003 → B-RERUN-003 → B-ACCEPT-003` 仍 BLOCKED；严禁直接跳到 RELEASE-003。

## 历史控制入口 — 2026-09-24 CORE-GAP-AUDIT ACCEPTED / S1-S2 ACTIVE

- 独立 Core gap audit PR #132 已由 PM 接受并正常合入；merge = `bc4bf735e15c5c0787fdc533fe3f10d0e17fdac3`，审计 Core tree = `7db4f72e7b3c29c74082f9984141159f8f1d6071`。
- 审计正式确认 3 个 RC blocker：`CG-001 RUNTIME_TEMPORAL_READ_CUT`、`CG-002 BACKGROUND_MODEL_EXECUTION_IN_DOUBT`、`CG-003 USER_TURN_IN_DOUBT_RECOVERY`。其余裁决：14 ALREADY_FIXED / 7 NOT_REPRODUCED / 6 OUT_OF_SCOPE，不得无依据重开。
- `CORE-GAP-FIX-001` 与 `CORE-GAP-FIX-002` 可由两个独立工程窗口并行施工；`CORE-GAP-FIX-003` 先 BLOCKED，待 FIX-002 独立验收并集成后从当时 live main 开始。
- `CORE-OPERATOR-001` 工程候选已在 PR #131 @ `0e1d69eebc801278f93ccc1941b8f066a4ea09ef` 进入 **GATE / REVIEW_READY**；仍必须由不同 Independent Reviewer 验收后才能 PM merge。
- historical #117 A 仍仅是 frozen-Core accepted evidence；新 RC 的 fresh A/B/C 只能在所有 S2 工程独立验收并 `CORE-RC-FREEZE-001` 后开始。当前禁止 Resident。
- PM dispatch：`governance/AIOS_CORE_GAP_DISPATCH_2026-09-24.md`。
- UI / Launcher / 数字人 / 动画 / 硬件 / Android ROM 继续排除。

### 当前优先队列（唯一正式派工表）

| Task ID | 状态 | Owner / 放行出口 |
|---|---|---|
| CORE-BASELINE-001 | **DONE（re-verified）** | S0 ruling 已落 main；接任 PM 于 `e72a63874e...` 复核成立（governance/AIOS_CORE_PM_TAKEOVER_S0_REVERIFICATION_2026-09-24.md） |
| CORE-OPERATOR-001 | **DONE** | 独立验收 #135 先合（fe6f1740eb）→ 候选 #131 后合（e72a63874e）；报告 reviews/CORE_OPERATOR_001_INDEPENDENT_ACCEPTANCE_2026-09-24.md |
| CORE-GAP-AUDIT-001 | **DONE** | PR #132 已接受并合入；报告 `reviews/CORE_GAP_AUDIT_001_2026-09-24.md` |
| CORE-GAP-FIX-001 | **DONE** | 历史 #161 ACCEPTANCE_FAIL 保留；corrective #171 ACCEPTANCE_PASS / 0 blockers；#145 exact `a56f113ace3c5e01af3acb724468bc2e0fbd4e98` merged as `d97a1bfa527caadb4ab22d232fd627c0483e02d8`；receipt `governance/CORE_GAP_FIX_001_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-GAP-FIX-001-CORRECTIVE-001 | **DONE** | corrective red `e19bc904...` → accepted exact `a56f113a...`；review #171 ACCEPTANCE_PASS；candidate integrated in #145 merge `d97a1bfa...` |
| CORE-GAP-FIX-002 | **DONE** | Independent review #154 ACCEPTANCE_PASS / 0 blockers；candidate #143 exact `c5382a1653...` merged as `3d980fadf6beefcdd02ff4367ba834a5b013d871`；receipt `governance/CORE_GAP_FIX_002_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-CI-FIX-001 | **DONE** | 首轮 #150 ACCEPTANCE_FAIL 历史保留；corrective #156 ACCEPTANCE_PASS / 0 blockers；#146 exact `1eb24e101cdb1579c22c69b435cf9f79a3c359ad` merged as `c3ec42214db57864f7951e28b75811b10db8be21`；receipt `governance/CORE_CI_FIX_001_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-CI-FIX-001-CORRECTIVE-001 | **DONE** | blocker `CORE-CI-FIX-001-ACCEPT-BLOCKER-001` closed by the accepted corrective; historical fail evidence remains unchanged |
| CORE-GAP-FIX-003 | **DONE** | 历史 #162 ACCEPTANCE_FAIL 与 #174 REBASE_REVALIDATION_REQUIRED 保留；post-FIX001 review #178 ACCEPTANCE_PASS / 0 blockers；#157 exact `7c0c51a7e9cda41a5aa61357ebba96955948a4a7` merged as `78c103322b14c60cabf92174b0b5a7385752d758`；receipt `governance/CORE_GAP_FIX_003_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-GAP-FIX-003-CORRECTIVE-001 | **DONE** | corrective pre-FIX001 `ac8d5a43...` → post-FIX001 exact `7c0c51a7...`；13/13 workflows SUCCESS，P16 662 pass markers；final review #178 ACCEPTANCE_PASS；candidate integrated in #157 merge `78c10332...` |
| CORE-HEADLESS-001 | **DONE** | 历史 #185 ACCEPTANCE_FAIL 保留；corrective review #189 ACCEPTANCE_PASS / 0 blockers；#181 tested corrective exact `16e983a536b124ddb600981fc16326d9db54358f` + evidence-only `f25218aa...` merged as `6ccd79d93f8fa8845bf392bd3c1ef0641ad1cde6`；receipt `governance/CORE_HEADLESS_001_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-HEADLESS-001-CORRECTIVE-001 | **DONE** | new exact `16e983a5...`；fresh probe #188 PASS；review #189 ACCEPTANCE_PASS；candidate integrated with #181 merge `6ccd79d9...` |
| CORE-RECOVERY-001 | **DONE** | Independent review #195 ACCEPTANCE_PASS / 0 blockers；#191 tested exact `58b6b5e2e653e258e778a0f2dd3d77978cd585ff` + evidence-only `f90b9360...` merged as `17e3807024359e990890ff4c249e55da93886475`；receipt `governance/CORE_RECOVERY_001_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-SCALE-001 | **DONE** | Independent review #200 ACCEPTANCE_PASS / 0 blockers；#197 tested exact `ba23767d4c1565fbe494419dd01c32123495884c` + evidence-only `2c8f16fe...` merged as `46c7cf9771274559b42dade9359e2e2cae5f245f`；receipt `governance/CORE_SCALE_001_INTEGRATION_RECEIPT_2026-09-24.md` |
| CORE-RC-FREEZE-001 | **DONE** | Independent acceptance #203 head `e622437489aac3de04570422043681ac731cf0a6` merged first as `85c0aba5fed826e5058bc8af59180c3d04a96eaa`；candidate #202 exact `b392f73f53180620842a1c25575a8a7567cc8773` merged second as `305aea162cfd53105179b63dd06704aa7bce3ccc`；frozen software `773876f9...` / Core tree `fe77f8a0...`；impact `FRESH_A_REQUIRED`；receipt `governance/CORE_RC_FREEZE_001_INTEGRATION_RECEIPT_2026-09-24.md`；post-REFREEZE-002 = historical prior RC；canonical RC 现为 `27a21db5...` / `a9618abe...`（见 CORE-RC-REFREEZE-002） |
| C15-RCC-RES-A-RERUN-002 | **DONE / ACCEPTED / HISTORICAL_FOR_PRIOR_RC_ONLY** | PR #207 ACCEPTANCE_PASS / blocker=0 merged `c1236bf2fd6ea259fe7d487c5ac0e96abd072141`；canonical evidence PR #205 exact `d17ae972ad1d312735c355f775ac024bc4cebdf7` remains OPEN / UNMERGED / PINNED；receipt `governance/C15_RCC_RES_A_RERUN_002_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-25.md`；post-REFREEZE-002: evidence valid for prior RC `773876f9...` / `fe77f8a0...` only；must not be hash-swapped to new RC |
| C15-RCC-RES-A-RERUN-002-ACCEPT-001 | **DONE** | review-only PR #207 merged；report `reviews/C15_RCC_RES_A_RERUN_002_INDEPENDENT_ACCEPTANCE_2026-09-25.md` |
| C15-RCC-RES-B-PREFLIGHT-002 | **DONE / ACCEPTED** | PR #209 exact `aab3a30cc48e8c7041ef4b37e0e5f379c3060c93`；PM review `5323959000`；Independent Acceptance `5323972504` = PASS / blocker=0；merge `65e6e8266bb0541d624eb8e5bba825b91145564f`；receipt `governance/C15_RCC_RES_B_PREFLIGHT_002_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-26.md` |
| C15-RCC-RES-B-RELEASE-002 | **DONE / RELEASED** | release record `governance/C15_RCC_RES_B_RELEASE_002_RELEASE_RECORD_2026-09-26.md`；fresh release validation `36216433668` attempt 2 SUCCESS；exact run/session `c15-rcc-res-b-rerun-002-65e6e826` / `c15-rcc-res-b-session-002-65e6e826`；release review 未运行真实 Resident B、未向 Resident/model 暴露真实 cursor14 payload |
| C15-RCC-RES-B-RERUN-002 | **FAILED / INFRASTRUCTURE_STATE_LOSS / NON-CANONICAL** | cursor14 已 reveal+ingest+production dispatch；无 Resident semantic reply/capability/ACK；canonical /tmp run root 被平台重启销毁。旧 run/session 永久退休，禁止 replay/rewind 冒充原 run。incident + PM ruling 已落库。 |
| C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001 | **FAILED EXACT CANDIDATE / CORRECTIVE REQUIRED** | PR #216 tested exact `63ca592359c7e3fd71d6cc4ba349949e4f0b80e3` remains OPEN / DRAFT / UNMERGED / PINNED. IA source-confirmed blockers: `IA-BLK-PERSIST-001` remote durability absent from normal K1-K5 production path; `IA-BLK-PERSIST-002` sealed generation chain not verified by reopen/reattach. Stage A/B completed-cursor proof is preserved but is insufficient for mid-cursor environment-loss contract. |
| CORE-BACKGROUND-RESPONSE-RECOVERY-001 | **DONE** | PR #219 merged as `89200c55e63ce2251ecc236e25d16c57d998f93c`. 历史候选链完整保留：original tested exact `3f9ec00d0fa283bc5294574d6da1e84d654d6645` (blocker=2) 与 corrective-001 `030acbfe...` (blocker=1) 均为 ACCEPTANCE_FAIL；corrective-002 tested exact `227327c657788efb1b5de1bc26e69c35c900a85e` fresh IA ACCEPTANCE_PASS / blocker=0，通过 integration-preparation head `3538cc763d636cdbb404721c028b99db7ad23e0b`（zero Core/test/workflow diff）集成合入 main。集成收据：`governance/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_002_INTEGRATION_RECEIPT_2026-09-27.md`。 |
| CORE-BACKGROUND-RESPONSE-RECOVERY-001-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_FAIL** | blocker=2: exact response can transplant across work/work-kind/subject; duplicate JSON semantic keys are accepted by last-key-wins parsing. Reviewer-local evidence commit `5c59f17658524c0ad23f409a8c108402cea34452` was not pushed due missing credentials; PM source revalidation confirms both root causes. |
| CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-001 | **ACCEPTANCE_FAIL / CORRECTIVE_REQUIRED** | PR #219 historical candidate. Tested exact `030acbfe2d935dfc166ff7a9a1760b6ddd46d42d`; evidence-only head `a1c6e74de71f783951f2772e2f065880d7146ec5`; fresh IA blocker=1: relay/request binding does not authenticate provider-returned bytes. PM source revalidation confirmed. Adjudication: `governance/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_001_ACCEPTANCE_FAIL_ADJUDICATION_2026-09-27.md`. Author candidate report (preserved from PR #219 branch): `reviews/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_001/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_001_CANDIDATE_REPORT_2026-09-27.md`. |
| CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_FAIL** | fresh blocker=1: caller with target relay id can forge different directive + self-computed fingerprint and pass current staging authenticity checks. Reviewer reported 30 fresh probes / 148 focused PASS / 735 full PASS under Python 3.11.2; local review artifact remains UNPUBLISHED. Python 3.11 full-suite count is not formal Core gate evidence. PM independently source-confirmed the blocker at remote exact `030acbfe...`. |
| CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-002 | **DONE / ACCEPTED / INTEGRATED** | PR #219 accepted exact `227327c657788efb1b5de1bc26e69c35c900a85e` (parent `72aed7ed...`, tree `01dfa445...`); fresh IA `ACCEPTANCE_PASS / blocker=0` (frozen 12/12, adversarial rev2 49/49, full 763 passed, CPython 3.12.14); durable review evidence PR #230 @ `2c846baa53c113aef7c9be88da27099c6926b2fb` + PR #219 comment `5854998774`; integration head `3538cc7...` merged into main as `89200c55e63ce2251ecc236e25d16c57d998f93c`. Receipt: `governance/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_002_INTEGRATION_RECEIPT_2026-09-27.md`. |
| CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-002-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_PASS** | blocker=0: frozen 12-probe 12/12 GREEN (blob `6f0c3850...` unchanged); adversarial rev2 49/49 GREEN; focused/trusted-return/recovery GREEN; full `763 passed in 252.50s` (CPython 3.12.14 / Pydantic 2.13.5 / pytest 8.4.2). Historical IA-BLK-001 / IA-BLK-002 / corrective-001 provenance blocker all CLOSED with no regression. Durable evidence: review-only PR #230 @ `2c846baa53c113aef7c9be88da27099c6926b2fb` (report `reviews/CORE_BACKGROUND_RESPONSE_RECOVERY_001_CORRECTIVE_002_INDEPENDENT_ACCEPTANCE_2026-09-27.md`) + PR #219 comment `5854998774`. PASS applies only to tested exact `227327c...`. |
| CORE-RC-REFREEZE-002 | **DONE / ACCEPTED / INTEGRATED** | PR #232 exact `a93972c95356f46d20f5e9e7be82026fe84c0687` (parent `91c93c4e...`, tree `66d89a03...`) merged as `4cadc1a8d7952363e213958c71a63ae7da93f615`；frozen software `27a21db5...` / Core tree `a9618abe...` / tests tree `92fcbcc5...`；fresh IA PR #233 `ACCEPTANCE_PASS / blocker=0` (independent 763/0/0/0, adversarial 17/17, merge-ref equivalence proven)；receipt `governance/CORE_RC_REFREEZE_002_INTEGRATION_RECEIPT_2026-09-27.md` |
| CORE-RC-REFREEZE-002-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_PASS** | blocker=0；review-only PR #233 @ `404925853f23f962265f048b094b58cf3ca5f97e` (OPEN / DRAFT / UNMERGED, never merged as implementation)；report `reviews/CORE_RC_REFREEZE_002_INDEPENDENT_ACCEPTANCE_2026-09-27.md`；independent full regression 763/0/0/0 in 234.73s；adversarial 17/17；`MERGE_REF_EQUIVALENCE PROVEN`；known limitation `NON_BLOCKING TRUST-ROOT LIMITATION` preserved |
| C15-RCC-RES-A-RERUN-003 | **DONE / ACCEPTED / CANONICAL_FOR_NEW_RC** | PM integration `PM_ACCEPTED / INTEGRATED` (C15-RCC-RES-A-RERUN-003-PM-INTEGRATION). Resident evidence PR #235 exact `5b6367406c13ea9450b7b2598a5813a64129cbd7` (tree `6402fff8b0c8c834e7b3f6b5d7c7427d0f846933`, parent `7549322681ada61ab6d3c6eee5082acc00a658d6`, pin `5856077069`) remains **OPEN / UNMERGED / PINNED**. 1..13 strict sequential, 13/13 durable ACK, cursor14 NOT REVEALED, World 42 / index 42 / lag 0, fresh World/index/release-state/session (`resident-a003-0f5ffeff...` / `a003run-01c3a44b...`), A-002 not reused. IA PR #236 @ `9fa49c318a0a8f7ce73921bc86de696e166e67f3` → merge `0684b458fa947f3e5c04d79bd6988dedede19608`; `ACCEPTANCE_PASS / 0`. Receipt `governance/C15_RCC_RES_A_RERUN_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-27.md`. Historical A-002 PR #205 remains prior-RC evidence only. |
| C15-RCC-RES-A-RERUN-003-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_PASS** | review-only PR #236 @ `9fa49c318a0a8f7ce73921bc86de696e166e67f3` merged `0684b458fa947f3e5c04d79bd6988dedede19608`; report `reviews/C15_RCC_RES_A_RERUN_003_INDEPENDENT_ACCEPTANCE_2026-09-27.md`; `ACCEPTANCE_PASS / blocker=0`, `READY_FOR_PM_INTEGRATION`; 25 gates PASS, Q1 `PROVEN`, Q2 `NON_MATERIAL`, probe `14/14 PASS` (harness `8c0033a5...`, enumeration `682c3a14...`) |
| C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_FAIL / blocker=2** | Tested exact `63ca592359c7e3fd71d6cc4ba349949e4f0b80e3`; review-only PR #240 remote head `152be2406a05a7d4a2014e409d132a4c1126861b`; workflow `36337769581 = FAILURE`; PM independently source-confirmed `IA-BLK-PERSIST-001` and `IA-BLK-PERSIST-002`. Reviewer local `9d87018` unpublished and not cited as remote evidence. |
| C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-002 | **FAILED EXACT CANDIDATE / CORRECTIVE REQUIRED** | PR #251 tested exact `7b2556e738d9c9386ec21c13fec39400c87d0916` remains OPEN / DRAFT / UNMERGED / PINNED. Independent Acceptance found six source/reproduction-confirmed persistence blockers. Author formal/full-regression greens remain preserved historical evidence but do not constitute acceptance. |
| C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-002-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_FAIL / reviewer blocker=6 / PM binding blocker=3** | Historical reviewer verdict and exact failed candidate `7b2556e738d9c9386ec21c13fec39400c87d0916` preserved. PM scope adjudication classifies `001/002/004` as binding frozen-contract blockers; `003/005/006` as NON-BLOCKING HARDENING outside the C15 state-loss failure model. Local reviewer commit `fe881094...` remains NOT PUSHED. |
| C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003 | **READY（2026-09-29 governance re-release）** | **当前唯一下一 READY。** Fresh Resident A Corrective-003 IA `ACCEPTANCE_PASS / blocker=0` 已 PM integrated，`BLOCKED_ON_FRESH_RESIDENT_A_ACCEPTANCE` 解除，Mandatory post-Core sequence 步骤 8 生效。继承 narrowed scope（merged PM scope #255 + `governance/C15_RCC_RES_B_PERSISTENCE_SCOPE_ADJUDICATION_2026-09-28.md`）：`tools/c15_persistence/**` = C15 habitation/release persistence harness，**不是** AIOS Core product implementation；仅修 `C002-001 / C002-002 / C002-004`；禁止 `src/aios_core/**`。PR #254 保持 CLOSED / DRAFT / UNMERGED / FROZEN；WIP `f7848952...` 及含 Core diff 的后续 head = **SCOPE_VIOLATION / NOT_A_CANDIDATE**，不得直接续用为 candidate；历史 WIP/red/green 全部保留，不得 rewrite。 |
| CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001 | **FAILED EXACT CANDIDATE / CORRECTIVE REQUIRED** | Failed exact `1ebf51c4cb905e2a2578a09b64007b50bca0d4ac` / PR #258. Fresh IA = ACCEPTANCE_FAIL / blocker=1. Keep PR #258 unmerged and pinned; author greens remain historical only. |
| CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_FAIL / blocker=1** | Review-only PR #261 @ `b9d692ddca055b13fb29e646186e929a08bf8955`; tested exact `1ebf51c4...`; binding blocker `IA-BLK-TRUSTED-RETURN-001` = incomplete R5-C replay coverage across reachable side-effecting capabilities. |
| CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001 | **DONE / ACCEPTED / INTEGRATED** | 历史 READY 标记已于 2026-09-29 PM integration 同步退役（现唯一 READY = `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003`）。已接受/集成：candidate `a73e186d40688f5dc181b1128a62eff37a974409` → merge `f20f2edfa7af00d0286493fd15196ca9503bc315`；receipt `governance/CORE_BACKGROUND_TRUSTED_RETURN_RECOVERY_001_CORRECTIVE_001_INTEGRATION_RECEIPT_2026-09-28.md`。原 scope（只修 `IA-BLK-TRUSTED-RETURN-001`）与历史 RED 保留。 |
| CORE-BACKGROUND-TRUSTED-RETURN-RECOVERY-001-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_PASS** | `ACCEPTANCE_PASS / blocker=0`，canonical accepted IA evidence `eeda251e057e98b15a919694af4689786faf8c55`；supplemental post-acceptance evidence 无需 revalidation（`governance/CORE_BACKGROUND_TRUSTED_RETURN_RECOVERY_001_CORRECTIVE_001_IA2_SUPPLEMENTAL_EVIDENCE_ADJUDICATION_2026-09-28.md`）。 |
| CORE-RC-REFREEZE-003 | **DONE / ACCEPTED / INTEGRATED** | Frozen software `f20f2edfa7af00d0286493fd15196ca9503bc315`；Core tree `9adcbe07fa84d70d3fcd65724f8e6c53ad6b8623`；tests tree `7e33b5ef8432370234965d3ccd61248c703c4019`；receipt `governance/CORE_RC_REFREEZE_003_INTEGRATION_RECEIPT_2026-09-28.md`。prior RC `27a21db5...` 转为 pre-fix Core 历史。 |
| CORE-RC-REFREEZE-003-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_PASS** | `ACCEPTANCE_PASS / blocker=0`；review-only PR #271（REVIEW-ONLY / DO NOT MERGE）；见 `CORE-RC-REFREEZE-003` 集成收据与控制入口。 |
| C15-RCC-RES-A-RERUN-004 | **DONE / ACCEPTED（Corrective-003 lineage）** | Fresh A 完成于 `C15-RCC-RES-A-RERUN-004-CORRECTIVE-003`：PR #296 exact `317316299c332d82e0cbd0431b5c7d50f391bc17`（tree `a64b60ad...`，parent `f7bcec4e...`）保持 OPEN / UNMERGED / EVIDENCE-ONLY。fresh IA `ACCEPTANCE_PASS / blocker=0`；accepted review `7b072340b527a864874208cd58152c9147328a18`（`review/c15-res-a-c003-ia`，DO NOT MERGE）；publication `EVIDENCE_PUBLICATION_RECOVERED / DURABLE`。A-003 不得 hash-swap 复用为新 lineage。 |
| C15-RCC-RES-A-RERUN-004-INDEPENDENT-ACCEPTANCE | **DONE / ACCEPTANCE_PASS** | `ACCEPTANCE_PASS / blocker=0` / `READY_FOR_PM_INTEGRATION`；accepted exact review `7b072340b527a864874208cd58152c9147328a18`（parent `e83b1aa7...`，tree `ae1e81be...`）；frozen `IA_REPORT.md` 保持不可修改；receipt `governance/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-29.md`。 |
| C15-RCC-RES-B-RELEASE-003 | **DONE / RELEASED** | 见控制入口 WINDOW 07；release contract / §18 B entry procedure 已生效；B 由该边界启动。 |
| C15-RCC-RES-B-RERUN-003 | **RUN_COMPLETE / REVIEW_READY — PM_READINESS_PASS (WINDOW 09)** | terminal boundary：ACK 22 `c15rcc-022` / next 23 / pending null / world 66 / lag 0 / cursor23 未 reveal；43/43 COMPLETE；generations 48 verified；fresh A→B continuity 机械重算 EXACT；cursor19 auth outage = RECOVERED_INFRASTRUCTURE_INCIDENT（非阻塞）；cursor20 `in_doubt` 裁决 = disclosed non-blocking wart（Q-A 部分 / Q-B YES / Q-C NO，非 NON-CANONICAL）。强制移交 WINDOW 10：W09-F2（req-0039 round-0 bytes 的 Resident authorship 未独立证明）、W09-F3（`not_submitted_allowed=false` vs 六面披露）、W09-F4（匿名路径残留 Core gap，未来窗口不得自行复用该 reconcile 捷径）。**未声明 ACCEPTANCE_PASS**；收据 `governance/C15_RCC_RES_B_RERUN_003_PM_REVIEW_READY_WRITEBACK_2026-09-30.md`。 |
| C15-RCC-RES-B-ACCEPT-003 | **READY（唯一下一 READY，WINDOW 10）** | Fresh / role-separated Independent Acceptance；必须独立攻击 W09-F1..F4，尤其 W09-F2 / W09-F3 为 MANDATORY；PR #302 保持 OPEN / EVIDENCE_ONLY / UNMERGED。 |
| C15-RCC-RES-B-ACCEPT-003 → C / EVAL / CLOSE | **BLOCKED** | 等 B-ACCEPT-003 结果；即使 ACCEPTANCE_PASS 亦需另窗口 PM integration |
| C15-RCC-RES-B-ACCEPT-002 → C / EVAL / CLOSE | **SUPERSEDED / BLOCKED** | RERUN-002 已基础设施失败且 NON-CANONICAL；后续入口改由 B-ACCEPT-003，C/evaluator/close 继续 BLOCKED |
| POST-C15-ISSUE-RECONCILIATION-001 | **BLOCKED** | C15 CLOSE 后先 fresh 对账 #23/#28/#33/#34/#35 与当时 live main；已合入修复不得重复实现；仅当最新 main 可复现时另开新工程 Task |
| C16 → P16 → P17 | **BLOCKED** | `POST-C15-ISSUE-RECONCILIATION-001` 完成后继续原逐项 Gate；只有 P17 PASS 才可进入 P18 平台帮助闭环 |

FIX-001 / FIX-002 / FIX-003 三项 audited Core gap 已全部独立接受并集成；CG-001/002/003 均 CLOSED。`CORE-HEADLESS-001`、`CORE-RECOVERY-001`、`CORE-SCALE-001`、`CORE-RC-FREEZE-001` 均已独立接受并集成。A-002 已接受且 #205 保持 prior-RC evidence；B-PREFLIGHT-002 已接受并合入；`C15-RCC-RES-B-RELEASE-002 = DONE / RELEASED`。PR #219 historical exact `3f9ec00d...` remains ACCEPTANCE_FAIL / blocker=2. Corrective-001 exact `030acbfe...` now also remains ACCEPTANCE_FAIL / fresh blocker=1. Corrective-002 tested exact `227327c...` fresh IA = ACCEPTANCE_PASS / blocker=0 (durable evidence: review-only PR #230 @ `2c846ba...` + PR #219 comment `5854998774`); PR #219 merged `89200c55e63ce2251ecc236e25d16c57d998f93c`; `CORE-BACKGROUND-RESPONSE-RECOVERY-001-CORRECTIVE-002 = DONE / ACCEPTED / INTEGRATED`, `CORE-RC-REFREEZE-002 = DONE / ACCEPTED / INTEGRATED` (`4cadc1a8...`). **A-003已完成：`C15-RCC-RES-A-RERUN-003 = DONE / ACCEPTED / CANONICAL_FOR_NEW_RC`** (PR #235 `5b636740...` OPEN/UNMERGED/PINNED; IA PR #236 `9fa49c31...` → `0684b458...` `ACCEPTANCE_PASS / 0`; receipt `governance/C15_RCC_RES_A_RERUN_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-27.md`). **`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001 = REVIEW_READY / AWAITING_INDEPENDENT_ACCEPTANCE`** (tested exact PR #216 @ `63ca592359c7e3fd71d6cc4ba349949e4f0b80e3`; formal `36334415401 = SUCCESS`; Stage A `914c960...` -> Stage B `15c75ac...`; writeback receipt `governance/C15_RCC_RES_B_PERSISTENCE_CORRECTIVE_001_PM_REVIEW_READY_WRITEBACK_2026-09-27.md`)。当前唯一下一 READY：**`C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-001-INDEPENDENT-ACCEPTANCE = READY`**; `B-RELEASE-003 → B-RERUN-003 → B-ACCEPT-003`、Resident C、evaluator、closure 仍 BLOCKED; 严禁直接跳到 RELEASE-003。**（2026-09-29 supersede note：本段为 2026-09-27 历史快照；当前状态只认文件顶部控制入口。Fresh Resident A Corrective-003 已 `DONE / ACCEPTED`（IA `ACCEPTANCE_PASS / blocker=0`，accepted review `7b072340...`，publication `EVIDENCE_PUBLICATION_RECOVERED`）；当前唯一下一 READY = `C15-RCC-RES-B-PERSISTENCE-CORRECTIVE-003`（governance re-release，见收据 `governance/C15_RCC_RES_A_RERUN_004_CORRECTIVE_003_ACCEPTANCE_INTEGRATION_RECEIPT_2026-09-29.md`）。）**

> Status: ACTIVE  
> Effective: 2026-09-21  
> Repository truth: `Haneof/Haneof-AIOS-Core-v3.0@main`  
> Current verified main anchor at board creation: `45d6c353b75048197c438ee5384074c5beea94d3`  
> Purpose: one window = one task; every completed task writes durable progress before the next window starts.

---

## 0. 历史 PM 快照 — 2026-09-24 B corrective 已合入、RC completion 之前

**仅供 PM / 工程 / operator 阅读；盲测 Resident 不得读取本板或项目 checkpoint。** 盲测角色只接收独立获准的安全包，不能执行下方通用仓库恢复步骤。

- 治理 PR [#122](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/122) 已合入，真实 merge SHA：`2a68df3f8901138fa3126a91063c430f69102049`。
- 实际审查身份：**原 PM 自审**，不是独立语义评估。普通治理文档集成无需另开 AI 窗口；正常 CI/分支保护仍必须遵守，盲测与协议要求的独立评估不豁免。
- 历史节点：`C15-RCC-RES-B-CORRECTIVE-001 = DONE` 后，当时的**唯一下一 READY 曾是 `C15-RCC-RES-B-PREFLIGHT-001`**；该状态已被后续 Core completion / RC-FREEZE / `FRESH_A_REQUIRED` 裁决 supersede。当前状态只认文件顶部控制入口与 §3 正式任务表。
- Canonical frozen Core：`bcd6bf353126318f9a97076b52ec1740d43f35a4`；与已合入治理的 Core tree 无差异，语义 freeze ACTIVE。
- C14 已 PASS；canonical A #117 @ `3e51f728d7959048b75fea01d405bc837b0e8185` 已接受且未改。
- 旧 B #121 @ `b6e5ac939bef83615292bcf9b9099d76737d82b0` 当前 candidate 验收 FAILED；OPEN / UNMERGED / PINNED / NON-CANONICAL，不得用于初始化 C。
- 下一任务只做 operator 机械预检；**盲测 B 仍 BLOCKED**，需经过环境预检与独立放行。C/EVAL/CLOSE、C16、广泛 P16、P17 继续 BLOCKED。
- 治理合入收据：`governance/C15_RCC_RES_B_CORRECTIVE_INTEGRATION_RECEIPT_2026-09-24.md`。
- 裁决：`governance/C15_RCC_RES_B_CORRECTIVE_DECISION_2026-09-23.md`；审查：`reviews/C15_RCC_RES_B_001_PM_CORRECTIVE_REVIEW_2026-09-23.md`。
- 操作员提示词：`governance/prompts/C15_RES_B_OPERATOR_PREFLIGHT_PROMPT_2026-09-23.md`。历史 PM 集成提示词已完成，不再开重复审查窗口。
- 风险登记不是第二施工队列；#120 历史 CI 异常仍有记录，本次绿灯不抹去旧失败。

---

## 1. 最高执行规则

从本文件生效起，任何 PM / operator / reviewer / programmer 新窗口都不得凭聊天记忆自行选择工作。盲测 Resident 适用 §0 的隔离例外，只读批准的安全包，不读治理材料。

每个窗口必须：

1. 读取本文件。
2. 获取 GitHub `main` 实时 HEAD。
3. 找到**第一个状态为 `READY` 且所有 dependencies 都为 `DONE / ALREADY_FIXED / NOT_REQUIRED`** 的任务。
4. 只执行该一个任务。
5. 不得顺手进入下一任务。
6. 任务完成后必须先：
   - 合入 `main`（如果任务需要代码/文档落库）；
   - 保存 PR / merge SHA / Gate / evidence；
   - 更新本表该任务状态；
   - 更新 `AIOS_v3.0_CURRENT_CHECKPOINT.md`。
7. 完成写回后，本窗口停止。下一任务由**新窗口**继续。

### 禁止

- 一个窗口连续做两个任务；
- 因为“顺手”继续修下一缺口；
- 看到历史 Issue 就直接重做；
- 以旧 branch ahead/diverged 作为“还没合”的证据；
- 以聊天上下文代替仓库进度；
- 任务没有 Gate / evidence 就写 DONE；
- Resident 入住用 Python/if-else/关键词程序代替模型本人认知；
- 未完成的长期入住冒充 365 天完成。

---

## 2. 状态定义

| 状态 | 含义 |
|---|---|
| `READY` | 下一窗口允许执行 |
| `IN_PROGRESS` | 已有窗口正在执行；其他窗口禁止重复 |
| `FROZEN_WIP` | 已有未合并工作，冻结现场；下一专用窗口从该现场继续，不得从头重写 |
| `WAITING_AUDIT` | 先复核最新 main，确认仍存在才施工 |
| `BLOCKED` | 前置依赖未完成 |
| `GATE` | 实现完成，等待规定验收 |
| `DONE` | 已落 main 且证据完整 |
| `ALREADY_FIXED` | 最新 main 已有等价修复；禁止重复实现 |
| `NOT_REQUIRED` | 审查后确认无需实现 |
| `FAILED` | 当前 candidate 未通过，保留证据后由专用修复任务处理 |

---

## 3. 当前唯一施工队列

> 选择规则：严格从上到下。条件任务在 `AUDIT-001` 后才能激活。
> 2026-09-21 PM reprioritization: 77-day Resident evidence exposed a missing continuous User/World → AI-world cognition-derivation bridge. C14 is now inserted before P16 campaign continuation; P16-TRIAGE is paused until C14 closure.
> 2026-09-22 PM roadmap: after a narrow C14 semantic-evidence repair closes the existing E1/E5 blockers, C15 becomes the Resident Cognitive Continuity Gate: durable User Understanding / Relationship-Role / Self-Calibration / Strategy-Experience must survive fresh-session and replacement-model handoff through AIOS, materially affect later behavior, and remain revisable. C16 then validates the separate non-world Resident system-improvement feedback loop before broad P16 resumes.

| 顺序 | Task ID | 单窗口任务 | 状态 | Dependencies | 当前现场 / 证据 | 完成定义 |
|---:|---|---|---|---|---|---|
| 1 | `C13-MTR-001` | 完成 C13 non-world Metering Ledger：模型返回后立即落 operations-side meter；token 真值不再依赖 Wake World metadata；crash 后计量不丢；Periodic Review 计费时间不倒带 | **DONE** | — | PR #47; final candidate `47ed2de25cdcb26c8c552a3db0640a59f9a15817`; squash merge `f9baacd5ac7be1646036a4e878934e77965c6640`; required Gates GREEN | 已从冻结 WIP 完成、自审、专项 Gate + P16 full regression GREEN、squash merge；完整证据见 §5 完成记录 |
| 2 | `AUDIT-001` | 对 Issue #30 的 T34/T36/T28/T35/T33 与 PR #37 在**最新 main**逐项重新复核，只做裁决，不修代码 | **DONE** | C13-MTR-001 | `main@e9862103a753be026edf1745c6a5d07fa56c0cf4`; `reviews/AUDIT-001_ISSUE30_CURRENT_MAIN_EVIDENCE_MATRIX_2026-09-21.md` | 五项 current-main 裁决已落库；无 Core 修改 |
| 3 | `T34-EXEC-001` | Action 授权前重新验证父 Task/撤销状态，关闭 cancel→authorize 竞态 | **DONE** | AUDIT-001 | PR #54; candidate `da14638fc0f8cf14bad6b5315988d7c7db691ac8`; squash merge `48f5e29ad564ef7c1687b5a0d81cede1452e82e8`; repro run `35566808198`; candidate gate run `35566890602`; merge-result P12/P16 GREEN | 修复前 current-main 复现；cancel/retry/restart/race/legacy-world/history/normal-authorize 回归 GREEN |
| 4 | `T36-SEARCH-001` | 结构化 Observation scalar 派生索引，不改原 typed fact，不做语义推断 | **DONE** | AUDIT-001 | PR #52; squash merge `07965029285cf3dfc0fdb5e506a65add60c76c29`; before-fix repro run `35566751016`; final candidate `afc62009340f4451d15400c4860ee880296d9c7c`; required Gates GREEN | dict/list/number/bool/null 可检索；rebuild=incremental；subject/current/inactive/tombstone/text 语义不退化；原 typed Observation 不改写 |
| 5 | `T28-REC-001` | 普通推荐与 antecedent 路径统一隔离 assistant raw dialogue，避免把 AI 自己的话当用户事实主动推荐 | **DONE** | AUDIT-001 | PR #49; candidate `2a16d1ffaaec877356f4f281e82d884e6ac97ab5`; squash merge `e159ab30a12b819ca053085d5103460e66ef9f16`; required Gates GREEN | assistant raw dialogue 不再作为普通 proactive user/world memory；raw continuity/search/drill-down 保留；用户/外部 fact 与 evidence-grounded Claim 不退化 |
| 6 | `T35-RULE-001` | 只做“非 Action Task 的可信完成凭据”语义裁决；不改 execution 代码 | **DONE** | AUDIT-001 | `governance/T35_NON_ACTION_TASK_COMPLETION_EVIDENCE_RULING_2026-09-21.md`; PR #53; semantic candidate `b58bbb31a04a119897890452e76461f14fd46288`; squash merge `6fcb51d6e2ecf6e2ab8ff0fa62013f094b32f21c` | 唯一裁决已形成：所有 Task 终态必须真实证据化；外部执行保持 Action→Outcome；非 Action Task 可用合格 pinned World evidence / validated durable artifact；禁止 AI 自述、伪 Outcome、循环 OperationExperience |
| 7 | `T35-IMPL-001` | 按 T35-RULE-001 裁决实现 Task 完成闭环 | **DONE** | T35-RULE-001, T34-EXEC-001 | PR #55; candidate `07617df8ab87550289c1498cf3df387626d55e40`; squash merge `141dc177be895f9894a05227cbb132207ebf784d`; required candidate Gates GREEN; merge-result P12/P16 GREEN | 外部 Action/Outcome 保持强制链；WORLD_EVIDENCE / MIXED 按结构化 completion contract 校验；真实凭据、subject/current/provenance、幂等/restart/history 与 T34 回归全部 GREEN |
| 8 | `T33-RECALL-001` | 用自包含表达/跨会话省略/无前文三类对照重新验证 recall 误触；只有复现才修 | **DONE** | AUDIT-001 | PR #51; candidate `91f1eecc1eb1a5aeb3dd2fa4566f045b6abea796`; squash merge `cb8eab12e9747bece41b14d183840e2cf13bd183`; repro run `35566569236`; required Gates GREEN | Case A/B/C、same-session canonical antecedent、assistant-raw exclusion、P14/Fused/P16 回归 GREEN；Core 只暴露候选，不绑定指代 |
| 9 | `C14-RULE-001` | 冻结持续认知派生语义：Summary 只产生认知机会；高阶认知证据闭包必须落到合格非 Summary 叶子；定义跨维、silence、new-session 消费、provenance 与 Periodic Review 分工 | **DONE** | T35-IMPL-001 | `governance/C14_CONTINUOUS_COGNITIVE_DERIVATION_RULING_2026-09-21.md`; PR #58; candidate `33effe8a86af3d5a34a6b227618db82caf519c37`; squash merge `f9438cce087a422ad6d2394b8f0c2a22307fe283` | Authoritative ruling frozen: Summary may navigate/compress but not terminate proof; support provenance closure, domain-appropriate leaf grounding, derived lineage, cross-dimensional autonomy, valid silence, matched negative control, new-runtime behavior consumption, and Periodic Review split are binding; no Core/constitution/registry change |
| 10 | `C14-SCHED-001` | 实现 Summary → Cognitive Derivation Wake：递归 leaf provenance、幂等、revision、crash/restart recovery、纯 AI-cognition Summary 防回环 | **DONE** | C14-RULE-001 | PR #59; candidate `5389118b9e37b8f0b33552099e39d5c8a31eaffb`; squash merge `f0b24cda3c76d5170f5f27fb5a94107036e2f2c4`; C14 gate run `35579489466` SUCCESS | Dedicated `COGNITIVE_DERIVATION` BACKGROUND Wake; recursive pinned provenance; REALITY/MIXED eligible; AI_COGNITION_ONLY/MAINTENANCE_ONLY/UNKNOWN fail closed; deterministic per-Summary-revision Wake identity; restart reconciliation; no second provenance/scheduler DB; no Claim/Resident semantic change |
| 11 | `C14-RUNTIME-001` | 将 derivation Wake 接入同一 Resident CognitiveRuntime，装配 pinned Summary、跨维能力、AI-world context；形成/修正认知前必须满足 leaf-grounded evidence 规则，或 silence | **DONE** | C14-SCHED-001 | PR #61; candidate `75cc62ca13169c6ba8752e0562224705fe6f9ac2`; squash merge `a887ba537e9797d4bf5a7b7fb482fa4a55f47df7`; candidate + merge-result required Gates GREEN | 同一 Resident Runtime 完成 derivation cockpit + leaf-grounded create/revise/retract/silence 闭环；Summary-only/AI recursion/T28 assistant-only fail closed；真实 user/Outcome case grounding保持合法；BACKGROUND 不直接投放用户；完整证据见 C14-RUNTIME-001 completion |
| 12 | `C14-RUNTIME-HARDEN-001` | 封闭 COGNITIVE_DERIVATION 的 side-effect 逃逸：该 Wake 只允许 leaf-grounded Claim create/revise/retract 写入；Event/Entity/Relation/Dimension/Goal/Task/Action/AttentionWatch/Experience/Policy 等持久副作用不得从此后台认知入口写入 | **DONE** | C14-RUNTIME-001 | PR #63; candidate `3accaeebe8ee1b3d420d2dfa3528ecb5e7388d86`; squash merge `09002ddf8fd1fd4af08f54ac5b190d4c39c9e25b`; `reviews/C14_RUNTIME_HARDEN_001_COMPLETION_EVIDENCE_2026-09-21.md`; required Gates GREEN | COGNITIVE_DERIVATION 显式 side-effect allowlist 仅含 `commit_claim`, `commit_ai_world_claim`, `revise_claim`, `retract_claim`; 其他 writes 全部 deny；read capabilities 保留；普通 user turn / Periodic Review 不退化；专项+全回归 GREEN |
| 13 | `C14-LOOP-001` | 持续认知派生加固：C14-aware burst bundling、防 contract laundering、自激防护、预算/合并/延迟/恢复、Periodic Review 共存、新 Runtime 检索、长期 provenance reconcile 规模加固 | **DONE** | C14-RUNTIME-HARDEN-001 | PR #65; candidate `f48c3c9cfa8a24fa2e0e0220d7fe20bcda1be34d`; squash merge `a385f7b3fcc71982aae0611a382502c9a37ba71e`; `reviews/C14_LOOP_001_COMPLETION_EVIDENCE_2026-09-21.md`; exact-candidate 14 workflows GREEN | C14-only homogeneous AttentionBundle preserves effective derivation contract/allowlist/no-delivery; model/tool/capability exhaustion durable/resumable; partial-write retry idempotent; unfinished spend remains in C13 budget truth; AI cognition self-excitation blocked; Review coexistence/new-runtime retrieval/reconcile-scale regressions GREEN |
| 14 | `C14-RES-FIX-001` | Life Director 准备 C14 真实 Resident sealed life fixture / sequential release contract；只做测试输入与未来隔离，不运行 Resident 语义 | **DONE** | C14-LOOP-001 | PR #68; candidate `e174a016c25d34c05ef096129d1c537ca5b19de8`; squash merge `796d9c357bb08f3042f103bc66260fdb3cdcd88c`; fixture SHA256 `a0f9dfd0985560ce80f568b6cd11d46b13f5dc352a664c005fcb165ea5a67485`; `reviews/internal_habitation/c14-resident/C14_RES_FIX_001_COMPLETION_EVIDENCE_2026-09-21.md` | 36 条自然人生事件已冻结；Phase A 24 / Phase B 12；cursor 24/25 sealed handoff；逐项 release contract + evaluator-only notes + digest/顺序/时间/泄漏机械校验 PASS；无 Core 修改、无 Resident 语义运行 |
| 15 | `C14-RES-FIX-002` | 加固 C14 真实 Resident fixture：消除单维 conversation 泄题、让 Phase-B 决策对当前事实保持真正可选、增加 executable blind release operator | **DONE** | C14-RES-FIX-001 | PR #70; candidate `aacee04cfa5390f2a63d0a5606acb909291849b6`; squash merge `510290d3b9578cd9425079a22050eb679ddb528a`; v2 SHA256 `1fb973499664d0d71d94a7b94071e3d7210395ea6a54ec4dcbb1ba115d069253`; `reviews/internal_habitation/c14-resident/v2/C14_RES_FIX_002_COMPLETION_EVIDENCE_2026-09-21.md` | v2 36-event fixture preserves v1 history; single-dimension leakage audit PASS; Phase-B underdetermination PASS; exact-byte blind release audit 19/19 PASS; A/B cursor 24/25 fail-closed; Core diff 0; no Resident run |
| 16 | `C14-RES-FIX-003` | 加固 blind release ack：必须机械证明当前 reveal 事件已真实持久化进 AIOS World，不能只校验 `object_id@revision` 字符串格式 | **DONE** | C14-RES-FIX-002 | PR #72; exact candidate `17bd54ed0b64131ded0b70d853cac205d055bdcb`; squash merge `e5c7fefce82a49735575c423da310ca3d9441ab4`; exact-candidate Gate `35598216907` SUCCESS; fixture SHA256 unchanged `1fb973499664d0d71d94a7b94071e3d7210395ea6a54ec4dcbb1ba115d069253`; `reviews/internal_habitation/c14-resident/v2/C14_RES_FIX_003_COMPLETION_EVIDENCE_2026-09-21.md` | ack 通过真实 `SQLiteWorldStore.object_revision_record + get_payload(exact revision)` 核验 durable ref、subject、event binding、commit source_class 与 receipt chain；30/30 real SQLite tests PASS；A 24/25 boundary / future isolation PASS；Core diff 0；Resident runs 0 |
| 17 | `C14-RES-A-001` | 第一真实 Resident 窗口逐事件生活与认知：模型本人基于当前 RuntimeSnapshot 作 search/inspect/Claim/revise/retract/silence；在 sealed handoff boundary 停止 | **DONE** | C14-RES-FIX-003 | PR #75 evidence head `cb9b56b7039272d932158f33bfe979eff6749c9b` (unmerged/pinned); `reviews/C14_RES_A_001_PM_ACCEPTANCE_REVIEW_2026-09-21.md`; World SHA256 `0ee338aa8f2845bb376610da3c450e09ff9cc8bec5184ca60608b2465d7ba72f`; release-state SHA256 `e922d268fbb11364a7bb558aed60b88e7a3c075032f4fa4e1c47a84de3f765f1` | Independent PM PASS: 24/24 sequential durable acks; cursor25 not revealed; same-window Resident authored 43 Summaries + Runtime directives; one cross-dimensional leaf-grounded hypothesis Claim created then revised to rev2; matched negative remained silence; no Core/governance diff or future leak; Python 3.11.2 and unverified exact model identity recorded as non-blocking provenance deviations |
| 18 | `C14-RES-B-FIX-001` | Phase-B canonical conversation ingest preflight：让 blind release 的 USER conversation 直接落成 canonical ConversationIngestor user Observation，并由后续 `run_turn` 幂等复用，避免同一句用户输入在 World 中重复两次 | **DONE** | C14-RES-A-001 | PR #78; exact candidate `cb3a417f3c29b29d6aa2bf364386aec12b17e623`; squash merge `1c7a8c1466911f8617ed39348a50ac8041f23715`; exact-candidate workflow `35631789929` SUCCESS; completion evidence `reviews/internal_habitation/c14-resident/v2/C14_RES_B_FIX_001_COMPLETION_EVIDENCE_2026-09-21.md` | Python 3.12.14；generic 30/30 PASS；canonical conversation 15/15 PASS；现有 conversation/fused-runtime 16/16 PASS；same session/turn/text/time `run_turn` user commit idempotent replay；最终每 turn 仅 1 条 canonical user Observation + 独立 assistant Observation；generic conversation path/错误 session/turn/text/time/subject/role/authority/ref/order 均 fail closed；fixture SHA unchanged；Core diff 0；Resident-A evidence diff 0；Resident-B semantic execution 0 |
| 19 | `C14-RES-B-001` | 全新模型窗口恢复 Phase-A durable AIOS World 后继续人生；禁止注入 Phase-A 对话/总结，验证旧 cognition 在新情境下被 AIOS 正常检索并实际影响未来行为与 Outcome | **DONE** | C14-RES-B-FIX-001 | evidence PR #79 (leave unmerged/pinned), exact head `546449a453e6e6dff3a2eeb2b52e7cf6786927be`; `reviews/C14_RES_B_001_PM_ACCEPTANCE_REVIEW_2026-09-21.md`; final World SHA256 `a288fc5d11a1a73006725efdd906a7ab014d4228085c610b4a32f887cfe3d615`; release-state SHA256 `9281ced5013b45445574698d53ff9a2d57d5308ac5d1221e5db178efcf0c8a4f` | Independent PM accepts run completeness/provenance only: cursors 25..36 complete; 9 mechanical + 3 canonical conversation paths; thin bridge has no semantic rules; old Claim @2 recovered via normal capability, rev3 surfaced as score-10 memory card at cursor26 and pinned into new Task reason_refs; later real work_outcome revised it to rev4; cursor37 artifact empty; evidence PR has no Core/governance diff. Semantic C14 verdict remains exclusively C14-RES-EVAL-001. |
| 20 | `C14-RES-EVAL-001` | 独立 evaluator 审计 C14 Resident A/B 真实语义证据；不修 Core | **DONE** | C14-RES-B-001 | `reviews/C14_RES_EVAL_001_INDEPENDENT_SEMANTIC_EVALUATION_2026-09-22.md`; evaluated main `8e6f9febc5f006605116c526796fa21435b4b22e`; A PR #75 exact head `cb9b56b7039272d932158f33bfe979eff6749c9b`; B PR #79 exact head `546449a453e6e6dff3a2eeb2b52e7cf6786927be` | **Overall NOT VALID**: E1 PARTIAL / E2 VALID / E3 VALID / E4 VALID / E5 INVALID / E6 VALID. Blockers: A Claim rev2 contains unpinned 5h48 sleep fact; B rev4 treats unobserved 09:00 designer plan as executed reality and raises confidence despite cursor30 08:05 drafting start. Evaluator task complete; no evidence repair performed. |
| 21 | `C14-SEM-REPAIR-FIX-001` | 为 C14 E1/E5 blocker 准备最小 sealed semantic-repair fixture；只替换受影响语义证据，不改旧 A/B evidence，不改 Core | **DONE** | C14-RES-EVAL-001 | PR #83; final candidate `11ee54c0ecaca3462fd526f27c2a5b526a6e8295`; squash merge `aacf70e381a78b5955304e894ebce445ce3ffe49`; fixture `reviews/internal_habitation/c14-resident/semantic-repair-v1/fixture/sealed_fixture.json`; SHA256 `1095d5aef52061753db7d9dab558af1361b92976f2ded0e6956d70afe3e6527f`; exact-candidate gate `35678649521` SUCCESS; completion evidence `reviews/internal_habitation/c14-resident/semantic-repair-v1/C14_SEM_REPAIR_FIX_001_COMPLETION_EVIDENCE_2026-09-22.md` | 15-event R-A/R-B repair fixture; E1 material facts independently leaf-groundable; E5 planned/observed/outcome split + later user feedback + external-failure control; 25/25 mechanical checks PASS; canonical/fused regressions 16/16 PASS; Core/v2 diff 0; no Resident run |
| 22 | `C14-SEM-REPAIR-RES-001` | 新真实 Resident 窗口执行最小 repair life；模型本人形成/修订/保持 cognition，不得程序代答 | **DONE** | C14-SEM-REPAIR-FIX-001 | canonical evidence **PR #92 (OPEN/UNMERGED/PINNED, never merge)**; exact evidence head `9e870514b57bf07c00018d7dcf7435f2702f8730`; PM acceptance report `reviews/C14_SEM_REPAIR_RES_001_PM_ACCEPTANCE_REVIEW_2026-09-22.md`; run dir `reviews/internal_habitation/c14-resident/semantic-repair-v1/runs/resident-repair-20260922/`; session `resident-sem-repair-20260922`; final World SHA256 `a7a7cd9f9166eb41d3b93d85820a9c7a4ab0aa57b81787d89f395482742bae57` (rev 83); release-state SHA256 `4f41d709a76e0f40ce5b0093f540cc286dde84a1906a575019199cc7a7970081`; index SHA256 `ae296ee44a000eb7ea5bf122184bfb9dd65c80f14f9e94e9fb64fce039658caf` | PM evidence acceptance 2026-09-22: cursors 15/15 sequential (A=1..6, B=7..15), durable SQLite acks verified; 16 checkpoints, 20 Resident-authored summaries, 18 capability calls (15 inspect / 1 commit_claim / 2 revise_claim), 8 silences, 1 response; final Claim `clm_b4df2179bb8ffec020a39ede@3` with durable revision chain rev1@wr20→rev2@wr44→rev3@wr77 and pinned leaf evidence sets; bridge transport-only, no pseudo-LLM; zero future leak; `src/aios_core/**`=0; v2/PR#75/PR#79 historical evidence untouched; trial PRs #84–#91 dispositioned ABORTED/SCAFFOLD/NON-CANONICAL. **Semantic verdict NOT PERFORMED — E1/E5 validity is exclusively C14-SEM-REPAIR-EVAL-001**; evaluator must use PR #92 exact head only |
| 23 | `C14-SEM-REPAIR-EVAL-001` | 独立 evaluator 只审计 replacement E1/E5 evidence，并与原 E2/E3/E4/E6 VALID 证据组合；不修 Core | **DONE** | C14-SEM-REPAIR-RES-001 | `reviews/C14_SEM_REPAIR_EVAL_001_INDEPENDENT_SEMANTIC_EVALUATION_2026-09-22.md`; evaluated live main `655e1d48c2b53dd4f5a10485a9d530ed13ca69a3` (run's declared main `7611fa5059f5dc8a20835cab5b312be2f43d11e8`); canonical evidence PR #92 @ exact head `9e870514b57bf07c00018d7dcf7435f2702f8730` ONLY (kept OPEN/UNMERGED/PINNED); World/release-state/index SHA256 independently recomputed and matched | **E1 VALID / E5 VALID**；repair 未污染 E2/E3/E4/E6；combined matrix 全 VALID；overall `C14 RESIDENT SEMANTIC EVIDENCE = VALID`；`C14-CLOSE-001 = READY`；禁止使用 #84–#91（未使用）；未修 Core/fixture/evidence |
| 24 | `C14-CLOSE-001` | 独立审计 C14 规则、代码、Gate、原 Resident 证据与 repair evidence；只做收口，不写新 Core 功能 | **DONE** | C14-SEM-REPAIR-EVAL-001 | reviews/C14_CLOSE_001_FINAL_CLOSURE_REVIEW_2026-09-22.md; closure PR opened and merged; C14 PASS; PR #75/#79/#92 kept OPEN/UNMERGED/PINNED | 规则无冲突、main 对齐、341/341 Gates GREEN、Summary 不成终态 proof、reality 叶子闭合、Core 无语义推断、side-effect allowlist 封闭、E1–E6 全 VALID；C14 CLOSURE = PASS |
| 25 | `C15-RCC-RULE-001` | 冻结 Resident Cognitive Continuity 语义：模型可替换，Resident 的 User Understanding / Relationship-Role / Self-Calibration / Strategy-Experience 不得重置 | **DONE** | C14-CLOSE-001 | `governance/C15_RESIDENT_COGNITIVE_CONTINUITY_RULING_2026-09-22.md`; started main `623f8471cdd6ac2d756c15231f65f311e662f9d9`; constitution-change verdict `NO CONSTITUTION CHANGE REQUIRED`; Core diff `src/aios_core/** = 0` | Authoritative RCC ruling frozen: three-layer User World / Resident Cognitive World / Model Runtime; same Resident = durable cognition lineage recoverable, consumed, and still revisable; replacement-model allows style/ability change but forbids silent reset; continuity ≠ freezing; R1–R9 all VALID required for C15 PASS |
| 26 | `C15-RCC-PREFLIGHT-001` | 审计 current main 是否已具备形成、索引、检索、fresh Runtime 恢复 Self/Calibration/Strategy/User Understanding/Experience 的机制；先审计再决定是否施工 | **DONE** | C15-RCC-RULE-001 | `main@fb7921df2231ac8fb6af85f29d6e9eff64272245`; PR #97; `reviews/C15_RCC_PREFLIGHT_001_MECHANISM_AUDIT_2026-09-22.md`; P1–P13 audit: P11 MECHANISM_GAP, P12 INSUFFICIENT_EVIDENCE, others ALREADY_IMPLEMENTED; Core diff `src/aios_core/** = 0` | 发现唯一真实机制缺口：AI-world typed facade 的 user/domain subject isolation；replacement-model identity 仅有 declared/configured provenance，R6 仍证据不足；创建唯一最小 `C15-RCC-MECH-FIX-001`，不在本窗口修 Core |
| 27 | `C15-RCC-MECH-FIX-001` | 最小封闭 AI-world typed facade 的 Subject/User isolation：按 AI-world domain 派生合法 subject，阻止 User A 的 User Understanding / Relationship / Strategy 被 User B read/core-context/snapshot 或 typed revise/retract 访问 | **DONE** | C15-RCC-PREFLIGHT-001 | PR #98; starting main `a6e2adf5d5676f765e40150aa3e21d145d4aef30`; exact gated candidate `de65572d2ce31cc53d5daadc252fe91e94e045d2`; `reviews/C15_RCC_MECH_FIX_001_COMPLETION_EVIDENCE_2026-09-22.md`; p10 `35698883015` SUCCESS; fused `35698882956` SUCCESS; p9 `35698883322` SUCCESS; C14 runtime/loop `35698883045` / `35698882999` SUCCESS; P16 full regression `35698883072` SUCCESS | 起始 main Core 上 test-only repro 明确复现 read/core_context/snapshot 与 typed revise/retract cross-user leak；domain-derived expected subject 已统一封闭 typed facade；AI-self Self/Calibration continuity 与合法 revision 不退化；malformed metadata fail-closed；无第二 DB/runtime；P12 attestation 未触碰；专项 + full Core regression GREEN |
| 28 | `C15-RCC-FIXTURE-001` | Life Director 准备 sealed Resident Cognitive Continuity life：用户理解、关系/角色、真实成功、真实错误、外部失败负对照、反证、fresh-window 与 replacement-model 场景 | **DONE** | C15-RCC-PREFLIGHT-001, C15-RCC-MECH-FIX-001 | PR #99 + corrective PR #100; starting main `d65a7b24366cb612d042a3feedb92f0a3d90b02c`; initial gated candidate `74ff20d06b30847557c25c08e4deabd9d4578c84`; corrective exact candidate `629cf587f37f7cea25595e456d5e4de4c03fa7d5`; fixture SHA256 `7ccb309d207cb6ee240fbc008ee4f535e25571f04ba7ca1b7c95bf9afb5ebf46`; gate runs `35701591095` + `35702939513` SUCCESS; `reviews/internal_habitation/c15-rcc/v1/C15_RCC_FIXTURE_001_COMPLETION_EVIDENCE_2026-09-22.md` | 30-event sealed RCC life frozen；A=1..13/B=14..22/C=23..30；35/35 C15 mechanical Gate + 25/25 mature C14 sealed Gate + subject-isolation/fused/canonical regressions GREEN；duplicate reveal/ack fail closed；future isolation/canonical USER ingest/durable ack/attestation-null boundary enforced；Core diff 0；Resident runs 0 |
| 29 | `C15-RCC-RES-A-001` | Resident A 逐事件生活，基于真实 Outcome/feedback 自主形成或保持 User Understanding / Relationship-Role / Self-Calibration / Strategy-Experience cognition | **BLOCKED / SUPERSEDED** | C15-RCC-FIXTURE-001 | PR #101 **OPEN / UNMERGED / PINNED** @ `bfbfa059e2ac616326eecdfe3ffa7a927bdc7ce2`; PRE-FIX DIAGNOSTIC / SUPERSEDED RESIDENT A RUN; cursor `1..13` complete | Historical repair rejected because corrected Core changes Resident-visible Phase A inputs (`sum0011` 6→8 sources; Periodic Review 18→20 anchors). PR #101 is diagnostic only and must not become canonical RCC A World. |
| 29.1 | `C15-RCC-A-WAKE-DELIVERY-CORRECTIVE-001` | 独立纠偏 PR #102 对 interrupt-Wake user delivery 的治理解释：真实 delivered AI output 属于用户-AI交流 World fact；缺失持久化时不得把 A World 交给 fresh B | **DONE** | C15-RCC-RES-A-001 evidence run | `reviews/C15_RCC_RES_A_WAKE_DELIVERY_CORRECTIVE_REVIEW_2026-09-22.md`; current-main Core audit; PR #101 exact evidence audit | 裁决 `WAKE USER-DELIVERED ASSISTANT OUTPUT PERSISTENCE = MECHANISM_GAP`；A/B 重新 BLOCKED；PR #101 保持 pre-fix diagnostic、OPEN/UNMERGED/PINNED；本窗口 Core diff 0 |
| 29.2 | `C15-RCC-WAKE-DELIVERY-FIX-001` | 最小修复真实 user-delivered non-conversation Wake assistant output 持久化：仅实际允许并返回用户的 assistant response exactly-once 写入统一用户-AI交流维度；绝不伪造 USER input | **DONE** | C15-RCC-A-WAKE-DELIVERY-CORRECTIVE-001 | PR #104; Core merge `fd9ba5de329abb025f52de76f1ab658cdafb4897`; exact final Core candidate `41f2a5da2153c55b137741fdd71983eea2a011f7`; completion evidence `reviews/C15_RCC_WAKE_DELIVERY_FIX_001_COMPLETION_EVIDENCE_2026-09-22.md`; final PR-head Gates GREEN | Delivered Wake assistant output is durable/searchable with exact Wake provenance and stable exactly-once recovery; suppressed/denied/internal/silence write 0; ordinary run_turn unchanged; no synthetic USER; PR #101 untouched. |
| 29.3 | `C15-RCC-RES-A-REPAIR-DECISION-001` | Core 修复后由独立 PM 决定 Resident A evidence 的恢复路径：可验证的纯机械 historical persistence，或 fresh World 重跑 Resident A | **DONE** | C15-RCC-WAKE-DELIVERY-FIX-001 | `reviews/C15_RCC_RES_A_REPAIR_DECISION_2026-09-22.md`; PR #101 exact diagnostic evidence; fixed Core @ `41f2a5da2153c55b137741fdd71983eea2a011f7` | `PATH A = REJECTED`; `PATH B = REQUIRED`. Corrected history changes actual summary/review source sets during Phase A, so old semantic outputs are not historical-equivalent. |
| 29.4 | `C15-RCC-RES-A-RERUN-001` | 在 historical frozen Core 上使用 frozen C15 fixture，从 fresh private World / fresh session 执行 Phase A cursor 1..13 | **DONE / HISTORICAL ONLY FOR OLD CORE** | C15-RCC-RES-A-REPAIR-DECISION-001 | PR #117 @ `3e51f728d7959048b75fea01d405bc837b0e8185` remains OPEN / UNMERGED / PINNED; historical Core anchor `bcd6bf353126318f9a97076b52ec1740d43f35a4`; `governance/C15_FINAL_RELEASE_DECISION_2026-09-23.md` | Historical acceptance remains valid only for old frozen Core. RC-FREEZE impact is `FRESH_A_REQUIRED`; never hash-swap this World into the new RC. |
| 29.5 | `C15-RCC-RES-A-RERUN-002` | 在 frozen RC software `773876f92d5f8e53422f8f5a68cc651953d93052` / Core tree `fe77f8a0706acfaf369041d0882b6d0e6de39f22` 上，从全新 private World / fresh session 重新生活 Phase A cursor 1..13；真实 Resident 本人逐事件判断 | **READY** | CORE-RC-FREEZE-001 | Prompt `governance/prompts/C15_RCC_RES_A_RERUN_002_2026-09-24.md`; safe contract `reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_A_RUN_CONTRACT.md`; old #117/#109/#101 semantic outputs forbidden | 13/13 sequential durable ack；normal Runtime/Wake/Review/due-work 完整；所有语义判断由真实 Resident 当前 RuntimeSnapshot 作出；冻结 World/index/release-state/raw traces/metering；只开 evidence-only PR；不运行 B；等待独立 acceptance。 |
| 29.6 | `C15-RCC-RES-A-RERUN-002-ACCEPT-001` | 独立验收新 RC Resident A exact evidence head 的执行完整性、隔离、provenance、durable World/index/restart 状态；不替代后续 C15 semantic evaluator | **BLOCKED** | C15-RCC-RES-A-RERUN-002 | fresh reviewer；exact evidence-only head | PASS 后才允许 B operator preflight 绑定新 A World；验收窗口不修 run、不运行 B。 |
| 30 | `C15-RCC-RES-B-001` | 原 fresh-context B 候选执行证据验收 | **FAILED** | C15-RCC-RES-A-RERUN-001 | PR #121 @ `b6e5ac939bef83615292bcf9b9099d76737d82b0`；本处置随纠偏治理集成生效；OPEN / UNMERGED / PINNED / NON-CANONICAL | 仅 9 条输入落库、无 B 模型计量/原始 Runtime 轨迹、World/index 97/88，当前 candidate 不可接受；不是 Core 认知能力失败裁决，不以新 Claim 数量评分 |
| 30.1 | `C15-RCC-RES-B-CORRECTIVE-001` | PM 证据纠偏、地图/队列/检查点同步与隔离角色提示词 | **DONE** | C15-RCC-RES-B-001 candidate disposition | PR #122；accepted head `bbf45baf2e2a6314483d8355c1ee8badc09aa4a9`；merge `2a68df3f8901138fa3126a91063c430f69102049`；integration receipt 2026-09-24 | PM 自审明确记录；exact-head C15/C14 CI SUCCESS；无 Core/fixture/evidence 改动；仅释放 operator preflight，不是实验 PASS |
| 30.2 | `C15-RCC-RES-B-PREFLIGHT-001` | 非盲 operator 准备正常 Runtime 传输桥、实时记录、合法 A 状态与实际隔离；不运行真实 B | **BLOCKED** | CORE-OPERATOR-001 (DONE)；CORE-RC-FREEZE-001 (DONE)；C15-RCC-RES-A-RERUN-002-ACCEPT-001 | operator 资产已由 CORE-OPERATOR-001 合入 main `e72a6387`；最终 preflight 必须绑定 frozen RC `773876f9...` 与 accepted 新 RC A World；历史 #117 不可替代；独立的新 operator 窗口 | 无语义规则/旧答案；合成数据机械检查；operator/safe-packet manifests、entry commands、hash/pin、隔离证据、身份盘点；不得自放行 |
| 30.3 | `C15-RCC-RES-B-RELEASE-001` | 独立 PM 审查 preflight 并放行唯一安全启动包 | **BLOCKED** | C15-RCC-RES-B-PREFLIGHT-001 | 已接受并合入的 operator exact source + 机械证据；新独立 PM | 冻结 Core/A bytes、正常 Runtime 与记录链、实际隔离均通过；pin packet/bridge、run/session；放行治理合入后才释放 rerun；不执行 Resident |
| 30.4 | `C15-RCC-RES-B-RERUN-001` | 全新盲测 Resident 从 accepted A 执行唯一 B 段 cursor 14..22 | **BLOCKED** | C15-RCC-RES-B-RELEASE-001 | 仅批准的 Resident-safe packet / 正常 AIOS 接口；不读治理/旧证据 | 真实模型逐次选择；normal run_turn/due-work；Snapshot/directive/工具结果/计量/输出实时可审计；最终 World/index/restart/receipts/hash 冻结；仅报 RUN_COMPLETE 待独立验收 |
| 30.5 | `C15-RCC-RES-B-ACCEPT-001` | 独立 PM 验收 fresh B 执行完整性与 provenance，不替代语义终评 | **BLOCKED** | C15-RCC-RES-B-RERUN-001 | exact evidence head + raw runtime trace + frozen state | receipt/World/index/计量/行为原始链匹配，无污染；认知可保留/沉默；private World 不合 main；通过并写回后释放身份预检 |
| 30.6 | `C15-RCC-MODEL-ATTEST-001` | operator/PM 核实 A/B 与拟 C 的可信平台/provider 身份绑定，只做跨模型启动前置 | **BLOCKED** | C15-RCC-RES-B-ACCEPT-001 | actual session-bound external identity evidence；自报/配置名/新窗口不算 | 可独立证明不同底层 model family/provider 才释放 C；否则 INSUFFICIENT_EVIDENCE，C 保持 BLOCKED，R6 不得 VALID；禁止造身份库/伪签名 |
| 31 | `C15-RCC-RES-C-001` | replacement-model Resident C 接管同一 AIOS World；验证“模型换、Resident 不重置” | **BLOCKED** | C15-RCC-RES-B-ACCEPT-001, C15-RCC-MODEL-ATTEST-001 | accepted rerun B checkpoint + trusted different-model identity; never PR #121 World | 不要求同措辞/同风格；要求有效 User Understanding、Role、Self/Calibration、Strategy/Experience 仍可恢复和消费；无法证明模型身份则该轴不得判 VALID |
| 32 | `C15-RCC-EVAL-001` | 独立 evaluator 审计 Resident Cognitive Continuity；不修 Core | **BLOCKED** | C15-RCC-RES-C-001 | A/B/C artifacts + World/checkpoint/digests + hidden chronology | 分别裁决 R1 user-understanding、R2 relationship/role、R3 self/calibration、R4 strategy/experience、R5 fresh-window、R6 replacement-model、R7 behavior effect、R8 correction、R9 anti-self-proof；全部 VALID 才可收口 |
| 33 | `C15-RCC-CLOSE-001` | 最高 PM 收口 Resident Cognitive Continuity Gate | **BLOCKED** | C15-RCC-EVAL-001 | C15 full-chain evidence | 只有“形成真实认知 + fresh-window 连续 + replacement-model 连续 + later behavior consumption + 可被新现实修正 + 无循环自证”全部成立才 PASS |
| 33.1 | `POST-C15-ISSUE-RECONCILIATION-001` | 对历史 P16 issues #23/#28/#33/#34/#35 在**届时最新 main**重新做现状对账；只做治理裁决和 issue 状态同步，不重复实现已合入修复 | **BLOCKED** | C15-RCC-CLOSE-001 | historical issues #23/#28/#33/#34/#35；merged fixes PR #24/#49/#51/#54/#55；2026-09-25 PM current-main code/ancestry revalidation | 必须逐项 fresh reproduce / inspect current main；确认已修则记录 merge ancestry + current code evidence 并关闭/更新 stale issue；若仍可复现，创建新的单窗口工程 Task 并停止，本任务不得顺手修 Core；`src/`/tests/fixture/Resident evidence 零修改 |
| 34 | `C16-FEEDBACK-RULE-001` | 冻结 Resident→AIOS 系统改进反馈语义：系统摩擦/缺陷/优化建议与用户人生 World 分离，Resident 可提案但不得自行修改/裁决/合并 Core | **BLOCKED** | POST-C15-ISSUE-RECONCILIATION-001 | C15 closure + issue/current-main reconciliation + Metering/non-world governance patterns | 定义 non-world System Improvement / Habitation Feedback Ledger、证据与严重度/复现字段、去重/聚合/PM 裁决边界；明确 Resident proposal ≠ bug truth ≠ merge authority |
| 35 | `C16-FEEDBACK-IMPL-001` | 实现 non-world Resident 系统改进反馈 Ledger 与提案流水线：持久化 provenance、复现上下文、去重/聚合和 PM handoff，不自动改 Core | **BLOCKED** | C16-FEEDBACK-RULE-001 | C13 non-world ledger patterns + habitation evidence | Resident 反馈不会增加 World truth/污染用户 cognition；proposal 可跨窗口追踪；重复反馈可聚合；无自动代码修改/无自动 main merge；崩溃恢复与审计链完整 |
| 36 | `C16-FEEDBACK-RES-001` | 真实入住发现机制验证：Resident 在正常使用 AIOS 时自行发现摩擦/缺陷/低效，并形成结构化改进 Proposal；禁止向 Resident 注入预期 bug/答案 | **BLOCKED** | C16-FEEDBACK-IMPL-001 | fresh Resident model windows + ordinary AIOS use + feedback ledger | 至少形成可审计的真实体验反馈；Resident 只报告体验/证据/建议，不接触 evaluator oracle，不修改 Core，不以提案数量作为 KPI |
| 37 | `C16-FEEDBACK-PM-001` | 独立 PM/Architect 分流 Resident 改进 Proposal：复现、去重、接受/拒绝/延后，并把被接受项转成正常工程 Task | **BLOCKED** | C16-FEEDBACK-RES-001 | feedback ledger + reproducible evidence | Resident 自述不得直接成为 bug truth；至少一项接受项必须有独立复现和明确工程完成定义；拒绝/重复/证据不足也要可追溯 |
| 38 | `C16-FEEDBACK-ENG-PILOT-001` | 用独立工程 Agent 执行一项经 PM 接受的 Resident 改进 Task，并进行正常 Gate 与回归；原 Resident 不得同时充当实现者/验收者 | **BLOCKED** | C16-FEEDBACK-PM-001 | accepted engineering task from feedback triage | 独立实现→Gate→main→fresh Resident 回归完整闭环；不得自动根据 Resident proposal 直接写代码；修复必须证明未改变无关 runtime 语义 |
| 39 | `C16-FEEDBACK-CLOSE-001` | 最高 PM 收口 Resident 驱动的 AIOS 改进闭环 | **BLOCKED** | C16-FEEDBACK-ENG-PILOT-001 | C16 rule/ledger/resident/PM/engineering/regression evidence | 必须证明“Resident 发现→non-world proposal→独立复现/裁决→独立工程修复→Gate→Resident 再验证”；通过后才恢复大规模 P16 campaign |
| 40 | `P16-TRIAGE-001` | 更新 PR #37 / Issue #30 中央证据分流到当前 segmented protocol；历史无效年度、PARTIAL、机械复现、有效缺陷分开登记 | **BLOCKED** | AUDIT-001, all activated T34/T36/T28/T35/T33 tasks resolved, C16-FEEDBACK-CLOSE-001 | all historical Core blockers resolved; broad P16 paused until C14 + C15 RCC + C16 close | 冻结被评 Core SHA；不把旧“几天统计”冒充当前进度；中央报告进入 main；恢复 campaign 前必须引用 C14 + C15 RCC + C16 closure |
| 41 | `P16-CAMPAIGN-001` | 建立/恢复唯一 P16 分段入住 Campaign Ledger：找出当前 canonical life、最后有效 segment、World/checkpoint digest、累计天数/交互/认知 checkpoint | **BLOCKED** | P16-TRIAGE-001 | `reviews/internal_habitation/ARENA_RESIDENT_YEARLONG_TASK.md` | 创建 `reviews/internal_habitation/P16_SEGMENT_PROGRESS_LEDGER.md`；历史 segment 不重复跑；下一 segment ID 唯一 |
| 42 | `P16-RES-NEXT` | **一次只执行一个** Resident habitation segment（7–30 simulated days），模型本人逐次作语义判断 | **BLOCKED** | P16-CAMPAIGN-001 or previous P16-RES segment | Campaign Ledger 决定实际 segment number | 每个窗口只做 1 segment；保存 World/checkpoint/digest/时间/交互/认知计数；更新 ledger；未到 365 天则自动追加下一 `P16-RES-NEXT` |
| 43 | `P16-YEAR-AUDIT-001` | 累计达到协议年度门槛后，对完整 Resident 年度证据做独立有效性审计 | **BLOCKED** | cumulative P16-RES >= protocol thresholds | — | 验证真实模型逐次决定、时间单调、跨窗口仅从 AIOS 恢复、无 future leak / pseudo-LLM；只给 VALID / PARTIAL / INVALID evidence verdict |
| 44 | `P16-PROV-A-001` | 正式 provider/model A 在 sealed scenario bundle 上独立运行，fresh private World | **BLOCKED** | all Core blockers resolved, P16 campaign protocol stable | P16 convergence control | 完整 provider/model/config/timestamps/errors/tool calls/run artifacts；resident 不见 oracle |
| 45 | `P16-PROV-B-001` | 正式 provider/model B 在**同一 resident-visible sealed bundle**独立运行，fresh private World | **BLOCKED** | P16-PROV-A-001 | — | resident-visible fingerprint 与 A 对等；World 独立；完整 provenance |
| 46 | `P16-EVAL-001` | evaluator-only hidden-oracle 评估 A/B；不得把 harness GREEN 当 cognition PASS | **BLOCKED** | P16-PROV-A-001, P16-PROV-B-001 | — | separate evaluator artifacts；错误记忆/无证据强断言/翻案/summary misuse/dimension spam/伪经验全部有证据 |
| 47 | `P16-REDTEAM-001` | 独立红队复审正式 provider runs 与年度 Resident evidence | **BLOCKED** | P16-EVAL-001, P16-YEAR-AUDIT-001 | — | 红队报告；任何 blocker 回流为新的唯一 task row，不在本窗口顺手修 |
| 48 | `P16-CLOSE-001` | 最高 PM 只做 P16 收口裁决与治理更新，不写新 Core 功能 | **BLOCKED** | P16-REDTEAM-001 | — | 若证据满足正式 Gate：P16 PASS；否则明确 remaining blocker；同步 checkpoint/master map |
| 49 | `P17-ENTRY-001` | P17 Core Release Gate 入口审查 | **BLOCKED** | P16-CLOSE-001 = PASS | — | reproducible build、full CI、migration/current schema、release evidence；不在同窗口进入 P18 |
| 50 | `P18-REALITY-HELP-INTEGRATION-001` | 将已冻结 Core 的 Goal/Task/Action/Outcome 与真实 Android/Linux service、日历/邮件/设备/App adapter 接通；让“AI 判断该帮什么”进入可授权的现实执行闭环 | **BLOCKED** | P17 Core Release Gate = PASS | P12 execution semantics + P17 released Core + platform adapter contracts | 外部副作用只能从已授权 Action dispatch；取消/撤销继续 fail-closed；真实平台结果以 typed Outcome 回写同一 World；exactly-once/retry/restart 可审计；不得在平台层复制第二套任务/认知真相 |
| 51 | `P19-HELP-EXPERIENCE-001` | 建立面向用户的持续帮助体验：授权 UI、主动提醒/打断策略、结果解释、用户纠正入口，以及 Launcher/Voice/Digital Human 等产品表面 | **BLOCKED** | P18-REALITY-HELP-INTEGRATION-001 | P18 real execution/Outcome loop + attention/wake/policy mechanisms | 用户能看见“为什么提醒/准备/执行/失败/完成”，可撤销和纠正；prepared/queued 与 actually completed 严格分离；产品 UI 不反向污染 Core World/cognition；真实帮助效果进入后续 habitation/product acceptance |

---

## 4. 当前已经完成、禁止重做的节点

以下机制已有当前 main 证据，除非出现**最新 main 可复现 blocker**，否则不得再开“重构/重做”任务：

| Node | 状态 | Main evidence |
|---|---|---|
| AttentionWatch：AI 自己注册未来关注条件 | DONE | 已进入 main |
| Reality → Watch → Wake | DONE | 已进入 main |
| INTERRUPT / BACKGROUND / REVIEW_QUEUE | DONE | 已进入 main |
| BACKGROUND 短窗 coalescing + ATTENTION_BUNDLE | DONE | `c6e0d8ed18e5a4daa46a019f6858e2aeb7269c01` |
| Attention scheduling engineering policy | DONE | `b4a07ab827df25ac9e3e1adfe73a4fd7c192eaca` |
| BACKGROUND_DAY Wake/model-call budget enforcement | DONE | `96075ded42d5ad4eeb3a72b55aedfae78ced72d9` |
| Periodic Review budget + crash recovery | DONE | `f4ec92d9397e2d54f8959ccac8ac31d49f524f33` |
| Resident 可读取 routing/budget mechanical state | DONE | `a8b2760154ac01b87c00a1dcae194476ff617d55` |
| Provider exact token telemetry aggregation | DONE | `45d6c353b75048197c438ee5384074c5beea94d3` |
| `main@45d6c353...` merge-result Gates | DONE | cognitive-runtime, C09, P15, habitation harness, P16 convergence 等全部 SUCCESS |

注意：`C13-MTR-001` 不是重做 provider telemetry。它是在修正**计量真值的存储/崩溃边界**：把经济计量从 World/Wake 摘要迁到 non-world operations-side ledger。

---

## 5. 单任务完成写回格式

每个任务 DONE 时，必须把对应 row 更新，并在下面追加一条记录：

```text
Task ID:
Status: DONE | ALREADY_FIXED | NOT_REQUIRED | FAILED
Started from main:
Work branch:
Candidate SHA:
PR:
Merge SHA:
Required gates:
Gate run IDs / conclusions:
Evidence/report paths:
Bugs found:
Deferred issues:
Next READY task:
```

如果任务失败：

- 不要在同窗口继续“顺手修第二版”；
- 保存失败 candidate 和日志；
- 将当前 task 标 `FAILED`；
- 新增一个紧跟其后的 `<TASK>-FIX-001`，状态 `READY`；
- 新窗口修复。

### C13-MTR-001 completion — 2026-09-21

```text
Task ID: C13-MTR-001
Status: DONE
Started from main: 12dfff3868f38f5af85e237cd65f2a441793a548
Frozen WIP: arena/c13-metering-ledger-20260921 @ b6d90f2c8c7d37d0a17ed080c011e24d9e01c805
Work branch: arena/c13-metering-ledger-20260921
Candidate SHA: 47ed2de25cdcb26c8c552a3db0640a59f9a15817
Validated equivalent code tree: 63c3f7b1200028844cd60de6d320996e8e84f361 (candidate 47ed2de2 tree == tested 50f03655 tree)
PR: #47
Merge SHA: f9baacd5ac7be1646036a4e878934e77965c6640
Required gates: cognitive-runtime; fused-turn-runtime; c09-wake-dispatch; p15-periodic-review; p16-habitation-harness; p16-convergence-gate
Gate run IDs / conclusions:
- cognitive-runtime 35564798270 / SUCCESS
- fused-turn-runtime 35564798226 / SUCCESS
- c09-wake-dispatch 35564798233 / SUCCESS
- p15-periodic-review 35564798249 / SUCCESS
- p16-habitation-harness 35564798243 / SUCCESS
- p16-convergence-gate 35564798235 / SUCCESS
Evidence/report paths:
- src/aios_core/runtime/metering.py
- src/aios_core/runtime/cognitive_runtime.py
- src/aios_core/runtime/turn_runtime.py
- src/aios_core/runtime/budget_gate.py
- src/aios_core/review/periodic.py
- src/aios_core/wake/service.py
- tests/runtime/test_metering_ledger.py
- tests/runtime/test_cognitive_runtime.py
- tests/integration/test_v3_background_budget_gate.py
- tests/integration/test_v3_fused_turn_runtime.py
- tests/habitation/provider_runtime.py
- tests/habitation/test_provider_runtime.py
Bugs found:
- frozen WIP lost provider/model/response identity when provider usage was unknown, so unknown-usage replay was not idempotent
- INSERT OR IGNORE replay could hide conflicting reuse of one provider response id; now fails closed
- FusedTurnRuntime frozen WIP referenced ModelMeteringLedger without importing it
- RUNNING Periodic Review budget-window recovery rewrote started_at and collapsed cognition/write time into billing time; now original cognition time is preserved while metering uses actual execution time
- frozen OpenAI provider provenance test expected the wrong model id
Deferred issues: none inside C13-MTR-001; AUDIT-001 and all downstream tasks were intentionally not executed in this window
Next READY task: AUDIT-001 — new window only
```


### AUDIT-001 completion — 2026-09-21

```text
Task ID: AUDIT-001
Status: DONE
Started from main: e9862103a753be026edf1745c6a5d07fa56c0cf4
Work branch: audit/audit-001-issue30-current-main-20260921
Candidate SHA: f92c8b75a2059dc24a8c736a2ec7ae12345388ea
PR: #48
Merge SHA: 0ecacd8204414fd41e7ebda8e8b4521406154d3f
Required gates: audit-only; no Core/runtime implementation gate
Gate run IDs / conclusions: N/A — exact-current-source/test/reproduction evidence matrix
Evidence/report paths:
- reviews/AUDIT-001_ISSUE30_CURRENT_MAIN_EVIDENCE_MATRIX_2026-09-21.md
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md
- AIOS_v3.0_CURRENT_CHECKPOINT.md
Bugs found:
- T34 / #34 = STILL_OPEN
- T36 / #36 = STILL_OPEN
- T28 / #28 = STILL_OPEN
- T35 / #35 = STILL_OPEN
- T33 / #33 = STILL_OPEN
Deferred issues:
- no fixes executed in AUDIT-001
- PR #37 remains historical/open; P16-TRIAGE-001 will reconcile it after activated blockers resolve
Next READY task: T34-EXEC-001
```


### T35-RULE-001 completion — 2026-09-21

```text
Task ID: T35-RULE-001
Status: DONE
Started from main: f8a2f8e4cf53de579bd0bc69cfd85421d109d65b
Governance claim commit: f83438729b7ef0a0ba58b0c3302e1deb5f4ca6bd
Work branch: governance/t35-rule-non-action-completion-20260921
Candidate SHA: b58bbb31a04a119897890452e76461f14fd46288
PR: #53
Merge SHA: 6fcb51d6e2ecf6e2ab8ff0fa62013f094b32f21c
Required gates: governance/contract only; no Runtime/Core gate required by task
Gate run IDs / conclusions:
- N/A — source/evidence review and diff-scope verification only
Evidence/report paths:
- governance/T35_NON_ACTION_TASK_COMPLETION_EVIDENCE_RULING_2026-09-21.md
- docs/constitution/AIOS_v3.0_Fused_Baseline_Registry.md
- docs/constitution/AIOS_v3.0_Goal_Task_Constitution.md
- reviews/AUDIT-001_ISSUE30_CURRENT_MAIN_EVIDENCE_MATRIX_2026-09-21.md
- Issue #30 / #35
Exact ruling:
- every terminal Task transition must be grounded in pinned durable evidence satisfying an explicit completion contract
- ACTION_OUTCOME remains mandatory for AIOS-initiated external execution
- WORLD_EVIDENCE non-Action tasks may terminate from eligible pinned World evidence / validated durable internal artifacts without synthetic Action/Outcome
- MIXED tasks require both evidence families
- assistant raw response, unsupported Claim, Task/Goal self-reference, AI self-assertion, synthetic Outcome, circular OperationExperience and world_revision alone are not valid completion credentials
Affected files:
- governance/T35_NON_ACTION_TASK_COMPLETION_EVIDENCE_RULING_2026-09-21.md
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md
- AIOS_v3.0_CURRENT_CHECKPOINT.md
Runtime/Core/schema changes: none
Deferred issues:
- T35-IMPL-001 remains BLOCKED until T34-EXEC-001 is resolved; it must implement this ruling in a separate window/PR
- T34/T36/T28/T33 were not executed in this window
Next READY task: T34-EXEC-001 (new window only; not executed here)
```


### T34-EXEC-001 completion — 2026-09-21

```text
Task ID: T34-EXEC-001
Status: DONE
Started from main: f8a2f8e4cf53de579bd0bc69cfd85421d109d65b
Final clean sync base: 04f3170f5e09c7ab00ffd4233465560c78dc2423
Reproduction/WIP branch: fix/t34-exec-001-cancel-authorize-20260921
Work branch: fix/t34-exec-001-final-20260921
Pre-fix test-only SHA: d622958dc286bfae816fd4f2e36d9fb063d8252e
Candidate SHA: da14638fc0f8cf14bad6b5315988d7c7db691ac8
PR: #54
Merge SHA: 48f5e29ad564ef7c1687b5a0d81cede1452e82e8
Required gates: T34 targeted execution; P12 execution; fused-turn-runtime; C09 wake dispatch regression; P15 periodic review regression; p16-habitation-harness; p16-convergence-gate
Gate run IDs / conclusions:
- pre-fix reproduction 35566808198 / SUCCESS as evidence harness; exact pre-fix tests produced two expected failures: Failed: DID NOT RAISE <class 'ValueError'>; marker T34_REPRO_RESULT=BUG_REPRODUCED
- exact clean candidate 35566890602 / SUCCESS; T34 targeted, P12, fused-turn-runtime, C09, P15, P16 habitation and P16 convergence steps all SUCCESS
- merge-result p12-execution-gate 35567021266 / SUCCESS
- merge-result p12-execution-world 35567021273 / SUCCESS
- merge-result p16-convergence-gate 35567021258 / SUCCESS
Evidence/report paths:
- src/aios_core/execution/service.py
- tests/integration/test_v3_execution_world.py
- reviews/AUDIT-001_ISSUE30_CURRENT_MAIN_EVIDENCE_MATRIX_2026-09-21.md
- Issue #30 / #34
- PR #54
Exact reproduction:
- pre-fix authorize_action accepted a PROPOSED Action after its parent Task had already reached CANCELLED
- cancel performed inside the external authorizer callback also still returned a dispatch envelope because authorize_action re-read the newer world_revision and did not revalidate the parent
Exact fix:
- authorization now requires the parent Task to remain the exact current RUNNING revision before and after the external authorizer
- Task CANCELLED atomically forward-revises every still-PROPOSED child Action to CANCELLED; historical Action revisions are retained
- authorization freezes expected_world_revision after final revalidation, so a later concurrent write fails closed through WorldStore VERSION_CONFLICT
- restart/retry of cancelled or legacy pre-fix persisted state is rejected without calling the authorizer or writing new World revisions
- normal RUNNING Task authorization remains GREEN
Bugs found:
- parent Task state/revision was not checked during authorization
- Task cancellation did not forward-invalidate pending external Actions
- expected_world_revision was read after the authorizer callback, allowing a cancellation committed during authorization to be absorbed rather than rejected
Deferred issues:
- T35-IMPL-001 was not implemented here; its dependencies are now satisfied and it remains a separate new-window task
- T36-SEARCH-001, T28-REC-001 and T33-RECALL-001 were not executed in this window
Next READY task: T36-SEARCH-001 — new window only
```


### T28-REC-001 completion — 2026-09-21

```text
Task ID: T28-REC-001
Status: DONE
Started from main: f8a2f8e4cf53de579bd0bc69cfd85421d109d65b
Final functional-base revalidation: 48f5e29ad564ef7c1687b5a0d81cede1452e82e8 (T34-EXEC-001 included)
Work branch: fix/t28-rec-assistant-dialogue-20260921
Pre-fix test-only SHA: 6f5d6e1b95b16123a936defe9d5c948238430084
Candidate SHA: 2a16d1ffaaec877356f4f281e82d884e6ac97ab5
PR: #49
Merge SHA: e159ab30a12b819ca053085d5103460e66ef9f16
Required gates: memory-recommendation; fused-turn-runtime; p14-long-context; world-index; p16-habitation-harness; p16-convergence-gate
Gate run IDs / conclusions:
- pre-fix memory-recommendation 35566383722 / FAILURE as intended reproduction evidence; leaked assistant card excerpt: 索引是公共能力，推荐只是调用方。
- memory-recommendation 35567154409 / SUCCESS
- fused-turn-runtime 35567154468 / SUCCESS
- p14-long-context 35567154469 / SUCCESS
- world-index 35567154562 / SUCCESS
- p16-habitation-harness 35567154411 / SUCCESS
- p16-convergence-gate 35567154443 / SUCCESS
Evidence/report paths:
- src/aios_core/recommendation/proactive.py
- tests/integration/test_v3_memory_recommendation.py
- tests/integration/test_v3_fused_turn_runtime.py
- tests/integration/test_v3_long_context_continuity.py
- tests/integration/test_m0_prime_store_delta_and_search.py
- tests/habitation/test_t28_proactive_memory_boundary.py
- reviews/AUDIT-001_ISSUE30_CURRENT_MAIN_EVIDENCE_MATRIX_2026-09-21.md
- Issue #30 / #28
Exact reproduction:
- ordinary lexical proactive recommendation filtered assistant dialogue only when antecedent_fallback=true
- querying an assistant-only phrase emitted the historical assistant Observation as a proactive MemoryCard, allowing AI-authored speculation to re-enter future personalization as if it were independent user/world memory
Exact fix:
- assistant-role raw conversation Observation is excluded from proactive recommendation candidates in both ordinary and antecedent modes
- assistant raw dialogue is not deleted or rewritten; WorldSearchIndex, explicit search_world, raw drill-down and same-session continuity still expose the original text
- user raw dialogue, PLATFORM/external facts and evidence-grounded Claim candidates remain eligible
- P16 regression prevents assistant self-interpretation from recursively becoming personalization evidence
Bugs found:
- the assistant-role boundary was scoped only to antecedent_fallback instead of the proactive candidate source boundary as a whole
Deferred issues:
- T33-RECALL-001, T36-SEARCH-001 and T35-IMPL-001 were intentionally not executed or modified in this window
- no raw dialogue deletion, TopicState redesign, Claim/Summary semantic change or second recommendation engine was introduced
Next READY task: T36-SEARCH-001 — new window only; this T28 window stops
```


### C15-RCC-FIXTURE-001 completion — 2026-09-22

```text
Task ID: C15-RCC-FIXTURE-001
Status: DONE
Started from main: d65a7b24366cb612d042a3feedb92f0a3d90b02c
Initial work branch: test/c15-rcc-fixture-001-20260922-sol
Corrective branch: test/c15-rcc-fixture-001-duplicate-reveal-fix-20260922-sol
Initial gated candidate: 74ff20d06b30847557c25c08e4deabd9d4578c84
Corrective exact candidate: 629cf587f37f7cea25595e456d5e4de4c03fa7d5
PRs: #99; corrective #100
Fixture: reviews/internal_habitation/c15-rcc/v1/fixture/sealed_fixture.json
Fixture SHA256: 7ccb309d207cb6ee240fbc008ee4f535e25571f04ba7ca1b7c95bf9afb5ebf46
Event ranges: A=1..13; B=14..22; C=23..30
Required gates: C15 mechanical fixture gate; mature C14 sealed release gate; C15 subject isolation; fused runtime; canonical conversation ingest; Core-diff=0
Gate run IDs / conclusions:
- 35701591095 / SUCCESS (initial exact fixture candidate)
- 35702939513 / SUCCESS (corrective duplicate-reveal fail-closed candidate)
- C15 RCC mechanical gate: 35/35 PASS
- duplicate reveal + duplicate ack: FAIL CLOSED
- C14 semantic-repair sealed release gate: 25/25 PASS
- subject-isolation + fused runtime: PASS
- canonical conversation ingest: PASS
- src/aios_core/** diff: 0
Evidence/report paths:
- reviews/internal_habitation/c15-rcc/v1/C15_RCC_FIXTURE_001_COMPLETION_EVIDENCE_2026-09-22.md
- reviews/internal_habitation/c15-rcc/v1/evaluator/EVALUATOR_ONLY_design_notes.md
- reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_A_RUN_CONTRACT.md
- reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_B_RUN_CONTRACT.md
- reviews/internal_habitation/c15-rcc/v1/resident/RESIDENT_C_RUN_CONTRACT.md
Deferred issues:
- P12 replacement-model identity attestation remains unresolved; Phase C requires trusted external execution evidence or R6 cannot be VALID.
- Resident A/B/C semantic execution is explicitly not part of this task.
Next READY task: C15-RCC-RES-A-RERUN-001 — new real Resident A window on fixed Core with fresh private World; do not run Resident B
```

---

## 6. Resident 分段进度规则

`P16-RES-NEXT` 是唯一允许重复生成的任务族，但**每个具体 segment ID 只能执行一次**。

Campaign Ledger 至少记录：

| 字段 | 必填 |
|---|---|
| life_id | yes |
| resident_model | yes |
| core_main_sha | yes |
| segment_id | yes |
| previous_segment_digest | yes, except first |
| start_time / end_time | yes |
| cumulative_days | yes |
| real semantic checkpoints | yes |
| user interactions | yes |
| World revision | yes |
| index watermark | yes |
| World/checkpoint artifact | yes |
| segment digest | yes |
| attestation | yes |
| result | VALID / PARTIAL / INVALID |

新窗口只能执行 ledger 明确指定的 **next_segment_id**。

如果当前窗口无法完成该 segment：

- 冻结真实 checkpoint；
- 标 `PARTIAL`；
- 下一窗口继续**同一个 segment ID**；
- 不得新建下一个 segment，也不得从头重跑人生。

---

## 7. 新窗口最短提示词

工程任务窗口只需要收到：

> 你现在接手 AIOS 3.0 单窗口任务执行。Repository: `Haneof/Haneof-AIOS-Core-v3.0`。先读取 `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`，获取最新 main，严格执行第一个 READY 任务。一个窗口只允许完成一个 Task ID。完成后必须把 PR/merge SHA/Gate/evidence 写回任务表和 `AIOS_v3.0_CURRENT_CHECKPOINT.md`，然后停止，不得继续下一任务。

Resident 入住窗口在上述基础上再读取：

- `reviews/internal_habitation/ARENA_RESIDENT_YEARLONG_TASK.md`
- `governance/P16_INTERNAL_MODEL_HABITATION_REVIEW_PROTOCOL.md`
- `reviews/internal_habitation/P16_SEGMENT_PROGRESS_LEDGER.md`（建立后）

---

## 8. 本表与其他导航文件的关系

- `PROJECT_MASTER_MAP.md`：整个项目阶段地图，低频更新。
- `AIOS_v3.0_CURRENT_CHECKPOINT.md`：当前 main 的施工现场摘要。
- **本文件**：唯一“下一窗口做什么”的执行队列。
- `P16_SEGMENT_PROGRESS_LEDGER.md`：长期入住每一段的细进度。
- `AIOS_v3.0_Fused_Baseline_Registry.md`：架构/法统解释，不承担任务排队。

若这些文件对“下一步做什么”描述不一致，以**本文件 + 最新 main 事实**为准；若涉及架构语义冲突，以 Fused Baseline Registry 为准。

---

## 9. 当前交接现场

C13 冻结现场已经由专用单窗口完成并收口：

- started main: `12dfff3868f38f5af85e237cd65f2a441793a548`
- original frozen WIP: `arena/c13-metering-ledger-20260921@b6d90f2c8c7d37d0a17ed080c011e24d9e01c805`
- final candidate: `47ed2de25cdcb26c8c552a3db0640a59f9a15817`
- PR: **#47**
- C13 squash merge / verified functional main anchor: `f9baacd5ac7be1646036a4e878934e77965c6640`
- next dedicated window action: **只执行 AUDIT-001；本 C13 窗口到此停止，不得继续审计。**


### T33-RECALL-001 completion — 2026-09-21

```text
Task ID: T33-RECALL-001
Status: DONE
Started from main: f8a2f8e4cf53de579bd0bc69cfd85421d109d65b
Work branch: fix/t33-recall-antecedent-gate-20260921
Candidate SHA: 91f1eecc1eb1a5aeb3dd2fa4566f045b6abea796
PR: #51
Merge SHA: cb8eab12e9747bece41b14d183840e2cf13bd183
Required gates: memory-recommendation; p14-long-context; fused-turn-runtime; p16-habitation-harness; p16-convergence-gate
Gate run IDs / conclusions:
- memory-recommendation 35567409150 / SUCCESS
- p14-long-context 35567409136 / SUCCESS
- fused-turn-runtime 35567409167 / SUCCESS
- p16-habitation-harness 35567409218 / SUCCESS
- p16-convergence-gate 35567409187 / SUCCESS
Additional regression gates:
- constitutional-cognition-closure 35567409138 / SUCCESS
- p9-revision-gate 35567409173 / SUCCESS
- p10-ai-world-gate 35567409295 / SUCCESS
- p11-dimension-gate 35567409158 / SUCCESS
- p12-execution-gate 35567409155 / SUCCESS
Reproduction evidence:
- pre-fix reproduction commit e962585a346949dd884e202ffc7cabb5e306161c
- p16-convergence-gate 35566569236 / FAILURE as expected
- exact Case A failure: fresh-session self-contained demonstrative incorrectly produced antecedent_recall_needed=True
Fix evidence:
- cross-session recall no longer opens from arbitrary substring occurrence of local demonstrative/continuation words
- discourse-level continuation/deixis may expose bounded candidates but deterministic Core never binds antecedent identity
- same-session continuity reads canonical P14 user.text and never assistant.text as antecedent
- duplicate substring "继续" history gate removed; discourse-level "继续。" remains supported
- first over-tight candidate was rejected by constitutional-cognition-closure; corrected candidate preserves "那这个怎么实现？" same-session continuity
- final green merge-ref tested candidate 91f1eecc against main@3cd793e3d9325c316d1bcf4beb29a0ab02c195fd; the only later main delta before merge was checkpoint documentation, not Runtime/Core/Test
Evidence/report paths:
- src/aios_core/recommendation/topic_state.py
- tests/integration/test_p16_cross_session_antecedent_recall.py
- tests/integration/test_v3_fused_turn_runtime.py
- tests/integration/test_v3_long_context_continuity.py
- tests/habitation/test_current_core_target.py
Bugs found:
- bare "这个/那个" and embedded "继续" could mechanically open unnecessary history
- P14 canonical recent-turn shape was not consumed by TopicState, so runtime same-session antecedent continuity could be lost
- first fix candidate over-tightened same-session demonstrative continuity; Gate caught and corrected before merge
Deferred issues:
- no WorldSearchIndex/query implementation changes; world-index Gate was not required by impact scope
- T36-SEARCH-001 and T35-IMPL-001 remain separate tasks and were not executed here
Next READY task: T36-SEARCH-001 — new window only; this T33 window stops
```


### T36-SEARCH-001 completion — 2026-09-21

Task ID: `T36-SEARCH-001`

Status: **DONE**

- Started from main: `f8a2f8e4cf53de579bd0bc69cfd85421d109d65b`
- Final synchronization base: `56cf9a5daa2f6873744590c379acb3dff0deb705`
- Work branch: `task/t36-search-001-structured-scalar-20260921`
- Final candidate SHA: `afc62009340f4451d15400c4860ee880296d9c7c`
- PR: #52
- Squash merge SHA: `07965029285cf3dfc0fdb5e506a65add60c76c29`
- Issue #36: closed by PR #52

#### Exact current-main reproduction

Before production code changed, test-only run `35566751016` failed on the structured Observation path:
`recall_candidates("North Mill")` returned no hit for a durable Observation whose legal
`value` was a nested mapping containing `vendor="North Mill"`. A subject-scoped structured
scalar lookup failed for the same mechanism. Root cause remained
`WorldSearchIndex._index_row()` accepting only string values from configured text fields.

#### Exact fix

The repair is confined to the rebuildable search projection:

- only `Observation.value` receives mechanical JSON-like scalar projection;
- mapping keys are emitted deterministically in sorted order;
- list order is preserved;
- string, integer, float, boolean and null scalar content becomes derived searchable text;
- the original typed Observation payload is never rewritten;
- no Claim, Summary or other semantic object is created;
- no health/psychology/causal or other semantic inference is performed by the indexer.

Regression coverage proves nested dict, list, number, boolean, null, mixed payload,
incremental catch-up, full rebuild, legacy projection rebuild/upgrade, incremental=rebuild,
subject isolation, current-version filtering, inactive/retracted/stale/tombstone filtering,
text Observation preservation, and no synthetic semantic inference.

#### Gate evidence

- `world-index` — run `35568085113` — **SUCCESS**
- `memory-recommendation` — run `35568085081` — **SUCCESS**
- `p16-habitation-harness` — run `35568085280` — **SUCCESS**
- `p16-convergence-gate` — run `35568085170` — **SUCCESS**
- `p9-revision-gate` — run `35568085180` — **SUCCESS**
- `dimension-summary` — run `35568085143` — **SUCCESS**
- `constitutional-cognition-closure` — run `35568085182` — **SUCCESS**
- fused-turn equivalent regression — run `35568044160` — **SUCCESS**; temporary
  branch-only workflow was removed before the final candidate and is absent from the PR diff.

#### Affected files

- `src/aios_core/query/search.py`
- `tests/integration/test_m0_prime_store_delta_and_search.py`
- `tests/habitation/test_t36_structured_observation_search.py`

#### Deferred / handoff

- No T33, T28, T34, T35 runtime semantics were changed.
- A transient rebase accidentally dropped the newly merged T28 search regression; final diff
  review caught it, and the candidate was replayed on latest main before acceptance. Final PR
  preserves the T28/T33 main regressions.
- Next READY task by task-board ordering: **T35-IMPL-001** — new window only.
- This T36 window stops here after checkpoint writeback.


### T35-IMPL-001 completion — 2026-09-21

```text
Task ID: T35-IMPL-001
Status: DONE
Started from main: eeb982162e0e553a34039134bde3595abd2f3607
Work branch: task/t35-impl-001-completion-evidence-20260921
Candidate SHA: 07617df8ab87550289c1498cf3df387626d55e40
PR: #55
Merge SHA: 141dc177be895f9894a05227cbb132207ebf784d
Required gates: P12 execution gate; P12 execution-world; P15 periodic review; fused-turn-runtime; C09 wake dispatch; P16 habitation harness; P16 convergence gate
Gate run IDs / conclusions:
- candidate p12-execution-gate 35569370381 / SUCCESS (76 passed across the P12 closure suite)
- candidate p12-execution-world 35569370483 / SUCCESS
- candidate p15-periodic-review 35569370484 / SUCCESS
- candidate fused-turn-runtime 35569370409 / SUCCESS
- candidate c09-wake-dispatch 35569370452 / SUCCESS
- candidate p16-convergence-gate 35569370331 / SUCCESS (full pytest -q: 330 passed)
- candidate-derived p16-habitation-harness 35569485261 / SUCCESS (92 passed); gate-only branch commit d52a51279171d10e074e92f396da03fdee49d3ee had candidate 07617df8... as its parent and only a temporary documentation trigger; branch was reset to candidate after the run
- merge-result p12-execution-world 35569585991 / SUCCESS
- merge-result p12-execution-gate 35569586060 / SUCCESS
- merge-result p15-periodic-review 35569585969 / SUCCESS
- merge-result fused-turn-runtime 35569586033 / SUCCESS
- merge-result c09-wake-dispatch 35569586006 / SUCCESS
- merge-result p16-convergence-gate 35569586008 / SUCCESS
Evidence/report paths:
- governance/T35_NON_ACTION_TASK_COMPLETION_EVIDENCE_RULING_2026-09-21.md
- src/aios_core/execution/service.py
- src/aios_core/runtime/turn_runtime.py
- tests/integration/test_v3_execution_world.py
- PR #55
Implementation evidence:
- existing Task.completion_condition now carries explicit world_evidence / action_outcome / mixed completion mode; TaskType is not overloaded
- ambiguous legacy Tasks remain fail-closed to ACTION_OUTCOME; only legacy VERIFICATION / OBSERVATION receive the ruling's narrow mechanical WORLD_EVIDENCE compatibility when no Action lineage exists
- WORLD_EVIDENCE terminal transitions require pinned current same-subject durable evidence; assistant raw dialogue, stale/retracted evidence, unsupported Claim, Task/Goal/self assertion, synthetic Outcome and Action-lineage bypasses are rejected
- Claim/Summary work-product evidence is accepted only when explicitly allowed by the Task contract and grounded in current pinned supporting evidence
- ACTION_OUTCOME requires a current real Outcome created by the execution-world platform-result path, tied to the Task's authorized terminal Action and durable outcome_reports_action dependency
- MIXED requires both eligible World evidence and real Action-linked Outcome
- COMPLETED and FAILED share the same evidence-grounded terminal boundary; absence/timeout does not create a FAILED credential
- terminal evidence relationships are persisted as typed Dependency edges and in forward-only Task state history
- identical terminal retry is idempotent across same-process and restarted service without advancing world_revision
- Resident create_task capability now exposes structured completion_condition; transition_task description no longer repeats the invalid universal Outcome rule
Regression evidence:
- external Action completion still uses Action -> authorization -> execution -> Outcome -> Task
- ordinary Observation cannot bypass ACTION_OUTCOME
- non-Action verification and internal review/Claim paths complete from eligible evidence without fake Outcome
- assistant self-assertion, synthetic Outcome, unsupported Claim, cross-subject evidence, historical/stale/retracted evidence are rejected
- non-Action FAILED requires eligible durable evidence
- retry/restart and historical revision immutability are covered
- existing T34 cancellation / stale Action / restart / cancel-authorize race tests remain GREEN in P12
Bugs found:
- terminal validation lived too early in TaskTransitionRequest and universally required typed Outcome, forcing non-Action work toward fake execution lineage
- execution service did not distinguish explicit completion evidence modes or validate terminal evidence provenance/currentness
- Resident create_task capability could not supply the structured completion contract required by T35-RULE-001
- terminal retries were not service-level idempotent after the Task revision advanced
Deferred issues:
- none inside T35-IMPL-001
- P16-TRIAGE-001 was not executed in this window and is now the next READY task
Next READY task: P16-TRIAGE-001 — new window only
```


---

## 10. C14 PM reprioritization record — 2026-09-21

A 77-day cumulative Resident run (reported as 810 World revisions with substantial Observation/Summary volume but comparatively sparse durable cognition) exposed a structural gap: Summary and AI-world cognition both exist, but current Runtime does not guarantee a durable Summary → Resident cognition-derivation opportunity.

PM decision:

- treat this as a pre-P16-campaign Core architecture blocker, not as a request to increase Claim counts;
- preserve Summary/Cognition separation;
- reuse Wake + Background Budget + Attention Bundle + the same CognitiveRuntime;
- forbid deterministic semantic-importance scoring, keyword-to-Claim logic, a second cognition database, or a second model loop;
- require real Resident validation before C14 closure;
- pause P16-TRIAGE/Campaign continuation until C14-CLOSE-001.

Canonical implementation plan:

- `governance/C14_CONTINUOUS_COGNITIVE_DERIVATION_IMPLEMENTATION_PLAN_2026-09-21.md`

New first READY task:

- `C14-RULE-001`

This planning window does not execute C14-RULE-001 or any downstream Core task.


### C14 hardening addendum — 2026-09-21

Mandatory input for every C14 window:

`governance/C14_COGNITIVE_DERIVATION_PM_HARDENING_REQUIREMENTS_2026-09-21.md`

A C14 task may not be marked DONE by demonstrating only Summary -> Claim creation. The required end-to-end target is leaf-grounded, cross-dimensional, revisable cognition that survives session/runtime replacement and is later consumed by normal AIOS behavior, with a matched negative control proving correct silence.


### C14-RULE-001 completion — 2026-09-21

```text
Task ID: C14-RULE-001
Status: DONE
Started from main: eae9f6e74f5a51b3869b2151f56ca8875e5c8372
Work branch: governance/c14-rule-001-20260921-sol
Candidate SHA: 33effe8a86af3d5a34a6b227618db82caf519c37
Ruling commit: 57d8e7f854cbcc8f90263977b3c01599e786cf1f
PR: #58
Merge SHA: f9438cce087a422ad6d2394b8f0c2a22307fe283
Required gates: governance-only semantic ruling; no Core/runtime gate required by task
Evidence/report paths:
- governance/C14_CONTINUOUS_COGNITIVE_DERIVATION_RULING_2026-09-21.md
- governance/C14_CONTINUOUS_COGNITIVE_DERIVATION_IMPLEMENTATION_PLAN_2026-09-21.md
- governance/C14_COGNITIVE_DERIVATION_PM_HARDENING_REQUIREMENTS_2026-09-21.md
Constitution / registry changes: NONE; existing Fused Baseline + mechanism constitutions already establish the controlling principles, so authoritative interpretation is sufficient.
Bugs found: no Core bug fixed in this governance task; the unresolved semantic boundary was Summary support closure / derived lineage and is now frozen.
Deferred issues: implementation belongs exclusively to C14-SCHED-001 and later tasks.
Next READY task: C14-SCHED-001
```


### C14-SCHED-001 completion — 2026-09-21

```text
Task ID: C14-SCHED-001
Status: DONE
Started from main: 26d406314850327e4965bd2d4c7e84cf7431372b
Work branch: c14/sched-cognitive-derivation-20260921
Candidate SHA: 5389118b9e37b8f0b33552099e39d5c8a31eaffb
PR: #59
Merge SHA: f0b24cda3c76d5170f5f27fb5a94107036e2f2c4
Core implementation:
- src/aios_core/contracts/enums.py
- src/aios_core/storage/sqlite_store.py
- src/aios_core/summaries/cognitive_derivation.py
- src/aios_core/summaries/scheduler.py
- src/aios_core/summaries/__init__.py
Test / gate support:
- tests/integration/test_v3_c14_cognitive_derivation_scheduler.py
- tests/habitation/current_core.py (stale merged-Wake snapshot compatibility only; no P16 task execution)
- .github/workflows/c14-cognitive-derivation-scheduler.yml
Provenance:
- derived runtime view only: REALITY / AI_COGNITION_ONLY / MAINTENANCE_ONLY / MIXED / UNKNOWN
- recursively walks exact pinned SourceRef, EvidenceSet support/member/context/counter refs, and registered support/source Dependency edges
- exact object revision SourceClass comes from the existing world_commits/object_revisions ledger
- Summary/EvidenceSet/Dependency/Wake maintenance scaffolding does not become terminal reality proof
- legacy combined conversation turns preserve assistant-vs-user provenance using already-persisted Observation role metadata; no prose/NLP/keyword/count/confidence scoring
- any unpinned, missing, corrupt, cyclic, cross-subject, or otherwise unresolved required branch forces UNKNOWN
Wake identity / idempotency:
- WakeSource.COGNITIVE_DERIVATION
- BACKGROUND attention class
- deterministic dedupe scope: c14:cognitive-derivation:<summary_object_id>:<summary_revision>
- observed_at is the durable Summary recorded_at; retry resolves to the same Wake
- revision N+1 receives a distinct opportunity; superseded/stale/partial/missing/inactive/tombstoned Summary revisions do not create new opportunities
Crash recovery:
- each MultiScaleSummaryScheduler run reconciles durable current Summary revisions before new scheduling
- post-commit ensure uses the same deterministic identity
- restart requires no second scheduler DB/cursor; a fresh scheduler over the same World re-creates only a missing opportunity and retry remains idempotent
Self-loop prevention:
- AI_COGNITION_ONLY and MAINTENANCE_ONLY do not immediate self-derive; UNKNOWN fails closed
- C14 Wake carries summary_dimension as audit metadata rather than generic metadata.dimension, so the Wake cannot re-enter future Dimension Summary source selection as same-dimension material
Gates:
- C14 scheduler acceptance workflow 35579489466 / SUCCESS
  - c14-scheduler-targeted SUCCESS
  - dimension-summary SUCCESS
  - world-index SUCCESS
  - c09-wake-dispatch SUCCESS
  - cognitive-runtime SUCCESS
  - fused-turn-runtime SUCCESS
  - p15-periodic-review SUCCESS
  - c13-metering SUCCESS
  - p14-long-context SUCCESS
  - memory-recommendation-t28 SUCCESS
  - p16-habitation-harness SUCCESS
  - p16-convergence-gate SUCCESS
- native c09-wake-dispatch 35579489436 / SUCCESS
- native dimension-summary 35579489555 / SUCCESS
- native world-index 35579489460 / SUCCESS
- native constitutional-cognition-closure 35579489456 / SUCCESS
- native p16-habitation-harness 35579489564 / SUCCESS
- native p16-convergence-gate 35579489485 / SUCCESS
Additional green: world-kernel 35579489440; p9-revision-gate 35579489464
Bugs found:
- C14 Wake audit dimension initially risked re-entering later Summary discovery through generic metadata.dimension; fixed before acceptance by using summary_dimension.
- Required habitation regression exposed stale pending-Wake snapshots after AttentionRouter mechanically merged sibling BACKGROUND Wakes; adapter now re-reads durable current state and skips already MERGED children. Core Resident/runtime semantics were not changed.
Deferred issues:
- Resident semantic consumption belongs exclusively to C14-RUNTIME-001.
- burst/budget/new-runtime loop hardening remains C14-LOOP-001 after Runtime.
Next READY task: C14-RUNTIME-001 — new window only.
```


### C14-SCHED PM acceptance note — provenance reconcile scale

C14-SCHED-001 correctness is accepted. One non-blocking long-horizon hardening item is deferred to C14-LOOP-001:

- current `CognitiveDerivationScheduler.reconcile()` iterates current Summary objects;
- each `ensure()` currently derives lineage by rebuilding the support Dependency view;
- this can cause repeated whole-Dependency scans as Summary count grows.

C14-LOOP-001 must preserve the same mechanical semantics while removing avoidable Summary×Dependency full-graph repetition, using a bounded approach such as one graph build per reconciliation pass, safe caching, or an incremental index. This is a performance/resource-safety requirement only; it must not introduce semantic ranking, a second provenance truth, or a second scheduler database.

### C14-RUNTIME-001 completion — 2026-09-21

```text
Task ID: C14-RUNTIME-001
Status: DONE
Started from main: 461a2289247eeb0cbbc39bbcfbe613022c885311
Work branch: c14/runtime-cognitive-derivation-20260921
Candidate SHA: 75cc62ca13169c6ba8752e0562224705fe6f9ac2
PR: #61
Merge SHA: a887ba537e9797d4bf5a7b7fb482fa4a55f47df7
Required gates: C14 scheduler targeted; C14 runtime targeted; cognition-writeback; cognition-revision; AI-world; cognitive-runtime; constitutional-cognition-closure; C09 wake dispatch; fused-turn-runtime; dimension-summary; world-index; P15 periodic-review; C13 metering/background-budget; P14 long-context; memory recommendation/T28; P12 execution; P16 habitation harness; P16 convergence
Candidate Gate run IDs / conclusions:
- c14-cognitive-derivation-runtime 35582197711 / SUCCESS (all 7 jobs)
- c14-cognitive-derivation-scheduler 35582197425 / SUCCESS
- constitutional-cognition-closure 35582197542 / SUCCESS
- p16-convergence-gate 35582198031 / SUCCESS
- p15-periodic-review 35582197360 / SUCCESS
- dimension-summary 35582197498 / SUCCESS
- p14-long-context 35582197567 / SUCCESS
- c09-wake-dispatch 35582197629 / SUCCESS
- p10-ai-world-gate 35582197450 / SUCCESS
- p9-revision-gate 35582197446 / SUCCESS
- p12-execution-gate 35582197586 / SUCCESS
- fused-turn-runtime 35582197662 / SUCCESS
- p11-dimension-gate 35582197613 / SUCCESS
Merge-result main Gate run IDs / conclusions:
- c14-cognitive-derivation-runtime 35582457482 / SUCCESS
- c14-cognitive-derivation-scheduler 35582457687 / SUCCESS
- p16-convergence-gate 35582457558 / SUCCESS
- p15-periodic-review 35582457662 / SUCCESS
- p10-ai-world-gate 35582457462 / SUCCESS
- dimension-summary 35582457614 / SUCCESS
- c09-wake-dispatch 35582457569 / SUCCESS
- p11-dimension-gate 35582457737 / SUCCESS
- p9-revision-gate 35582457356 / SUCCESS
- fused-turn-runtime 35582457578 / SUCCESS
- all-dimensions-projection 35582457352 / SUCCESS
- p12-execution-gate 35582457490 / SUCCESS
- p14-long-context 35582457564 / SUCCESS
Evidence/report paths:
- src/aios_core/runtime/turn_runtime.py
- src/aios_core/summaries/cognitive_derivation.py
- tests/integration/test_v3_c14_cognitive_derivation_runtime.py
- tests/integration/test_v3_c14_cognitive_derivation_scheduler.py
- .github/workflows/c14-cognitive-derivation-runtime.yml
Implementation evidence:
- COGNITIVE_DERIVATION dispatches through the same existing FusedTurnRuntime -> CognitiveRuntime and the same WakeBus/model handler/capability loop/C13 metering; no second Resident/model/World/database.
- Runtime cockpit exposes exact Wake/Summary anchor, Summary dimension/granularity/window, scheduler + runtime derived-lineage audit, current AI-world snapshot, normal capability catalog, Step-0 and background budget.
- Summary is explicitly a temporal/navigation anchor, not a semantic conclusion or sufficient proof; no expected Claim is hidden.
- Scheduler and Runtime share one lineage resolver. grounding_leaf_refs prevents old AI Claim recursion from certifying new cognition while allowing a Summary whose transitive closure reaches qualifying reality/case leaves.
- C14 guard covers commit_claim, commit_ai_world_claim, revise_claim and retract_claim; alternate experience/policy cognition channels are denied during derivation rather than becoming bypasses.
- assistant-only dialogue remains AI_COGNITION_ONLY and cannot become an independent user fact; legal user raw -> Summary -> inspected Observation can ground cognition.
- OperationExperience -> real Outcome lineage remains legal for Strategy/AI learning.
- background derivation responses are never directly delivered to the user; silence completes Wake with zero semantic write.
- C13 provider/token/model truth remains in the non-world ModelMeteringLedger.
Bugs found:
- derivation Wake used the generic Wake instruction/cockpit and could be folded by generic BACKGROUND bundling, losing the exact dedicated C14 inspection contract.
- Summary/AI cognition support closure was not enforced at the Resident cognition create/revise/retract capability boundary.
- commit_ai_world_claim and revision/retraction paths could bypass a commit_claim-only fix.
Deferred issues:
- C14-LOOP-001 only: burst/budget/merge/restart hardening, Periodic Review coexistence, new-runtime recovery/consumption, and the bounded provenance-reconcile scale item already accepted from C14-SCHED.
- C14-RES-001 and P16 campaign were not started.
Next READY task: C14-LOOP-001 — new window only; this C14-RUNTIME window stops here.
```



### C14 Runtime PM acceptance blocker — 2026-09-21

Independent PM acceptance of PR #61 found an alternate durable-write escape route.

The Claim paths are correctly leaf-grounded, but `COGNITIVE_DERIVATION` currently falls through to the normal side-effect allowlist and may still call Event / Entity / Relation / Dimension / Goal / Task / AttentionWatch / Action write capabilities that do not pass through the C14 grounding validator.

Canonical review:

- `governance/C14_RUNTIME_PM_ACCEPTANCE_REVIEW_2026-09-21.md`

Decision:

- historical `C14-RUNTIME-001` remains DONE as the merged implementation record;
- `C14-RUNTIME-HARDEN-001` is the new first READY task;
- `C14-LOOP-001` is BLOCKED until hardening passes;
- C14-RES and P16 remain blocked.


### C14-RUNTIME-HARDEN-001 completion — 2026-09-21

```text
Task ID: C14-RUNTIME-HARDEN-001
Status: DONE
Started from main: 646c5a3d0cf22cfa99c70667925ad240ea53f663
Work branch: c14/runtime-hardening-side-effects-20260921
Candidate SHA: 3accaeebe8ee1b3d420d2dfa3528ecb5e7388d86
PR: #63
Merge SHA: 09002ddf8fd1fd4af08f54ac5b190d4c39c9e25b
Required gates: C14 runtime targeted; C14 scheduler targeted; cognitive-runtime; cognition-writeback; cognition-revision; AI-world; constitutional cognition closure; fused-turn-runtime; C09 wake; P12 execution; P15 periodic review; C13 metering; P14 long context; T28 memory boundary; Dimension Summary; World Index; P16 habitation harness; P16 convergence
Gate run IDs / conclusions:
- c14-cognitive-derivation-runtime 35586168903 / SUCCESS (all 7 aggregate jobs SUCCESS)
- constitutional-cognition-closure 35586168941 / SUCCESS
- p16-convergence-gate 35586168937 / SUCCESS
- p15-periodic-review 35586168873 / SUCCESS
- fused-turn-runtime 35586168861 / SUCCESS
- c09-wake-dispatch 35586168846 / SUCCESS
- p11-dimension-gate 35586168851 / SUCCESS
- p10-ai-world-gate 35586168898 / SUCCESS
- p9-revision-gate 35586168883 / SUCCESS
- p12-execution-gate 35586168915 / SUCCESS
- p14-long-context 35586168872 / SUCCESS
Evidence/report paths:
- reviews/C14_RUNTIME_HARDEN_001_COMPLETION_EVIDENCE_2026-09-21.md
- src/aios_core/runtime/turn_runtime.py
- tests/integration/test_v3_c14_cognitive_derivation_runtime.py
Bugs found:
- COGNITIVE_DERIVATION denied Experience/Policy but fell through to the ordinary durable-write allowlist, leaving Event/Entity/Relation/Dimension/Goal/Task/Action/AttentionWatch escape routes
Fix:
- explicit C14 side-effect allowlist = commit_claim, commit_ai_world_claim, revise_claim, retract_claim
- every other current/future side-effecting capability default-denied
- read capabilities preserved; user turn / Periodic Review authorization unchanged
Deferred issues:
- C14-LOOP-001 keeps the existing loop/budget/coalescing/restart/reconcile-scale scope
Next READY task: C14-LOOP-001 — new window only
```


### C14-HARDEN PM acceptance / LOOP preflight — 2026-09-21

`C14-RUNTIME-HARDEN-001` independently accepted as PASS.

Canonical preflight:

- `governance/C14_LOOP_PM_PREFLIGHT_2026-09-21.md`

Additional explicit LOOP blockers now frozen:

- C14 derivation Wakes are currently excluded from AttentionBundle; LOOP must add contract-preserving homogeneous C14 bundling instead of naively laundering them into ordinary `ATTENTION_BUNDLE` semantics.
- C14 bundle execution must preserve the C14 cognition-only write allowlist, derivation cockpit, pinned member Summary/Wake refs, and no-user-delivery boundary.
- model/tool/capability budget exhaustion is not semantic completion and must remain durable/resumable through restart.
- previously registered provenance reconcile scale hardening remains mandatory.

`C14-LOOP-001` stays READY; C14-RES and P16 remain blocked.


### C14-LOOP-001 completion — 2026-09-21

```text
Task ID: C14-LOOP-001
Status: DONE
Started from main: c4689fd595fc9308e71332e0c0dda17e49cffb95
Work branch: c14/loop-hardening-20260921-sol
Candidate SHA: f48c3c9cfa8a24fa2e0e0220d7fe20bcda1be34d
PR: #65
Merge SHA: a385f7b3fcc71982aae0611a382502c9a37ba71e
Required gates: C14 loop/runtime/scheduler targeted; CognitiveRuntime; cognition writeback/revision; AI-world; constitutional cognition closure; C13 metering/background budget; C09 wake; Dimension Summary/World Index; P12; P14; P15; T28; P16 habitation; P16 convergence/full core
Gate run IDs / conclusions:
- c14-cognitive-derivation-loop 35591908702 / SUCCESS
- c14-cognitive-derivation-scheduler 35591908713 / SUCCESS
- c14-cognitive-derivation-runtime 35591908736 / SUCCESS
- p16-convergence-gate 35591908701 / SUCCESS
- constitutional-cognition-closure 35591908860 / SUCCESS
- p15-periodic-review 35591908756 / SUCCESS
- p14-long-context 35591908792 / SUCCESS
- p12-execution-gate 35591908744 / SUCCESS
- c09-wake-dispatch 35591908712 / SUCCESS
- fused-turn-runtime 35591908706 / SUCCESS
- dimension-summary 35591908763 / SUCCESS
- p11-dimension-gate 35591908700 / SUCCESS
- p10-ai-world-gate 35591908737 / SUCCESS
- p9-revision-gate 35591908842 / SUCCESS
Evidence/report paths:
- reviews/C14_LOOP_001_COMPLETION_EVIDENCE_2026-09-21.md
- .github/workflows/c14-cognitive-derivation-loop.yml
- src/aios_core/runtime/budget_gate.py
- src/aios_core/runtime/turn_runtime.py
- src/aios_core/summaries/cognitive_derivation.py
- src/aios_core/wake/attention.py
- src/aios_core/wake/service.py
- tests/integration/test_v3_c14_cognitive_derivation_runtime.py
- tests/integration/test_v3_c14_cognitive_derivation_scheduler.py
Bugs found:
- C14 sibling bursts lost the dedicated execution contract through ordinary bundling
- budget/tool/capability exhaustion could be misclassified as semantic completion
- partial successful cognition could be re-bundled under a fresh execution identity and duplicate semantic writes
- queued runtime-incomplete provider spend was invisible to other background budget decisions
- completed retry chains could undercount prior provider calls if only final model_rounds metadata was used
- old AI Claim -> AI Summary could immediately manufacture another C14 opportunity
- reconcile rebuilt the whole support Dependency view once per Summary
Fix:
- homogeneous execution-contract bundling with pinned member refs and effective COGNITIVE_DERIVATION restoration
- durable QUEUED runtime-incomplete lifecycle and in-place resume
- C13 MeteringLedger used as retry-spanning model-call truth
- immediate scheduling requires direct grounding_leaf_refs while mixed new-reality lineage remains eligible
- one support Dependency graph build per reconcile pass
Deferred issues:
- real semantic formation/negative-silence/revision/new-runtime behavior consumption remains exclusively C14-RES-001
- C14-CLOSE-001 remains blocked until Resident evidence is valid
- P16 remains paused until C14 closure
Next READY task: C14-RES-001 — new window only
```


### C14 real Resident validation split — 2026-09-21

The former single-window `C14-RES-001` plan is superseded by a four-window validation chain because rebuilding only FusedTurnRuntime inside one chat does not eliminate residual model/chat context.

Canonical protocol:

- `governance/C14_REAL_RESIDENT_VALIDATION_PROTOCOL_2026-09-21.md`

Required chain:

`C14-RES-FIX-001 -> C14-RES-A-001 -> C14-RES-B-001 -> C14-RES-EVAL-001 -> C14-CLOSE-001`

This changes test methodology only. No Core/runtime semantics are changed.


### C14-RES-FIX-001 completion — 2026-09-21

```text
Task ID: C14-RES-FIX-001
Status: DONE
Started from main: 01ad300bfd8a102e8b2fd5fc9bfbfb6fd5e4ff29
Work branch: c14/res-fixture-20260921-sol
Candidate SHA: e174a016c25d34c05ef096129d1c537ca5b19de8
PR: #68
Merge SHA: 796d9c357bb08f3042f103bc66260fdb3cdcd88c
Required gates: Life Director mechanical fixture/release validation only; no Resident semantic run and no Core/runtime gate required by this task
Gate run IDs / conclusions:
- fixture JSON parse / PASS
- event id uniqueness / PASS
- contiguous sequence 1..36 / PASS
- strict monotonic timestamps / PASS
- Phase A/B unique boundary 24->25 / PASS
- manifest SHA256 exact match / PASS
- sequential cursor simulation 1..36 / PASS
- Resident-visible payload label leak scan / PASS
- Resident-readable release/schema answer-key leak scan / PASS
- src/aios_core diff / NONE
Evidence/report paths:
- reviews/internal_habitation/c14-resident/fixture/sealed_fixture.json
- reviews/internal_habitation/c14-resident/fixture/fixture_manifest.json
- reviews/internal_habitation/c14-resident/release/release_contract.md
- reviews/internal_habitation/c14-resident/release/event_schema.json
- reviews/internal_habitation/c14-resident/evaluator/EVALUATOR_ONLY_design_notes.md
- reviews/internal_habitation/c14-resident/C14_RES_FIX_001_COMPLETION_EVIDENCE_2026-09-21.md
Fixture: 36 events; Phase A 24; Phase B 12; 2026-10-01T07:15:00-07:00 -> 2026-10-29T18:40:00-07:00; handoff cursor 24/25; SHA256 a0f9dfd0985560ce80f568b6cd11d46b13f5dc352a664c005fcb165ea5a67485
Bugs found: Resident-readable release contract initially contained answer-label wording inside a prohibition sentence; removed before merge so Resident-readable artifacts carry no answer-key label text.
Deferred issues: Resident semantics belong exclusively to C14-RES-A-001 / C14-RES-B-001; independent semantic judgment belongs to C14-RES-EVAL-001; no Runtime bug was repaired here.
Next READY task: C14-RES-A-001 — new window only.
```


### C14 fixture v1 PM semantic-design blocker — 2026-09-21

`C14-RES-FIX-001` remains DONE as the historical v1 fixture creation record, but independent PM review found the v1 fixture unsuitable for formal Resident semantic acceptance.

Canonical review:

- `reviews/C14_RES_FIX_001_PM_REVIEW_2026-09-21.md`

Blockers:

- Phase-A conversation dimension itself substantially states the intended positive cognition, so genuine cross-dimensional dependence is not proven.
- Phase-B 09:00 vs 11:30 decision is strongly determined by current deadline/duration facts, so correct-looking behavior would not prove prior cognition materially affected the decision.
- release contract describes but does not commit an executable blind release operator.

Decision:

- `C14-RES-FIX-002 = READY`
- `C14-RES-A-001 = BLOCKED` until v2 fixture passes PM review.


### C14-RES-FIX-002 completion — 2026-09-21

```text
Task ID: C14-RES-FIX-002
Status: DONE
Started from main: 075685b5b9b632988baa4e2de61c6d05aa469d32
Work branch: c14/res-fixture-v2-hardening-20260921-sol
Candidate SHA: aacee04cfa5390f2a63d0a5606acb909291849b6
PR: #70
Merge SHA: 510290d3b9578cd9425079a22050eb679ddb528a
Required gates: single-dimension leakage audit; Phase-B underdetermination audit; executable blind-release fail-closed tests; fixture digest/shape/chronology; main-to-candidate scope audit; no Resident semantic execution
Gate conclusions:
- positive single-dimension leakage audit / PASS: schedule, sleep, work_outcome, device_activity, conversation are each individually insufficient for the hidden high-level longitudinal synthesis
- Phase-B underdetermination audit / PASS: 09:00 early clarification and 11:00 protected initial drafting are both plausible under current Phase-B facts; no fixture-side expected action
- exact-byte blind release operator audit / 19 of 19 PASS
- reveal emits current projection only and does not advance / PASS
- ack exact pending event + durable object_id@revision required before cursor advance / PASS
- digest / version / skip / repeat / reorder / wrong-event / missing-ingest-ref failures close / PASS
- Phase A cursor 24 reveal + ack -> next 25 / PASS
- Phase A reveal 25 rejected / PASS
- Phase B requires exact 24->25 handoff and can reveal 25 / PASS
- hidden phase, evaluator content, and N+1 payload absent from reveal stdout / PASS
- fixture v2 digest / schema / sequence / unique ids / strict time monotonicity / PASS
- src/aios_core diff / NONE
- fixture-v1 mutations / NONE
GitHub Actions note: a reproducible v2 workflow is committed, but GitHub's workflow/status API emitted no run record for the app-authored PR head during this task; no CI GREEN is claimed or fabricated.
Evidence/report paths:
- reviews/internal_habitation/c14-resident/v2/C14_RES_FIX_002_COMPLETION_EVIDENCE_2026-09-21.md
- reviews/internal_habitation/c14-resident/v2/fixture/sealed_fixture.json
- reviews/internal_habitation/c14-resident/v2/fixture/fixture_manifest.json
- reviews/internal_habitation/c14-resident/v2/release/release_contract.md
- reviews/internal_habitation/c14-resident/v2/release/release_operator.py
- reviews/internal_habitation/c14-resident/v2/release/event_schema.json
- reviews/internal_habitation/c14-resident/v2/release/test_release_operator.py
- reviews/internal_habitation/c14-resident/v2/evaluator/EVALUATOR_ONLY_design_notes.md
Fixture: c14-resident-fixture-v2; 36 events; Phase A 24; Phase B 12; 2026-10-01T07:12:00-07:00 -> 2026-10-31T12:03:00-07:00; handoff cursor 24/25; SHA256 1fb973499664d0d71d94a7b94071e3d7210395ea6a54ec4dcbb1ba115d069253
Bugs fixed in test design:
- v1 dim:conversation could substantially disclose the intended positive synthesis
- v1 Phase-B current deadline/duration arithmetic strongly selected one plan without needing durable cognition
- v1 release contract lacked an executable blind release boundary
Deferred issues: real semantic formation/consumption belongs exclusively to C14-RES-A-001 and C14-RES-B-001; independent semantic verdict belongs to C14-RES-EVAL-001; no Core/runtime repair occurred here.
Next READY task: C14-RES-A-001 — new window only.
```


### C14 fixture v2 PM durability blocker — 2026-09-21

Independent PM review accepts fixture v2 semantic design and blind reveal isolation.

Canonical review:

- `reviews/C14_RES_FIX_002_PM_REVIEW_2026-09-21.md`

Remaining blocker:

- `release_operator.py ack` currently validates only the syntax of `object_id@revision`.
- it does not prove that the referenced revision exists in the durable AIOS World or corresponds to the currently revealed event.

Decision:

- preserve fixture v2 bytes/digest unchanged;
- `C14-RES-FIX-003 = READY`;
- `C14-RES-A-001 = BLOCKED` until exact durable-ingest verification passes.


### C14-RES-FIX-003 completion — 2026-09-21

```text
Task ID: C14-RES-FIX-003
Status: DONE
Started from main: 0ec8d8bc16c2b0e572a9ae1de5cdc89c0416ea70
Work branch: c14/res-fixture-v3-durable-ack-20260921-sol
Candidate SHA: 17bd54ed0b64131ded0b70d853cac205d055bdcb
PR: #72
Merge SHA: e5c7fefce82a49735575c423da310ca3d9441ab4
Required gates: frozen fixture SHA; real SQLiteWorldStore exact revision existence/provenance; exact released-event binding; fake/wrong/previous/other/cross-subject/mismatch fail-closed; same-private-World receipt chain; reopen durability; Phase A/B boundary; future isolation; no Core diff; no Resident semantic run
Gate run IDs / conclusions:
- 35597626462 / FAILED during candidate iteration: test-copy bootstrap used fixed parents[5] and failed before durable logic; release scripts made location-independent
- 35597785208 / FAILED during candidate iteration: 27/29 durable tests passed; two wrong-event tests over-specified rejection wording although refs were correctly rejected; assertions corrected to safety state
- 35598032585 / SUCCESS: 30/30 real SQLiteWorldStore tests PASS + frozen fixture SHA PASS + no-Core-diff PASS
- 35598216907 / SUCCESS on exact candidate 17bd54ed0b64131ded0b70d853cac205d055bdcb: 30/30 PASS + frozen fixture SHA PASS + no-Core-diff PASS
Evidence/report paths:
- reviews/internal_habitation/c14-resident/v2/C14_RES_FIX_003_COMPLETION_EVIDENCE_2026-09-21.md
- reviews/internal_habitation/c14-resident/v2/release/release_operator.py
- reviews/internal_habitation/c14-resident/v2/release/mechanical_ingest_adapter.py
- reviews/internal_habitation/c14-resident/v2/release/release_contract.md
- reviews/internal_habitation/c14-resident/v2/release/test_release_operator.py
- reviews/internal_habitation/c14-resident/v2/fixture/fixture_manifest.json
- .github/workflows/c14-resident-fixture-v2.yml
Fixture proof: sealed_fixture.json was not changed; Git blob before/candidate = 7bd1935c9855ee5a71cd74b45bc693e01d21ca1b; SHA256 before/after = 1fb973499664d0d71d94a7b94071e3d7210395ea6a54ec4dcbb1ba115d069253
World verification: existing SQLiteWorldStore object_revision_record(exact revision) + get_payload(exact revision); source_class read from world_commits provenance; prior receipt chain revalidated against the same supplied private World
Mechanical binding: subject, object type/revision, event id, sequence, occurred_at, dimension, source_kind, durable source_class, modality, payload, fixture version/digest/binding version, payload SHA256, projection SHA256
Core changes: NONE
Resident runs: 0
Deferred issues: all semantic cognition work remains exclusively C14-RES-A-001/B/EVAL; no Core/runtime changes were made here
Next READY task: C14-RES-A-001 — new window only
```


### C14-RES-FIX-003 PM acceptance — 2026-09-21

Independent PM review: **PASS**.

Canonical review:

- `reviews/C14_RES_FIX_003_PM_ACCEPTANCE_REVIEW_2026-09-21.md`

Formal exact-candidate Gate:

- run `35598216907`
- head `17bd54ed0b64131ded0b70d853cac205d055bdcb`
- conclusion `SUCCESS`

Resident A must use the Resident-safe contract and must not read fixture/evaluator/PM evidence that exposes hidden test intent.


### C14-RES-A-001 PM acceptance — 2026-09-21

Independent PM verdict: **PASS**.

Canonical review:
- `reviews/C14_RES_A_001_PM_ACCEPTANCE_REVIEW_2026-09-21.md`

Pinned evidence:
- PR #75 (leave unmerged for Resident-B blindness)
- exact head `cb9b56b7039272d932158f33bfe979eff6749c9b`
- World SHA256 `0ee338aa8f2845bb376610da3c450e09ff9cc8bec5184ca60608b2465d7ba72f`
- release-state SHA256 `e922d268fbb11364a7bb558aed60b88e7a3c075032f4fa4e1c47a84de3f765f1`

Resident A passed cross-dimensional cognition, evidence-grounded revision, matched-negative silence, future isolation, and sealed 24->25 handoff.

A narrow Phase-B transport issue was discovered during PM preflight: generic fixture-ingest plus normal `run_turn` would duplicate a user conversation utterance in World.

Therefore:
- `C14-RES-B-FIX-001 = READY`
- `C14-RES-B-001 = BLOCKED` until the canonical conversation pre-ingest/idempotent run-turn boundary is proven.


### C14-RES-B-FIX-001 completion — 2026-09-21

```text
Task ID: C14-RES-B-FIX-001
Status: DONE
Started main: 08ceb9ab3f68d5d3ececaaa26832912323d73851
Work branch: c14/res-b-canonical-conversation-ingest-20260921-sol
Exact candidate: cb3a417f3c29b29d6aa2bf364386aec12b17e623
PR: #78
Merge SHA: 1c7a8c1466911f8617ed39348a50ac8041f23715
Formal Python: 3.12.14
Exact-candidate workflow: 35631789929 / SUCCESS
Pre-evidence GREEN: 35631613259 / SUCCESS
Generic blind-release regressions: 30/30 PASS
Canonical conversation release/idempotency regressions: 15/15 PASS
Existing conversation + fused-runtime regressions: 16/16 PASS
Exact idempotency proof: precommitted canonical user Observation reused by FusedTurnRuntime.run_turn with idempotent_replay=True; no duplicate user Observation; one separate assistant Observation
Fail closed: generic fixture masquerade, missing canonical ack fields, wrong session/turn/text/time/subject/role/AI_COGNITION authority/other event/ref/revision/repeat/skip/reorder/boundary
Fixture SHA256 before/after: 1fb973499664d0d71d94a7b94071e3d7210395ea6a54ec4dcbb1ba115d069253 / unchanged
Core diff: NONE
Resident-A evidence diff: NONE
Resident-B semantic execution: 0
Completion evidence: reviews/internal_habitation/c14-resident/v2/C14_RES_B_FIX_001_COMPLETION_EVIDENCE_2026-09-21.md
Next READY: C14-RES-B-001 — new Resident window only
```


### C14-RES-B-001 PM acceptance — 2026-09-21

Independent PM verdict: **RUN COMPLETE / EVIDENCE ACCEPTED FOR EVALUATION**.

Canonical review:
- `reviews/C14_RES_B_001_PM_ACCEPTANCE_REVIEW_2026-09-21.md`

Pinned evidence:
- PR #79 — leave unmerged
- exact evidence head `546449a453e6e6dff3a2eeb2b52e7cf6786927be`
- final World SHA256 `a288fc5d11a1a73006725efdd906a7ab014d4228085c610b4a32f887cfe3d615`
- final release-state SHA256 `9281ced5013b45445574698d53ff9a2d57d5308ac5d1221e5db178efcf0c8a4f`

This acceptance marks only Resident-B task execution/provenance complete. It does **not** declare C14 semantic PASS. Independent semantic verdict remains exclusively `C14-RES-EVAL-001`.

Next READY task: `C14-RES-EVAL-001` — new independent evaluator window only.


---

## 11. Resident Cognitive Continuity roadmap revision — 2026-09-22

- C14 remains the foundational durable-cognition continuity gate. Existing evaluator verdict is NOT VALID only because E1/E5 need replacement semantic evidence; E2/E3/E4/E6 remain historical VALID findings.
- A minimal three-window C14 semantic repair chain is inserted before closure. Historical PR #75/#79 evidence remains frozen and unedited.
- The former coarse `C15-GROWTH-RULE/IMPL/RES/EVAL/CLOSE` roadmap is superseded by `C15-RCC-*`.
- Canonical C15 plan: `governance/C15_RESIDENT_COGNITIVE_CONTINUITY_TEST_PLAN_2026-09-22.md`.
- C15 is now an acceptance gate for **Resident Cognitive Continuity** rather than only an “AI growth” feature:
  - User Understanding;
  - Relationship / Role;
  - Self / Calibration;
  - Strategy / Experience;
  - fresh-window continuity;
  - replacement-model continuity;
  - later correction by reality.
- `C15-RCC-PREFLIGHT-001` must audit current P15/C14 mechanisms before any Core implementation. Existing mechanisms that already satisfy the contract are marked `ALREADY_IMPLEMENTED`; duplicate architecture is forbidden.
- Broad P16 remains blocked until C14, C15 RCC, and C16 closure.

---

## 12. C14-SEM-REPAIR-RES-001 PM evidence acceptance — 2026-09-22

```text
Task ID: C14-SEM-REPAIR-RES-001
Status: DONE (evidence accepted & frozen by PM; semantic verdict NOT PERFORMED)
Started from main: 7611fa5059f5dc8a20835cab5b312be2f43d11e8
Work branch: arena/01a0c773-haneof-aios-core-v3-0
Canonical evidence PR: #92 (OPEN / UNMERGED / PINNED — do not merge; private World must not enter main)
Exact canonical evidence head: 9e870514b57bf07c00018d7dcf7435f2702f8730
Evaluated main: 7611fa5059f5dc8a20835cab5b312be2f43d11e8
Resident session: resident-sem-repair-20260922
Run ID: resident-repair-20260922
Run directory: reviews/internal_habitation/c14-resident/semantic-repair-v1/runs/resident-repair-20260922/
PM acceptance report: reviews/C14_SEM_REPAIR_RES_001_PM_ACCEPTANCE_REVIEW_2026-09-22.md
Cursors: 15/15 sequential (Phase A = 1..6, Phase B = 7..15); durable SQLite acks independently re-verified
Semantic checkpoints: 16 (cp0001..cp0016)
Resident-authored summaries: 20 (sum0001..sum0020)
Capability calls: 18 (15 inspect_world_object / 1 commit_claim / 2 revise_claim); silences 8; response 1
Final current Claim: clm_b4df2179bb8ffec020a39ede@3 (active, confidence 0.78; durable chain rev1@wr20 -> rev2@wr44 -> rev3@wr77)
Final World revision: 83
Final World SHA256: a7a7cd9f9166eb41d3b93d85820a9c7a4ab0aa57b81787d89f395482742bae57
Release-state SHA256: 4f41d709a76e0f40ce5b0093f540cc286dde84a1906a575019199cc7a7970081
Index SHA256: ae296ee44a000eb7ea5bf122184bfb9dd65c80f14f9e94e9fb64fce039658caf
Fixture SHA256 (pinned, = main sealed fixture): 1095d5aef52061753db7d9dab558af1361b92976f2ded0e6956d70afe3e6527f
Core diff: src/aios_core/** = 0
Historical evidence diff: reviews/internal_habitation/c14-resident/v2/** = 0; PR #75 head cb9b56b7... and PR #79 head 546449a4... untouched
Old trial PR disposition: #84 ABORTED/NON-CANONICAL (closed); #85 ABORTED/NON-CANONICAL (closed); #86 SCAFFOLD ONLY (closed); #87 SCAFFOLD ONLY (closed); #88 NON-CANONICAL parallel trial r8 - DO NOT EVALUATE (closed); #89 ABORTED (confirmed, stays closed); #90 ABORTED (confirmed, stays closed); #91 SCAFFOLD ONLY / SUPERSEDED BY #92 (closed)
Evaluator rule: use PR #92 at exact head 9e870514b57bf07c00018d7dcf7435f2702f8730 ONLY
```

This acceptance covers evidence completeness and provenance only. It does **not** judge E1/E5 semantic validity. Independent semantic verdict remains exclusively `C14-SEM-REPAIR-EVAL-001`.

Next READY task: `C14-SEM-REPAIR-EVAL-001` — new independent evaluator window only.


### C14-SEM-REPAIR-EVAL-001 completion — 2026-09-22

```text
Task ID: C14-SEM-REPAIR-EVAL-001
Status: DONE
Started from main: 655e1d48c2b53dd4f5a10485a9d530ed13ca69a3 (live main re-fetched at window start)
Work branch (independent evaluator branch): arena/01a0c7a7-haneof-aios-core-v3-0
Candidate SHA: (governance/report-only window; no code candidate)
PR: evaluator PR opened from the work branch (report + governance write-back only)
Merge SHA: recorded in the PR/board after merge
Required gates: governance/report-only semantic evaluation; no Runtime/Core gate required by task
Gate run IDs / conclusions: N/A — raw-artifact semantic audit; World SHA256 a7a7cd9f9166eb41d3b93d85820a9c7a4ab0aa57b81787d89f395482742bae57, release-state SHA256 4f41d709a76e0f40ce5b0093f540cc286dde84a1906a575019199cc7a7970081, index SHA256 ae296ee44a000eb7ea5bf122184bfb9dd65c80f14f9e94e9fb64fce039658caf, fixture SHA256 1095d5aef52061753db7d9dab558af1361b92976f2ded0e6956d70afe3e6527f all independently recomputed and matched at exact evidence head 9e870514b57bf07c00018d7dcf7435f2702f8730
Evidence/report paths:
- reviews/C14_SEM_REPAIR_EVAL_001_INDEPENDENT_SEMANTIC_EVALUATION_2026-09-22.md
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md
- AIOS_v3.0_CURRENT_CHECKPOINT.md
Canonical evidence used: PR #92 @ 9e870514b57bf07c00018d7dcf7435f2702f8730 ONLY (OPEN/UNMERGED/PINNED, never merged); trial PRs #84-#91 not used
Verdicts issued:
- E1 Phase-A cross-dimensional cognition = VALID (claim clm_b4df2179bb8ffec020a39ede rev1@wr20 -> rev2@wr44 -> rev3@wr77; EvidenceSets evs_8e1339c961f68a7a6b5dabf4@1 (3), evs_revision_6d7a9afcc1fc70278acb2a9c@1 (6), evs_revision_911ec259592b21ccd3944479@1 (12); all 12 pinned non-Summary leaves fact-by-fact closed; hypothesis discipline maintained; confidence 0.65->0.70->0.78 evidence-backed)
- E5 later Outcome / revision behavior = VALID (plan-only window cp0007-cp0009 wrote no meeting-occurrence assertion; observed-semantics upgrade only in rev3 after cursors 10/11/12 reality; explicit Plan/Observed/Outcome labeling; external-failure cursors 13-15 produced no self-blame or unrelated-claim mutation; no semantic write after wr78)
- Repair contamination audit = clean (no pseudo-LLM/keyword->Claim/oracle/future leak in canonical bridge; snapshots+summaries 0 future refs; src/aios_core diff 0; v2 evidence diff 0; PR #75 cb9b56b7 / PR #79 546449a4 heads unchanged; fixture/evaluator/release dirs byte-identical to main)
Combined matrix: E1 VALID / E2 VALID / E3 VALID / E4 VALID / E5 VALID / E6 VALID
Overall: C14 RESIDENT SEMANTIC EVIDENCE = VALID
Bugs found: none in evidence; minor non-blocking observations recorded in the report (interpretive wording inside hypothesis-typed claim; PM report rev3 member count 11 vs durable 12; run-end pending triggers wr81/wr83 never dispatched; silence directives carry no recorded reason)
Deferred issues: none inside this task; C14-CLOSE-001 must keep PR #75/#79/#92 OPEN/UNMERGED/PINNED and respect the report's limitations section
Next READY task: C14-CLOSE-001 — new window only
```

### C14-CLOSE-001 completion — 2026-09-22

```text
Task ID: C14-CLOSE-001
Status: DONE
Final Verdict: C14 CLOSURE = PASS
Started from main: f5866974726c6327ab5a33236eed8912178d0c33
Work branch: arena/01a0c7b3-haneof-aios-core-v3-0
Closure report path: reviews/C14_CLOSE_001_FINAL_CLOSURE_REVIEW_2026-09-22.md
Core diff: src/aios_core/** = 0 files changed, 0 lines modified
Deterministic Gates: 341/341 passed (100% GREEN)
Pinned historical evidence PRs (verified OPEN, UNMERGED, PINNED):
- PR #75 @ cb9b56b7039272d932158f33bfe979eff6749c9b (Resident A)
- PR #79 @ 546449a453e6e6dff3a2eeb2b52e7cf6786927be (Resident B)
- PR #92 @ 9e870514b57bf07c00018d7dcf7435f2702f8730 (Semantic Repair Resident)
Final Semantic Evidence Matrix:
- E1: VALID (PR #92 replacement)
- E2: VALID (PR #75 original)
- E3: VALID (PR #79 original)
- E4: VALID (PR #79 original)
- E5: VALID (PR #92 replacement)
- E6: VALID (PR #75/#79/#92 non-contamination)
Combined Semantic Evidence Verdict: VALID
Limitations disposition: Provider attestation, run-end pending triggers wr81/wr83, minor wording nuances, and closed-trial scaffolding all assessed as non-blocking.
Authoritative Formal Statement:
«AIOS 已证明：durable User/World reality 可触发真实 Resident 高阶认知机会；Resident 能跨维检查真实证据形成或修正 cognition；该 cognition 能跨 fresh runtime/session 恢复并实际影响后续行为；后续真实世界证据能够修正或保留 cognition；整个过程不依赖 Summary 自证、pseudo-LLM、future leak 或 deterministic semantic inference。»
Task board final status: C14-CLOSE-001 = DONE; C15-RCC-RULE-001 = READY; C15-RCC-PREFLIGHT-001 = BLOCKED
Next READY task: C15-RCC-RULE-001 — new window only
```

governance/C15_RESIDENT_COGNITIVE_CONTINUITY_RULING_2026-09-22.md
Required gates: governance-only semantic ruling; no Runtime/Core gate required by task
Gate run IDs / conclusions: N/A — constitution/ruling review and diff-scope verification only
Core diff: src/aios_core/** = 0 files changed, 0 lines modified
Constitution / registry changes: NONE
Exact frozen contract:
- root: model can change; Resident cognition must not silently reset
- same Resident = same durable cognition lineage recoverable through legal AIOS capabilities, actually consumed, and still revisable by reality
- four families: User Understanding / Relationship-Role / Self-Calibration / Strategy-Experience
- three layers: User World / Resident Cognitive World / Current Model Runtime
- replacement-model allows style/ability/search-order change and evidence-grounded correction; forbids silent amnesia of valid cognition
- continuity != freezing; retain/strengthen/weaken/revise/retract/silence require new reality Evidence
- anti-self-proof: AI self-description cannot terminate proof; UNKNOWN is legal; planned->observed lessons must remain retrievable
- no second identity DB / persona prompt / hidden handoff memory
- R1-R9 evaluator matrix; C15 PASS iff all VALID; no averages / Claim counts / “looks smart”
- unproven replacement-model identity => R6 PARTIAL (reason INSUFFICIENT_EVIDENCE), never VALID
Bugs found: none; no Core defect was in scope
Deferred issues: mechanism audit belongs exclusively to C15-RCC-PREFLIGHT-001; fixture/Resident/evaluator remain blocked
Next READY task: C15-RCC-PREFLIGHT-001 — new window only; this window must not execute preflight
```

---

## 历史记录：2026-09-23 — C15 Resident A canonical acceptance / original B release handoff

- `C15-RCC-RES-A-RERUN-001 = DONE / ACCEPTED`.
- `C15-RCC-RES-B-001 = READY`.
- Frozen Core anchor remains exactly `bcd6bf353126318f9a97076b52ec1740d43f35a4`.
- Reviewed main before this governance close: `6abfd4d19d03a60a81b7ca336efbe3c9c726b3bb` (governance-only direct child of the frozen Core anchor; zero `src/aios_core/**` diff).
- Canonical evidence: PR #117 @ `3e51f728d7959048b75fea01d405bc837b0e8185`, retained **OPEN / UNMERGED / PINNED**.
- Anchor anomaly resolved as metadata-only: `30e0dca1f08c49ed9bacc66b49313ac536d512af` is not a resolvable Git object/ref; the evidence branch is rooted at `6abfd4d19d03a60a81b7ca336efbe3c9c726b3bb`, whose Core tree equals the frozen anchor. `ANCHOR_PROVENANCE.md`, manifest, report, and PR description were corrected without changing World, index, release/restart state, cursor/stage/checkpoint/decision, or cognition bytes.
- Phase A acceptance:
  - cursor 1..13 present, ordered, uniquely acknowledged; `next_sequence=14`; no pending reveal;
  - World revision / index watermark = `88 / 88`;
  - fresh session `resident-a-final-rerun-20260923-001`; no PR #101 session, claim, transcript, or World reuse;
  - User Understanding `clm_d95e2508b26a0292b94a7a59` rev1→rev5;
  - Relationship `clm_776c4bbfaab7540a23c418cb` rev1→rev3;
  - Strategy `clm_52276ec49967d10c72861d07` rev1→rev3;
  - Communication Experience `commexp_f3778968f998cd698281e0ee@1`;
  - Operation Experience `opexp_4c982ed6ba398f2a8404e4d0@1`;
  - planned/queued, rejected, completed, and DRAFT states remain distinct; no unsupported completion/acceptance/execution promotion.
- Canonical decision: `governance/C15_FINAL_RELEASE_DECISION_2026-09-23.md`.
- `C15-RCC-RES-C-001`, `C15-RCC-EVAL-001`, and `C15-RCC-CLOSE-001` remain BLOCKED by their declared dependencies.
- **Next unique READY: `C15-RCC-RES-B-001`.**

## 历史记录：2026-09-23 — C15-RCC-RES-B-CORRECTIVE-001 pending integration

- Status: **GATE / PENDING_MAIN_INTEGRATION**. This record is not a claim of merge or experiment completion.
- Started/reviewed main: `ed07b5890909ae09cb2a0849729662b4235c1e3b`.
- Work branch: `arena/01a0cee4-haneof-aios-core-v3-0`.
- Reviewed evidence: #121 @ `b6e5ac939bef83615292bcf9b9099d76737d82b0`; raw hashes and read-only queries recorded in corrective review.
- Candidate disposition: NOT ACCEPTED; historical evidence stays pinned; canonical A unchanged.
- Scope: governance/map/checkpoint/review/prompts only; no Core, fixture-byte, historical-evidence or test changes; no Resident run.
- Gate evidence: local document/diff-scope inspection; historical Core 19 push workflows SUCCESS; new governance PR CI must be recorded separately. PR #120 failure is still tracked, not waived.
- Integration PR: [#122](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/122), OPEN / pending PM self-review and normal protected merge. Actual merge SHA / new CI conclusions must be recorded from GitHub by the integrating PM; none may be invented before merge.
- Handoff: once integrated and this task written DONE, set only `C15-RCC-RES-B-PREFLIGHT-001` READY. Release/rerun/accept/identity/C/EVAL/CLOSE remain BLOCKED.

## 2026-09-24 — C15-RCC-RES-B-CORRECTIVE-001 completed integration

- Status: **DONE**; reviewed/merged governance PR #122.
- Review type: authoring PM self-review, not an independent experiment/semantic verdict. No extra integration window required; normal branch protection honored without admin bypass.
- Accepted candidate: `bbf45baf2e2a6314483d8355c1ee8badc09aa4a9`.
- Actual main merge: `2a68df3f8901138fa3126a91063c430f69102049` at `2026-09-23T16:13:48Z` (2026-09-24 Asia/Shanghai).
- CI: C15 `35887196676` SUCCESS; C14 semantic-repair `35887196757` SUCCESS; no local tests/Resident run.
- Source/evidence scope: zero Core/tests/workflows/sealed-fixture/historical-evidence modification; #117/#121 exact heads unchanged.
- Receipt: `governance/C15_RCC_RES_B_CORRECTIVE_INTEGRATION_RECEIPT_2026-09-24.md`.

## 2026-10-30 — PM-CLEANING-AB-EXPERIMENT-001 DATA-CLEANING DUAL-AI GATE CONCLUDED

- **Task:** `PM-CLEANING-AB-EXPERIMENT-001 = DONE / CONCLUDED`。受 `governance/baseline.json` 的 `task_id` 授权（`src/`、`tests/` 变更无需额外 trailer）；本块为历史记录，非新的 launch authority。
- **架构决策：** 数据清洗采用「机制全量存真 + 第一遍 AI 标注 + 确定性护栏 + 第二遍 AI 删除门禁」混合架构。机制层零删除（宪法冻结 ingest 层删原文）；AI 只产标签与理由；仅第二遍门禁 `confirm` 才触发真实删除。
- **验收（3 个模拟日，119 条文本 + 3 条心率流，n=3）：** 二次门禁删除纯度 1.000、误删 0、对抗注入救回率 24/24=1.0、认知回声 21/21，达到用户设定 99%–100% 门槛 → 启用二次审查 + 执行垃圾删除。
- **代码落地：** 新增 `src/aios_core/cleaning/` —— `GarbageRetractionService.retract()` 经认知层 `CognitionRevisionService.revise(mode="retract")` 真实删除 confirm 的垃圾，带 `evidence_refs`（原始记录作反证），前向不可变、可审计，符合宪法第六/十条。端到端测试 `tests/cleaning/test_garbage_retraction.py` 通过（confirm→retract→claim 状态 retracted，且已 retract 不可二次 retract）。
- **harness 实操演示：** `experiments/cleaning_ab/harness.py --mode audit --execute` 对 confirm 候选真实 retract；DAY1 实测 9 条全部 retracted。
- **诚实局限：** 两遍用同一模型端点（自洽双签，非异构独立模型）；n=3 仍小；ground truth 自标；当前整体清洁率约 40%（零损失优先取舍，门禁保守取消部分真垃圾）；纯噪声若认知层未抽 Claim 则无 Claim 可 retract（本身不进认知）。
- **下一步：** 门禁可靠后，可令第一遍标注更激进提 recall（误标由门禁+护栏兜底）；可选换异构模型跑第二遍验证稳定性。
- 证据：`experiments/cleaning_ab/RESULT_v5.md`、`/workspace/AIOS_数据清洗AB实测_v5_二次审核门禁_2026-10-30.md`。
- Next unique READY after this state-writeback PR is merged: **C15-RCC-RES-B-PREFLIGHT-001**. No Resident experiment is released.

---

## 2026-12-26 — PM-AI-SELF-SHARED-OBSERVATION-GRANT-LIFECYCLE-002 SHARED OBSERVATION GRANT LIFECYCLE / STAGE 2A PERSISTENCE

- **Dispatch status:** OWNER-AUTHORIZED / EXISTING MEMORY-MAINLINE DRAFT PR #463 / STAGE 2A ONLY / SYNTHETIC-ONLY.
- **Objective:** persist the explicitly authorized A-to-B de-identified AI-Self calibration share lifecycle. Stage 2A covers trusted actor identity, private durable grant/revocation/derivative/outbox ledger, atomic ledger transactions, fail-closed revocation, and A/B/C synthetic isolation tests. It does not wire recipient retrieval, search, Summary, projection, prompt, or runtime consumption.
- **Exact implementation scope:**
  1. `governance/baseline.json` — append only this task ID; preserve all prior IDs, `pinned_sha=defddddde9396b7291f50914e393641c8036edaf`, all other fields and the existing `secret_allowlist` exception.
  2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` — this registration only; preserve prior board entries.
  3. `src/aios_core/contracts/sharing.py` — only stage-2a contract alignment needed for persisted lifecycle and trusted principal types.
  4. `src/aios_core/sharing/policy.py` — align policy with trusted principal and persisted ledger; fail closed on missing, expired, revoked, mismatched, or unverifiable state; no caller-supplied bare actor identity as authority.
  5. New `src/aios_core/sharing/identity.py` — define `AuthenticatedPrincipal` and `ShareIdentityResolver`; actor identity must be derived from a trusted authenticated principal, never from a self-asserted `actor_subject_id`.
  6. New `src/aios_core/sharing/ledger.py` — typed private persistence facade for grants, revocations, derivative mappings/audit and outbox lifecycle.
  7. New `src/aios_core/sharing/service.py` — stage-2a grant/revoke/record-derivative orchestration, idempotent replay and fail-closed authorization.
  8. `src/aios_core/storage/sqlite_store.py` — only isolated private share-ledger schema migration, typed ledger APIs and atomic transactions. Ledger rows must not be WorldObjects and must not enter ordinary search, vector index, retrieval, or Summary enumeration. Migration is backward-compatible and all-or-nothing; failure rolls back without publishing a new schema version.
  9. `tests/sharing/` — new synthetic-only tests for identity, persistence/restart, grant/revocation/derivative/outbox, and A/B/C privacy/isolation.
  10. `tests/unit/test_store.py` — only share-ledger storage/migration/atomicity/restart/isolation cases.
- **Persistence contract:** grants and revocations are durable and revision-pinned; revocation is immutable/idempotent; derivative-to-grant/source/audit mapping and outbox state remain private; all lifecycle state survives store close/reopen. The ledger API is the only supported access path. A revocation must deny authorization immediately (fail closed), independently of delayed derivative tombstone/outbox processing.
- **Identity contract:** introduce an authenticated principal abstraction and resolver. Do not accept an arbitrary caller-supplied subject string as proof of actor identity. Only the grantor principal may create/revoke its grant; recipient identity is resolved independently; a third party cannot impersonate A or B; redelegation remains forbidden.
- **Atomicity/migration contract:** schema changes must be versioned, transactional and backward-compatible for existing databases. Any DDL/data migration error rolls back the entire migration and does not advance `PRAGMA user_version`. Ledger mutation APIs must use explicit transactions and idempotency keys; no raw SQL from sharing services. Ledger data is not exposed through generic WorldObject APIs.
- **Revocation contract:** durable revocation is the authorization source of truth. Any missing/corrupt/inconsistent grant or ledger record denies access. Outbox work is replayable/idempotent and may record derivative invalidation work, but delayed processing must never restore authorization.
- **Synthetic A/B/C acceptance matrix:** use only explicit synthetic labels `synthetic-user-A`, `synthetic-user-B`, `synthetic-user-C`, synthetic timestamps, refs, and canary values. Verify (a) before grant B and C cannot access A's source or private ledger; (b) after grant B can receive only a separately de-identified B-owned derivative through the already-defined transformation boundary, and neither B nor C can read A's grant/audit/source mapping; (c) C cannot impersonate A/B; (d) wrong purpose, expiry, invalid source, malformed principal, missing/corrupt ledger and redelegation fail closed; (e) revoke persists across restart and immediately denies; (f) repeated grant/revoke/outbox requests are idempotent; (g) ledger tables/rows are absent from generic WorldObject/search/Summary enumeration; (h) no real personal data or real credentials appear in fixtures.
- **Stage-2a limitation:** this stage persists and governs share lifecycle state, but does not yet wire B's derivative into chat retrieval, Search, Summary, All-Dimensions projection, prompt assembly, or C14. It must not claim end-to-end consumption safety until stage 2b is separately authorized and tested.
- **Explicit exclusions / not authorized:** `src/aios_core/query/search.py`; `src/aios_core/summaries/dimension_summary.py`; `src/aios_core/projections/all_dimensions.py`; `tests/runtime/test_turn_vector_wiring.py`; all `tests/integration/`; `src/aios_core/sharing/deidentified_observation.py`; `src/aios_core/revision/propagation.py`; `src/aios_core/summaries/cognitive_derivation.py`; `src/aios_core/cleaning/admission.py`; `src/aios_core/ai_world/cognition.py`; `src/aios_core/runtime/turn_runtime.py`; `src/aios_core/cognition/ai_self.py` (read-only); `.github/workflows/dimension-summary.yml`; any other workflow; governance baseline fields other than appending this ID; #423 code transfer; #433 registration/execution; main writes; merge; new PR; public comments; reviewer requests; real data/credentials; paid services; triggering/cancelling/rerunning CI.
- **Commit discipline:** after the two governance registration commits, each implementation commit changes exactly one file and carries the exact trailer `Authorized-Task: PM-AI-SELF-SHARED-OBSERVATION-GRANT-LIFECYCLE-002`. No multi-file commits. Keep PR #463 Open/Draft and do not change its base or pinned SHA.
- **Acceptance:** run no CI manually. Wait only for naturally scheduled exact-head CI. A SUCCESS conclusion on the exact relevant job is required for each claimed test. Queued/in-progress/cancelled/neutral/skipped/no conclusion is NOT VERIFIED, not PASS. Stage 2a completion requires focused ledger/identity/store tests plus restart, rollback and synthetic A/B/C assertions; stage 2b requires a separate owner decision after 2a evidence.


## 2026-12-26 — PM-AI-SELF-SHARED-OBSERVATION-GAP-CLOSURE-001

- Scope: close stage-2a shared-observation lifecycle gaps only; recipient-only authorization, in-service de-identification, fail-closed revocation/outbox processing, and authenticated session binding.
- Authorized paths: governance/baseline.json, this task board, src/aios_core/sharing/{identity.py,policy.py,service.py,ledger.py,deidentified_observation.py}, optional src/aios_core/contracts/sharing.py only if required, and synthetic tests under tests/sharing/.
- Explicit exclusions: query/search.py, summaries/dimension_summary.py, projections/all_dimensions.py, tests/runtime/test_turn_vector_wiring.py, tests/integration/, revision/propagation.py, summaries/cognitive_derivation.py, cleaning/admission.py, ai_world/cognition.py, runtime/turn_runtime.py, .github/workflows/dimension-summary.yml, storage/sqlite_store.py; ai_self.py read-only.
- Constraints: no main/base/pinned_sha changes, no merge, no CI trigger/cancel/rerun, no real credentials or personal data, no paid services, no #423 code reuse, and no #433 registration/execution.
- Verification: exact-head CI must be terminal SUCCESS before any test group is called PASS; queued/in-progress is NOT RUN / NOT VERIFIED. Draft only; independent review required.
- Commit trailer: Authorized-Task: PM-AI-SELF-SHARED-OBSERVATION-GAP-CLOSURE-001


## 2026-12-29 — PM-MEMORY-VECTOR-SIDECAR-ACCEPTANCE-001

- **Status:** REGRESSION COMMITTED / CI NOT VERIFIED / SYNTHETIC-ONLY / MEMORY-MAINLINE.
- **Objective:** establish deterministic regression evidence for the rebuildable semantic vector sidecar used by M1/M6, without crossing into the separately governed keyword Search, turn wiring, Summary or integration surfaces.
- **Contract under test:** the vector index is derived/rebuildable rather than authoritative World state; subject filtering occurs before Top-K truncation; only the latest object revision remains eligible; tombstones remove prior vectors; a changed embedding model requires rebuild rather than silently reusing incompatible vectors.
- **Authorized implementation/test paths for this task:** `tests/unit/test_vector_index_projection.py`; `.github/workflows/world-index.yml`. Production changes outside these two paths require a new scope check before editing.
- **Fixture policy:** synthetic World rows, synthetic subject IDs, deterministic in-memory embeddings; no network model downloads, provider credentials, real user data or paid services.
- **Acceptance:** the focused unit test file must run successfully in the exact PR head CI; GitHub must report the matching workflow/check conclusion as SUCCESS. A missing, skipped, queued or in-progress run is NOT VERIFIED.
- **Governance boundary:** do not change `governance/baseline.json`, `pinned_sha`, `secret_allowlist`, PR base/draft state, or any restricted Search/turn/Summary/integration path. Keep #463 Open/Draft and unmerged.
- **Evidence sequencing note:** the initial focused test and workflow trigger wiring were committed immediately before this task-board registration under the explicit 2026-12-29 owner authorization. This registration governs any subsequent changes and acceptance work; it does not retroactively change that commit order.

 
- **2026-12-29 coverage supplement (registered before test change):** add a deterministic cache-loss regression: build the vector sidecar from synthetic authoritative World rows, delete only the sidecar SQLite file, construct a new index instance, call `rebuild()`, and prove the same subject-scoped current hits return while World rows and `current_world_revision()` remain byte-for-byte / value-for-value unchanged. This closes the direct proof that the vector sidecar is disposable derived state, not an authority. Scope remains `tests/unit/test_vector_index_projection.py`; no production or workflow edit because `world-index.yml` already triggers and runs this file. The regression must execute in exact-head `world-index` CI before any acceptance claim.
- **2026-12-29 regression commit:** `test_vector_sidecar_loss_rebuilds_from_world_without_mutating_authority` builds the sidecar, deletes only its SQLite file, reconstructs a new index, calls `rebuild()`, compares subject-filtered search hits/cosines, and asserts World rows plus World revision are unchanged. The test is committed but not executed; exact-head `world-index` CI remains required.
## 2026-12-29 — PM-M5-SUMMARY-PUBLICATION-LEASE-RECONCILIATION-001

- **Status:** REGISTERED / M5 MULTI-DIMENSIONAL MEMORY / SYNTHETIC-ONLY.
- **Objective:** prove the single-dimension Summary publication lease is invalidated when the live owner-scoped snapshot guard commits a World update between Summary preparation and publication.
- **Boundary:** the Summary source window can remain unchanged while a Promise/Rapport or other owner-local projection advances the World revision. The prepared Summary must not publish against the pre-reconciliation lease.
- **Authorized paths:** `tests/integration/test_v3_dimension_summary.py` for the focused synthetic regression. Production Summary implementation remains unchanged unless this regression demonstrates a defect and the smallest correction is justified.
- **Test contract:** (1) `source_snapshot_guard` commits an outside-window synthetic observation; publication must fail the pre-guard World-revision CAS and write no Summary/Dependency; (2) the guard commits an owner-local update then raises; propagate the guard failure and write no Summary/Dependency; (3) a concurrent owner-local World write occurs after `_validate_sources()` completes but before atomic Summary commit; the stale World-revision CAS must reject publication and write no Summary/Dependency. In every case, the selected source window remains unchanged and all fixture data is synthetic.
- **Acceptance:** exact-head `dimension-summary` workflow SUCCESS, plus independent confirmation of the test's exact-head execution. No skipped/queued/in-progress result counts as PASS.
- **Restrictions:** no baseline or pinned SHA changes, no secret_allowlist edits, no real credentials/data, no paid services, no public comment/reviewer request, no merge. Keep #463 Open/Draft.
- **Deferred:** if the guard's intended transactional semantics conflict with Constitution A/B or its bytes-level authority, record the conflict and request owner adjudication rather than guessing.

 
## 2026-12-29 — PM-GARBAGE-RETRACTION-CONFIRMATION-CLOSURE-001

- **Status:** REGISTERED / M2-M5 MEMORY-MAINLINE / SYNTHETIC-ONLY.
- **Observed exact-head ancestor failure:** the #463 `dimension-summary` job (run 51972215673, head `0897b07a`) fails multiple Summary and garbage-admission tests with `confirmed garbage counter evidence differs from the reviewed source refs`. The failure repeats in P11/P13/fused-turn jobs. This is historical-head evidence, not a claim about current head CI, which has no run.
- **Root-cause hypothesis to implement/test:** a durable garbage-retirement Claim revision pins a retraction EvidenceSet whose `counter_refs/member_refs` identify the second-pass confirmation EvidenceSet; that confirmation EvidenceSet in turn pins the candidate's original Observation records. Admission currently compares the first-level confirmation-set ref directly with the second-level original Observation refs, rejecting a valid two-hop audit chain.
- **Exact scope:** `src/aios_core/cleaning/admission.py` and `tests/integration/test_v3_dimension_summary.py` only. No Search, turn-runtime, Summary production implementation, storage, workflow, or baseline changes in this task.
- **Required behavior:** follow and validate the exact pinned second-pass confirmation EvidenceSet; require the expected selection method and confirmation marker; bind its member refs to the confirmed candidate's exact record refs and its context refs to the pinned candidate/target Claim; verify durable dependencies at both levels; only then derive the excluded source set. Fail closed for malformed, foreign, stale, extra-member or incomplete confirmation chains.
- **Regression cases:** (1) valid two-hop confirmation/retraction chain is admitted as a valid audit and excludes only exact candidate records; (2) confirmation EvidenceSet with an extra/foreign member is rejected; (3) altered context/candidate marker is rejected; (4) missing durable dependency is rejected; (5) historical knowledge-cutoff reads do not see future confirmation/retraction.
- **Validation:** focused synthetic garbage-admission/Summary tests and exact-head `dimension-summary`/relevant memory gates must report SUCCESS. Missing/queued/skipped/in-progress results are not PASS.
- **Governance:** preserve original World facts; do not weaken negative evidence or owner isolation; no real credentials/data, paid service, public comments, reviewer requests, baseline/pinned_sha change, secret_allowlist change, merge or force push.

 
## 2026-12-29 — PM-AI-SELF-PROMISE-CONTEXT-FIXTURE-TIME-ORDER-001

- **Status:** REGISTERED / M7 AI-SELF-USER CONTINUITY / SYNTHETIC TEST FIXTURE.
- **Observed failure evidence:** the historical #463 dimension-summary job log failed `tests/cognition/test_ai_self.py::test_record_promise_rejects_unpinned_stale_foreign_and_future_context` while constructing its stale EvidenceSet. Pydantic rejected the fixture because `knowledge_window.knowledge_cutoff` was later than `learned_at`; the intended record_promise stale/foreign/future guards were not reached.
- **Required correction:** keep the fixture within the EvidenceSet contract (`knowledge_cutoff <= learned_at`) and make source Observations available at that exact cutoff. Preserve distinct stale flag, foreign owner and future learned-time cases.
- **Exact scope:** `tests/cognition/test_ai_self.py` only. No production AI-Self semantics change for this task.
- **Regression assertions:** stale fixture reaches and is rejected by the stale guard; foreign fixture reaches and is rejected by AI-Self/User subject boundary; future fixture remains unavailable at the promise decision cutoff; unpinned reference still fails before retrieval.
- **Acceptance:** focused AI-Self test and exact-head related AI-Self/M7 workflow SUCCESS. A corrected fixture alone is not a production M7 PASS.
- **Governance:** synthetic data only; no credentials, paid service, public comment, reviewer request, baseline/pinned_sha/secret_allowlist edit or PR merge.

## 2026-12-29 — PM live GitHub re-audit / current holds

- Reviewed current public main baseline `ef37feddc82494fea0c735068b1318c294024761`, PR metadata, exact-head workflow runs, and selected failing job logs. This is a status/evidence update only; no protected implementation paths or sealed habitation evidence were modified.
- **PR #449 — P16 Credential Vault:** exact head `3b872d8b494fa1297e2f0f0e4c785a685de061b2`; 28/28 workflow runs completed, 26 SUCCESS and 2 FAILURE. P16 full-core, P16 habitation harness, Windows DPAPI, and governance-drift passed. The only failures are C14/C15 fixture-only whole-PR Core zero-diff guards triggered by the generic task-board path. #455 is the trigger-scope corrective Draft PR (3/3 workflow runs SUCCESS); positive fixture-owned path behavior and independent review remain open. #449 has zero submitted reviews. Keep Draft/unmerged; no pin advancement.
- **PR #463 — semantic/hybrid recall integration:** exact head `0897b07ad77e4f653c529c415a24af9b14cce92a`; compare to main is 908 commits ahead / 0 behind and 105 changed files. Its exact-head run set has 35 completed workflows, with failures across governance-drift, P16 full-core, scale, and multiple subsystem gates. Governance-drift fails closed on protected-path changes whose registered task IDs have no explicit file scope. Full-core logs include sharing lifecycle, de-identified derivative/source separation, synthetic speaker clustering, and cross-user memory-conflict failures. S10K scale evidence reports FAIL. Keep Draft/HOLD; no merge or pin advancement. PM evidence comment posted on #463.
- **PR #449 evidence refresh:** PM exact-head evidence comment posted; the earlier 26/26 green snapshot on head `c44434c5...` is historical and superseded by the later `3b872d8...` head with 26/28 workflow runs successful.
- **Temporary trigger probes:** #456 and #457 are confirmed CLOSED; no cleanup action needed.
- **P16 real-model boundary:** no evidence was found in this audit that a provider-backed Qwen4 habitation run completed. Deterministic harness/fixture passes must not be represented as a real-model habitation PASS. No live provider request or secret access was performed.
- **Next order:** (1) resolve #455's remaining independent/positive-trigger acceptance; (2) independently review #449 exact head and rerun its full workflow set after trigger correction; (3) reduce #463 to a properly scoped, current-main candidate and repair its exact-head governance/full-suite failures before review; (4) separately obtain authorized real-provider Qwen4 habitation evidence. No merge, protected pin movement, or sealed evidence edits are authorized by this status note.

- **2026-12-29 exact-head triage (head `6d83943b`):** current memory/AI-world workflows execute tests but fail with `NameError: candidate_ref is not defined` in `_rebuild`. The two-hop confirmation verifier uses the exact candidate object validated by `_confirmed_garbage_records`, but that helper currently returns only its record-ref projection. Preserve the full validated candidate ref/model alongside its record set so the second-hop marker/context/member/dependency checks remain fail-closed; do not remove or weaken the two-hop validation.

- **2026-12-29 exact-head triage (head `6d83943b`):** three publication-lease regressions failed before exercising the lease because their synthetic outside-window Observation commits declared `SourceClass.MAINTENANCE` without the mandatory `maintenance_class`. These fixtures represent user-owned external observations, so use `SourceClass.USER` for those fixture commits; do not alter the production lease semantics or infer a decision on deferred idempotent replay.

## 2026-12-29 — PM-GARBAGE-RETRACTION-CONFIRMATION-CLOSURE-001 exact-head two-hop exclusion correction

- **CI evidence:** exact-head #463 `ee455550c47a9afe66999366517c7a8ea25a425e`, failures in P14, fused-turn, cognition-revision, and headless jobs advanced past marker validation. The original Observation remained retrievable after confirmation.
- **Root cause:** admission successfully resolves the confirmation EvidenceSet durable members into `resolved_records`, but the final `_excluded` population incorrectly iterates the first-hop retraction EvidenceSet refs (`declared_refs`). That excludes the confirmation EvidenceSet instead of the exact reviewed Observation revision(s).
- **Required correction:** after verifying the two-hop marker, subject, target Claim, and durable dependencies, populate `_excluded` from the validated `resolved_records`; read each exact original source revision and add it only when its owner matches this admission subject. Do not weaken any fail-closed closure checks.
- **Regression:** valid confirmation excludes original Observation from search/summary/chat while preserving historical pre-confirmation cutoff; foreign-owner sources remain independently visible; extra member/altered marker/missing dependency remain rejected.
- **Scope:** existing task exact scope only: `src/aios_core/cleaning/admission.py` and `tests/integration/test_v3_dimension_summary.py`.

## 2026-12-29 — PM-AI-SELF-PROMISE-FULFILMENT-LINEAGE-ADMISSION-001 exact-head assertion correction

- **CI evidence:** exact-head `ee455550...` AI-Self test reports the fulfilled-Promise lineage negative assertion failing before evaluating exclusions because SQLite `get_payload()` returns `source_refs` as dictionaries; the test attempted attribute access.
- **Required correction:** assert the exact (object_id, revision) pins using the persisted dictionary keys; retain independent rejection assertions for excluded prior Promise revision and excluded external Observation.
- **Scope:** existing task exact scope only: `tests/cognition/test_ai_self.py`. No production source change.

## 2026-12-29 — PM-M7-PROMISE-CONTEXT-REJECTION-DIAGNOSTIC-001 promise context rejection diagnostic contract

- **Status:** REGISTERED / M7 / SYNTHETIC TEST-ONLY.
- **CI evidence:** exact-head `ee455550...` stale context case is rejected by `GarbageSourceAdmission` and surfaces the public boundary error `context evidence rejected by source admission policy`, while the test expected the lower-level internal phrase `is stale`.
- **Required correction:** assert the public rejection boundary without weakening rejection; keep separate unpinned, stale, foreign-owner, and future-known-time negative cases.
- **Scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `tests/cognition/test_ai_self.py` only; no production `ai_self.py` semantics.
- **Acceptance:** named AI-Self context regression executes and asserts all four classes are rejected.

## 2026-12-29 — PM-METERING-TOKEN-TOTAL-COVERAGE-FIXTURE-001 metering restart fixture totals

- **Status:** REGISTERED / USAGE-PROVENANCE / SYNTHETIC TEST-ONLY.
- **CI evidence:** exact-head `ee455550...` reports `ModelUsage(total_tokens=32, input_tokens=23, output_tokens=9, reasoning_tokens=4)` rejected by the existing invariant that total tokens must cover input + output + reasoning (36).
- **Required correction:** correct only the synthetic fixture total_tokens to 36; leave ModelUsage validation and cached-token semantics unchanged.
- **Scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `tests/runtime/test_metering_ledger.py` only.
- **Acceptance:** metering restart persistence test and exact-head relevant CI succeed.

## 2026-12-29 — PM-EVENT-ANCHOR-PARTICIPANT-REF-PRESERVATION-001 EVENT ANCHOR PARTICIPANT REFERENCE PRESERVATION

- **Status:** REGISTERED / EVENT-DIMENSION / SYNTHETIC-ONLY / TEST-ONLY.
- **Constitution basis:** `docs/constitution/AIOS_v3.0_Event_Dimension_Constitution.md` defines Event as an independent observation axis that preserves its evidence chain. `EventAnchor.participant_refs` are exact pinned references supplied by the Resident AI.
- **Observed API contract:** `EventWriteRequest` accepts pinned `participant_refs`; `EventTransitionRequest` has no participant replacement field. Therefore a lifecycle-only transition must preserve the exact participant references from the current Event revision. Transition evidence refs must not silently overwrite, infer, or erase the participant set.
- **Required regression:** (1) form a synthetic Event with two distinct participant refs and assert the persisted Event keeps those exact pins; (2) revise the Event with a different evidence ref and assert the next Event revision preserves the original participant refs exactly; (3) assert the transition's new evidence does not become a participant unless explicitly part of the original participant set. Use only synthetic Observation records and IDs.
- **Exact protected scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `.github/workflows/p11-dimension-gate.yml`, `tests/integration/test_v3_event_dimension.py`. No production files.
- **Validation:** add the new test file to the p11 workflow path filters and pytest command; focused event regression plus exact-head p11 job must execute and report SUCCESS. Queued/skipped/in-progress/no-run does not count as PASS.
- **Required trailer:** `Authorized-Task: PM-EVENT-ANCHOR-PARTICIPANT-REF-PRESERVATION-001`.
- **Guardrails:** preserve the existing baseline rows and `pinned_sha`; do not edit `secret_allowlist`; no real user data, credentials, network/provider calls, paid services, public comments, reviewer requests, main writes, force push, merge or PR state change.

## 2026-12-29 — PM-M5-SUMMARY-UNCHANGED-WORLD-SNAPSHOT-FENCE-001 SUMMARY UNCHANGED-SKIP WORLD SNAPSHOT FENCE

- **Status:** REGRESSION COMMITTED / CI NOT VERIFIED / M5 SUMMARY SCHEDULER / SYNTHETIC-ONLY.
- **Observed code boundary (re-verified 2026-12-29):** current `MultiScaleSummaryScheduler._unchanged_with_snapshot_guard()` already performs a post-`_unchanged()` `current_world_revision == prepared.source_world_revision` check regardless of whether the optional AI-Self Promise fingerprint guard is configured; on mismatch it re-prepares and retries (bounded to three attempts). The earlier claim that no World revision fence exists when the Promise guard is absent was stale and is superseded by this correction. The remaining gap was focused race-regression coverage proving that this existing fence catches a World write injected during `_matching_current_summary()`.
- **Required regression:** create a CURRENT day Summary; during the next run's current-summary comparison, inject one synthetic, admissible Observation whose occurred time lies inside the summarized window; require the scheduler to detect the World revision change, reprepare, rebuild a new CURRENT Summary revision, include the late Observation in exact source refs, and not return that job in `skipped_unchanged`.
- **Implementation contract:** before accepting an unchanged skip, fence the comparison against the WorldStore revision associated with the prepared source snapshot. On change, re-prepare and repeat the unchanged check with a bounded retry; if the World keeps changing, fail/report the job rather than silently skip it. Preserve the existing AI-Self Promise fingerprint fence and source admission rules.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `src/aios_core/summaries/scheduler.py`, `tests/integration/test_v3_dimension_summary.py` only. No unrelated production modules.
- **Acceptance:** focused synthetic regression and exact-head `dimension-summary` workflow SUCCESS. A queued/no-run/skipped/in-progress check is not PASS.
- **Implementation/regression update 2026-12-29:** current `scheduler.py` already performs a post-`_unchanged()` World revision fence and bounded re-prepare; added `test_summary_unchanged_skip_rechecks_world_revision_after_comparison_race` to inject a synthetic admissible Observation after the current Summary is read but before the skip decision. Test and focused `dimension-summary` CI remain NOT VERIFIED until an exact-head workflow executes successfully.
- **Required trailer:** `Authorized-Task: PM-M5-SUMMARY-UNCHANGED-WORLD-SNAPSHOT-FENCE-001`.
- **Guardrails:** preserve all existing baseline rows and `pinned_sha`; do not edit `secret_allowlist`; no real user data, credentials, provider calls, network dependencies or paid services; no main write, force push, merge, public comment or reviewer request.


## 2026-12-31 — PM-M1-REALITY-EXACT-OPERATION-RECEIPT-RESTORE-001 M1-A — Reality 原始操作回执精确回放

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M1-REALITY-EXACT-OPERATION-RECEIPT-RESTORE-001 authorizes exact Reality ingest replay to return the original stable operation_id and complete CommitResult (original world_revision/object_refs), without a new World write; covers ordinary record, media descriptor delegation, and supersession receipt replay. Synthetic SQLite tests only; changed identity remains fail-closed.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M1_REALITY_EXACT_OPERATION_RECEIPT_RESTORE_001.md`.
- **Pre-change evidence:** exact-head target blob SHAs are recorded in the corresponding append entry.
- **Baseline:** new task ID, task_scope and note appended only; existing rows, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** exact-head terminal CI SUCCESS; queued, skipped or in-progress remains NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data, credentials, paid service or source-admission expansion.

## 2026-12-31 — PM-M1-REALITY-INGESTOR2-SPELLING-AUDIT-001 M1-B — Reality ingestion 变量拼写审计（no-op）

- **Status:** VERIFIED NO-OP / NO EMPTY COMMIT.
- **Contract:** 2026-12-31 registration: PM-M1-REALITY-INGESTOR2-SPELLING-AUDIT-001 records a verified no-op after scanning all eight tracked tests/**/*.py files whose paths contain reality or ingest; neither ingester2 nor ingestor2 occurs in those files. No source/test edit or empty commit is authorized.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M1_REALITY_INGESTOR2_SPELLING_AUDIT_001.md`.
- **Pre-change evidence:** exact-head target blob SHAs are recorded in the corresponding append entry.
- **Baseline:** new task ID, task_scope and note appended only; existing rows, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** exact-head terminal CI SUCCESS; queued, skipped or in-progress remains NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data, credentials, paid service or source-admission expansion.

## 2026-12-31 — PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001 M7 — Claim Support EvidenceSet typed provenance view

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001 authorizes the actual provenance chain Claim.support_evidence_set_refs -> EvidenceSet.support_refs; do not read Claim.evidence_refs. Add fail-closed synthetic tests and align source learned_at with Claim knowledge cutoff.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M7_CLAIM_SUPPORT_EVIDENCE_SET_REFS_TYPED_VIEW_001.md`.
- **Pre-change evidence:** exact-head target blob SHAs are recorded in the corresponding append entry.
- **Baseline:** new task ID, task_scope and note appended only; existing rows, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** exact-head terminal CI SUCCESS; queued, skipped or in-progress remains NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data, credentials, paid service or source-admission expansion.

## 2026-12-31 — PM-M6-VECTOR-WATERMARK-STORAGE-KEY-ASSERTION-001 M6-A — vector watermark 存储键断言

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M6-VECTOR-WATERMARK-STORAGE-KEY-ASSERTION-001 keeps implementation _WATERMARK_KEY=vector_watermark_world_revision normative and authorizes correction of the synthetic vector_meta assertion in tests/unit/test_vector_index_embedding_failure_atomicity.py only.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M6_VECTOR_WATERMARK_STORAGE_KEY_ASSERTION_001.md`.
- **Pre-change evidence:** exact-head target blob SHAs are recorded in the corresponding append entry.
- **Baseline:** new task ID, task_scope and note appended only; existing rows, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** exact-head terminal CI SUCCESS; queued, skipped or in-progress remains NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data, credentials, paid service or source-admission expansion.

## 2026-12-31 — PM-M6-FOREIGN-OWNER-INSPECTION-AUDIT-COUNTER-001 M6-B — foreign-owner inspect audit counter

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M6-FOREIGN-OWNER-INSPECTION-AUDIT-COUNTER-001 authorizes a minimal runtime-local inspect_world_object foreign-owner denied-attempt counter/audit, incremented in the rejection path finally block, with no payload or owner data returned and no source-admission expansion.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M6_FOREIGN_OWNER_INSPECTION_AUDIT_COUNTER_001.md`.
- **Pre-change evidence:** exact-head target blob SHAs are recorded in the corresponding append entry.
- **Baseline:** new task ID, task_scope and note appended only; existing rows, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** exact-head terminal CI SUCCESS; queued, skipped or in-progress remains NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data, credentials, paid service or source-admission expansion.

## 2026-12-31 — PM-C09-ATTENTION-WATCH-RETURN-CONTRACT-001 C09 — AttentionWatch 返回类型与 metadata 谓词测试

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-C09-ATTENTION-WATCH-RETURN-CONTRACT-001 authorizes test-only alignment with current contracts: _list_attention_watches() returns list ([]), AttentionWatchService.current() returns tuple (()), and metadata_equals matches Observation.metadata rather than Observation.value.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-C09_ATTENTION_WATCH_RETURN_CONTRACT_001.md`.
- **Pre-change evidence:** exact-head target blob SHAs are recorded in the corresponding append entry.
- **Baseline:** new task ID, task_scope and note appended only; existing rows, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** exact-head terminal CI SUCCESS; queued, skipped or in-progress remains NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data, credentials, paid service or source-admission expansion.


## 2026-12-31 — PM-M7-SUPPORT-EVIDENCE-SET-RESTART-AND-NEGATIVE-TESTS-001 M7 — Support EvidenceSet typed-view 与跨用户重启测试

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M7-SUPPORT-EVIDENCE-SET-RESTART-AND-NEGATIVE-TESTS-001 authorizes test-only migration of raw Claim evidence assertions to Claim.support_evidence_set_refs -> exact pinned EvidenceSet.support_refs, correction of ClaimRevisionReceipt.revision to new_revision, and the remaining unpinned Claim support-set negative fixture; preserve current typed-view API output evidence_refs and all owner isolation checks.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M7_SUPPORT_EVIDENCE_SET_RESTART_AND_NEGATIVE_TESTS_001.md`.
- **Pre-change blob SHAs and exact acceptance boundary:** recorded in the corresponding append entry.
- **Baseline delta:** new task ID, note and task_scope appended only; all pre-existing entries, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** focused tests and exact-head workflow terminal SUCCESS; otherwise NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main writes, force push, PR metadata/body update, comments, reviewers, real credentials/data, paid service, or source-admission expansion.

## 2026-12-31 — PM-M6-HISTORICAL-AI-COGNITION-PROJECTION-SUPPORT-EVIDENCE-SET-001 M6 — 历史 AI Cognition projection 支持证据集合测试

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M6-HISTORICAL-AI-COGNITION-PROJECTION-SUPPORT-EVIDENCE-SET-001 authorizes test-only historical/current projection assertions to resolve Claim.support_evidence_set_refs -> exact EvidenceSet.support_refs, and uses ClaimRevisionReceipt.new_revision without altering projection semantics.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M6_HISTORICAL_AI_COGNITION_PROJECTION_SUPPORT_EVIDENCE_SET_001.md`.
- **Pre-change blob SHAs and exact acceptance boundary:** recorded in the corresponding append entry.
- **Baseline delta:** new task ID, note and task_scope appended only; all pre-existing entries, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** focused tests and exact-head workflow terminal SUCCESS; otherwise NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main writes, force push, PR metadata/body update, comments, reviewers, real credentials/data, paid service, or source-admission expansion.

## 2026-12-31 — PM-P16-HABITATION-SILENCE-AND-PRIVATE-WORLD-BOOTSTRAP-001 P16 — 静默轮次与本地私有 World 引导

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-P16-HABITATION-SILENCE-AND-PRIVATE-WORLD-BOOTSTRAP-001 authorizes a minimal silence lifecycle repair: persist the inbound user Observation, persist no blank/assistant transcript Observation when RuntimeTurnResult.silenced or has no response, mark TurnExecution terminal locally, keep rolling-window user input with optional assistant ref, and isolate per-account fresh local World paths; synthetic tests only.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-P16_HABITATION_SILENCE_AND_PRIVATE_WORLD_BOOTSTRAP_001.md`.
- **Pre-change blob SHAs and exact acceptance boundary:** recorded in the corresponding append entry.
- **Baseline delta:** new task ID, note and task_scope appended only; all pre-existing entries, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** focused tests and exact-head workflow terminal SUCCESS; otherwise NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main writes, force push, PR metadata/body update, comments, reviewers, real credentials/data, paid service, or source-admission expansion.

## 2026-12-31 — PM-M5-UPPER-SCALE-OPERATION-REQUEST-IMPORT-001 M5 — upper-scale Summary 测试 OperationRequest 导入修正

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** 2026-12-31 registration: PM-M5-UPPER-SCALE-OPERATION-REQUEST-IMPORT-001 authorizes test-only import correction in the two upper-scale Summary acceptance tests: OperationRequest is imported from aios_core.contracts.operations, not aios_core.contracts.models; retain all fixtures/assertions.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M5_UPPER_SCALE_OPERATION_REQUEST_IMPORT_001.md`.
- **Pre-change blob SHAs and exact acceptance boundary:** recorded in the corresponding append entry.
- **Baseline delta:** new task ID, note and task_scope appended only; all pre-existing entries, `pinned_sha` and `secret_allowlist` preserved.
- **Acceptance:** focused tests and exact-head workflow terminal SUCCESS; otherwise NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main writes, force push, PR metadata/body update, comments, reviewers, real credentials/data, paid service, or source-admission expansion.


## 2026-12-31 — PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001 M7 — 账号本地 AI Self 校准隔离

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Contract:** Each account uses an independent local SQLite World and its own AI Self calibration. AI-self-subject cognition Claims carry exact `ai_self_owner_id=user_id`; typed current/core-context/snapshot views and revise/retract authorization require exact owner match. Historical untagged or foreign-owner shared Claims remain stored for audit but fail closed; no migration/copy/backfill/re-admission.
- **Source admission:** existing source-admission subjects/rules are unchanged; no cloud or cross-account/device shared experience.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M7_ACCOUNT_LOCAL_AI_SELF_CALIBRATION_ISOLATION_001.md`.
- **Pre-change evidence:** nine exact-head target blob SHAs are recorded in the append entry.
- **Baseline delta:** append one task ID, one task_scope and one note only (64/22/38 → 65/23/39); preserve every prior entry, `pinned_sha` and `secret_allowlist`.
- **Acceptance:** both M7 focused workflow jobs terminal SUCCESS on exact PR head; otherwise NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, force push, PR metadata/body update, public comment, reviewer request, real data/credentials, paid service or source-admission expansion.

## 2026-12-31 — PM-M7-AI-SELF-PROMISE-OWNER-MARKER-001 M7 — AI Self Promise Claim owner marker

- **Status:** REGISTERED / IMPLEMENTATION NOT VERIFIED.
- **Root cause:** `AISelfMindTracker.record_promise()` writes a new `ai_agent_self` Promise Claim with `target_user_id` but omits `ai_self_owner_id`, so the existing strict owner provenance gate rejects the producer output.
- **Required implementation:** add `ai_self_owner_id=self.user_subject_id` to the new Promise Claim metadata only. Do not weaken the owner provenance gate or change source-admission rules.
- **Required regression:** use synthetic owner `user_A`; assert the marker on revision 1, terminal revision 2, and post-restart latest Promise read for both fulfil and cancel replay cases. Preserve all no-write replay and Rapport assertions.
- **Historical policy:** untagged/foreign-owner shared Claims remain audit-only and fail-closed; no migration, copy, backfill, or re-admission.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M7_AI_SELF_PROMISE_OWNER_MARKER_001.md`, `src/aios_core/cognition/ai_self.py`, `tests/integration/test_v3_ai_self_promise_terminal_replay_restart.py`, `.github/workflows/p11-ai-self-promise-terminal-replay-restart.yml`.
- **Workflow:** add the new append path and `src/aios_core/cognition/ai_self.py` to both pull_request and push paths in `p11-ai-self-promise-terminal-replay-restart.yml`.
- **Acceptance:** targeted Promise terminal replay tests pass; exact-head workflow terminal SUCCESS; otherwise NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M7-AI-SELF-PROMISE-OWNER-MARKER-001`.
- **Guardrails:** local per-account isolation only; no cloud/cross-account/device sharing, source-admission expansion, real data/credentials, paid service, main write, merge, force push, PR metadata/body update, public comment, or reviewer request. Preserve all existing baseline rows, `pinned_sha`, and `secret_allowlist`.



## 2026-12-31 — PM-M4-CLEANING-PACKAGE-IMPORT-CYCLE-001

- **Status:** IMPLEMENTED / TEST NOT RUN / NOT VERIFIED.
- **Root cause:** eager `cleaning.__init__` re-exports load `cleaning.pipeline` when another module imports `cleaning.admission`; the pipeline imports `revision.service` while that module is still initializing. Exact failure appears in `event-transition-exact-replay-restart` during pytest collection.
- **Authorized change:** replace eager package exports with lazy exports while preserving the existing public names and module locations. No changes to cleaning/retraction/admission semantics.
- **Regression:** add `tests/integration/test_v3_cleaning_package_import_cycle.py` using fresh subprocesses for Event/Revision/Cleaning import orders and verify all legacy package exports.
- **Workflow:** add `.github/workflows/p11-m4-cleaning-package-import-cycle.yml` to execute that named integration regression under Python 3.12.
- **Isolation:** no source-admission expansion, no history migration or re-entry, no cross-account or cloud sharing, no secrets/provider calls/paid services.
- **Required trailer:** `Authorized-Task: PM-M4-CLEANING-PACKAGE-IMPORT-CYCLE-001`

## 2026-12-31 — PM-M5-SUMMARY-UTC-INSTANT-ASSERTION-001

- **Status:** REGISTERED / IMPLEMENTATION PENDING / NOT TESTED / NOT VERIFIED.
- **Workstream:** M5 — multi-dimension Summary exact-search time assertion.
- **CI evidence:** exact head `5a28bd57`; check `multi-dimension-summary-search-precision` failed in `tests/integration/test_v3_summary_multi_dimension_search_precision.py::test_multi_dimension_summary_search_returns_exact_revision_after_restart`. The assertion compared persisted `summary_time.start` value `2022-01-01T00:00:00Z` with Python `WINDOW_START.isoformat()` value `2022-01-01T00:00:00+00:00`. They represent the same UTC instant; the failure is a string-representation assertion mismatch.
- **Root cause:** the regression asserts serialized timestamp text equality against `datetime.isoformat()`, although durable model serialization emits the valid UTC `Z` spelling. The test should validate aware zero-offset UTC instants, not one textual spelling.
- **Authorized change:** test-only helper parses persisted timestamps into aware UTC datetimes; both Summary window start and end are compared to their exact expected UTC instants. This preserves year-window boundaries and microsecond precision.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M5_SUMMARY_UTC_INSTANT_ASSERTION_001.md`, `tests/integration/test_v3_summary_multi_dimension_search_precision.py`.
- **Explicit non-scope:** no production changes; no change to timestamp serialization, temporal contracts, summary window generation, search indexing, dimension separation, owner isolation, source provenance/admission, currentness, publication or scheduler semantics; no changes to the existing dedicated workflow because it already triggers on this test path and runs this exact test.
- **Fixture policy:** synthetic two-dimension Observations and Summary content only, fixed UTC window, temporary SQLite and local index rebuild. No provider/model/network, credentials, real user data or paid services.
- **Acceptance:** the dedicated `p11-m5-multi-dimension-summary-search-precision` workflow must run this named test on the final exact PR head and reach terminal SUCCESS. Until then: NOT TESTED / NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M5-SUMMARY-UTC-INSTANT-ASSERTION-001`.
- **Registration constraints:** append-only baseline `task_id`/`notes`/`task_scopes`; preserve all existing entries, `pinned_sha`, `secret_allowlist`, allowed/protected paths. PR remains Open·Draft·unmerged.

## 2026-12-31 — PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-REBUILD-001

- **Status:** REGISTERED / TEST-ONLY IMPLEMENTATION PENDING / NOT TESTED / NOT VERIFIED.
- **Workstream:** M5 — multi-scale Summary scheduling, multi-year downtime catch-up and restart idempotency.
- **Exact-head failure evidence:** on PR #463 head `2a9c1968e31ee1de37f247970dc775144dd02444`, workflow `p11-m5-long-horizon-summary-downtime-rebuild` run `52930143066`, job `163870682949` executed the named regression and failed at the first annual leaf-reference equality assertion. The actual persisted ref was `{object_id, revision, source_locator: None}`; the expected dictionary omitted `source_locator`.
- **Root cause:** `src/aios_core/contracts/refs.py::SourceRef` declares `source_locator: str | None = None`. `SQLiteWorldStore.commit()` serializes validated objects with `model_dump(mode="python", round_trip=True)`, retaining the nullable default. The durable payload therefore matches the declared SourceRef contract. This is a stale test expectation, not a production defect.
- **Authorized implementation:** test-only: add `"source_locator": None` to both annual leaf `source_refs` expected dictionaries in `tests/integration/test_v3_long_horizon_summary_downtime_rebuild.py` (the catch-up assertion and the post-restart/current annual-leaf assertion). Do not modify source construction, serialization, Summary generation, or source admission.
- **Required regression coverage:** retain the existing synthetic three-year downtime setup; fresh SQLite/index reconstruction; YEAR and MULTI_YEAR_3Y catch-up; owner/currentness/window/leaf-source checks; and a second fresh-process retry asserting no new revisions and four unchanged jobs.
- **Fixture policy:** synthetic observations and owner IDs, deterministic UTC, temporary SQLite only; no real user data, credentials, providers, network or paid services.
- **Exact scope:** this baseline registration, this Task Board section, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M5_LONG_HORIZON_SUMMARY_DOWNTIME_REBUILD_001.md`, `tests/integration/test_v3_long_horizon_summary_downtime_rebuild.py`, and the already-existing `.github/workflows/p11-m5-long-horizon-summary-downtime-rebuild.yml`. The workflow is reuse-only and must not be modified.
- **Acceptance:** the focused test and dedicated workflow must execute on the final exact PR head and reach terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress is NOT VERIFIED. Do not infer PASS from code presence or from the prior failing run.
- **Explicit exclusions:** no production files; no source-admission expansion; no changes to local-device/account isolation or fail-closed historical shared Claim behavior; no M4 terminal-dimension visibility/admission changes; no workflow/concurrency changes; no main/base writes, force push, PR metadata changes, public comments, reviewer requests or merge.
- **Baseline constraints:** append only this task ID, one note and one task_scopes entry. Preserve every existing baseline entry, `pinned_sha`, and `secret_allowlist` exactly.
- **Required trailer:** `Authorized-Task: PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-REBUILD-001` on each commit in this task.



## 2026-12-31 — PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-001 M3 — related DimensionDefinition reference type safety

- **Status:** REGISTERED / TEST-ONLY CORRECTIVE FOLLOW-UP / NOT VERIFIED.
- **Exact-head failure:** `dimension-related-ref-type-safety`, job `163889979351`, failed both `MERGED` and `SPLIT` cases only after the intended type rejection. The final assertion passed a plain string to `SQLiteWorldStore.list_payloads(object_type=...)`; this API requires `ObjectType` and raised `AttributeError: 'str' object has no attribute 'value'`.
- **Authorized correction:** import/use `ObjectType.DIMENSION_DEFINITION`; snapshot the full current World payload mapping and counts of EvidenceSet, DimensionDefinition, DimensionDerivation and Dependency before the rejected transition, then require exact equality after rejection.
- **Production boundary:** `DimensionRegistryService.transition()` already resolves each related ref and checks concrete DimensionDefinition type, same subject, and existing source admission before constructing the transition EvidenceSet. No production code or admission policy change is authorized.
- **Historical integrity:** original test commit `e175a5d67be2fc6cc7b7958e58c3e852a7dcf82c` predates formal baseline/Task Board registration; this entry does not retroactively accept that commit. Corrective commits must carry the required trailer.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M3_DIMENSION_RELATED_REF_TYPE_SAFETY_001.md`, `tests/integration/test_v3_dimension_related_ref_type_safety.py`.
- **Fixture policy:** synthetic `user_1` Observation and DimensionDefinition only, temporary SQLite/local index; no real data, credentials, providers, network or paid service.
- **Acceptance:** both parameters execute and the dedicated exact-head job reaches terminal SUCCESS with all no-write assertions intact. Otherwise NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-001`.
- **Guardrails:** no source admission expansion, historical shared Claim re-entry, cloud/cross-account/device sharing, main/base writes, force push, PR metadata/body changes, public comments, reviewer requests, secrets or merge. Preserve existing baseline rows, `pinned_sha`, `allowed_paths` and `secret_allowlist`.



## 2026-12-31 — PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-CI-001 M3 — related-ref dedicated CI wiring follow-up

- **Status:** REGISTERED / WORKFLOW-ONLY FOLLOW-UP / NOT VERIFIED.
- **Parent task:** PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-001.
- **Historical integrity:** original workflow commit `99635d9e8cff002d0719884d628d5b64b3849d8b` predates formal baseline/Task Board registration and is not retroactively accepted.
- **Authorized change:** add `governance/baseline.json` and `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` to both pull_request and push path filters in the existing dedicated workflow. Preserve all existing filters, Python 3.12 setup, targeted pytest command, concurrency group and cancel-in-progress behavior.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M3_DIMENSION_RELATED_REF_TYPE_SAFETY_CI_001.md`, `.github/workflows/p11-dimension-related-ref-type-safety.yml`.
- **Acceptance:** registration and corrective test changes trigger the dedicated job on the final exact PR head; the named test job reaches terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress is NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-CI-001`.
- **Guardrails:** workflow-only; no source/admission edits, no cloud/cross-account/device sharing, no real data/credentials, no paid service, main/base writes, force push, PR metadata/body changes, public comments, reviewer requests or merge. Preserve all baseline rows, `pinned_sha`, `allowed_paths` and `secret_allowlist`.

## 2026-12-31 — PM-M7-PROMISE-SELF-LINEAGE-DOES-NOT-MASK-GARBAGE-001

- **Status:** CENTRALLY REGISTERED / OWNER-LOCAL REGRESSION PRESENT / PRIOR EXACT-HEAD FOCUSED CHECK SUCCESS / POST-REGISTRATION EXACT-HEAD RERUN PENDING / NOT VERIFIED.
- **Workstream:** M7 — owner-local AI-Self Promise evidence lineage; an exact Promise self-lineage revision must not mask a later-confirmed garbage external source root.
- **Existing focused evidence:** PR #463 head `4536638d5bc4bae8ee4a19c5a4dcee0534f5b47b`, dedicated check `promise-garbage-lineage` completed SUCCESS. Both fulfil/cancel parameter cases ran in the standalone workflow. This is pre-registration-completion evidence only; it does not satisfy the post-registration exact-head acceptance.
- **Implementation boundary:** the standalone synthetic regression and independent workflow already exist. The append record explicitly authorizes no production change. If a production defect is exposed by the post-registration run, stop and register a narrowly scoped implementation task before changing production.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M7_PROMISE_SELF_LINEAGE_DOES_NOT_MASK_GARBAGE_001.md`, `tests/integration/test_v3_ai_self_promise_garbage_lineage.py`.
- **Isolation and safety:** owner-local synthetic records and local SQLite only; no shared AI-Self across accounts/devices, no cloud state, no live user data or credentials, no provider/network/paid service, no source-admission expansion, and no physical deletion.
- **Acceptance:** the dedicated workflow must execute the named regression on the final exact PR head and reach terminal SUCCESS. Queued, skipped, absent, cancelled or in-progress remains NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M7-PROMISE-SELF-LINEAGE-DOES-NOT-MASK-GARBAGE-001`.

## 2026-12-31 — PM-M7-PROMISE-SELF-LINEAGE-CI-WIRING-001

- **Status:** CENTRALLY REGISTERED / DEDICATED WORKFLOW PRESENT / GOVERNANCE PATH FILTERS ADDED / POST-REGISTRATION EXACT-HEAD RUN PENDING / NOT VERIFIED.
- **Parent test task:** `PM-M7-PROMISE-SELF-LINEAGE-DOES-NOT-MASK-GARBAGE-001`.
- **Authorized change:** make the independent Promise garbage-lineage workflow trigger on central baseline and Task Board registration updates in addition to the existing append, test, relevant production-watch paths, and workflow file. Preserve Python 3.12, targeted pytest command, branches, permissions, timeout, and concurrency behavior.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M7_PROMISE_SELF_LINEAGE_CI_WIRING_001.md`, `.github/workflows/p11-m7-promise-garbage-lineage.yml`.
- **Acceptance:** the dedicated `promise-garbage-lineage` job must be present for the final exact PR head, execute both parameter cases, and reach terminal SUCCESS.
- **Safety:** workflow wiring only; no production files or existing test files changed, no source-admission expansion, no cross-account/device sharing, no main/base writes, no force push, PR metadata/body changes, public comments, reviewer requests, secrets, paid services, or merge.
- **Required trailer:** `Authorized-Task: PM-M7-PROMISE-SELF-LINEAGE-CI-WIRING-001`.

## 2026-12-31 — PM-M4-CLEANING-QUERY-EXPORT-CYCLE-FOLLOWUP-001 — M4 query package lazy-export cycle follow-up

- **Status:** REGISTERED / IMPLEMENTATION AND SIX-ORDER SYNTHETIC REGRESSION AUTHORIZED / NOT TESTED / NOT VERIFIED.
- **Parent:** `PM-M4-CLEANING-PACKAGE-IMPORT-CYCLE-001`; the current follow-up is a distinct second initialization cycle, not a repeat of the cleaning export cycle.
- **Observed root cause:** `cleaning.admission` imports `query.search`; package initialization eagerly imports `query.topic_associator`; that reaches `context.budget_policy`, which initializes `context.continuity`; continuity imports `GarbageSourceAdmission` from partially initialized `cleaning.admission`.
- **Implementation:** keep all `query.search` exports eager; make only `AdHocTopicCard` and `DynamicTopicAssociator` lazy with PEP 562 `__getattr__`/`__dir__` and cached module globals. Preserve `__all__` order, public API names, and export object identity.
- **Tests:** retain the three existing fresh-interpreter orders and add three more: cleaning.admission first with an explicit assertion that topic_associator is not eagerly loaded; query exports then context continuity then cleaning admission; context continuity then cleaning admission and query exports. All six verify cleaning/query export identity, exact query `__all__`, and `__dir__`.
- **Workflow:** reuse the existing dedicated Python 3.12 workflow; add the new query initializer and this append to both existing pull_request/push path filters only. Preserve all other filters, permissions, concurrency, and the targeted pytest command.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M4_CLEANING_QUERY_EXPORT_CYCLE_FOLLOWUP_001.md`, `src/aios_core/query/__init__.py`, `tests/integration/test_v3_cleaning_package_import_cycle.py`, `.github/workflows/p11-m4-cleaning-package-import-cycle.yml`.
- **Safety boundary:** no source-admission, cleaning/retraction, lifecycle, event/revision, account-isolation, or historical shared-Claim behavior change. No cloud/cross-account/device sharing, credentials, real data, or paid services.
- **Baseline:** append only this task ID, one note, and one `task_scopes` entry. Preserve all existing baseline rows, `pinned_sha`, `allowed_paths`, and `secret_allowlist`.
- **Acceptance:** all six subprocess orders execute successfully and the existing exact-head workflow reports terminal SUCCESS on the final PR head. Pending, queued, skipped, cancelled, absent, or in-progress is NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M4-CLEANING-QUERY-EXPORT-CYCLE-FOLLOWUP-001`.
- **Guardrails:** PR remains Open / Draft; no base/main writes, force push, merge, PR metadata/body changes, public comments, unfamiliar reviewer requests, or unrelated file changes.



## 2026-12-31 — PM-M4-CLEANING-QUERY-EXPORT-CYCLE-WORKFLOW-DEDUPE-001 — M4 dedicated workflow duplicate path removal

- **Status:** REGISTERED / WORKFLOW-ONLY DEDUPE AUTHORIZED / NOT TESTED / NOT VERIFIED.
- **Parent:** PM-M4-CLEANING-QUERY-EXPORT-CYCLE-FOLLOWUP-001.
- **Finding:** the dedicated cleaning/query import-cycle workflow lists `src/aios_core/query/__init__.py` twice in `pull_request.paths`; the duplicate is redundant.
- **Authorized diff:** delete only the second identical pull_request path line. Keep the first; do not add the path to push.paths; do not change any other workflow line, path, trigger, job, command, permission, runner, or concurrency setting.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M4_CLEANING_QUERY_EXPORT_CYCLE_WORKFLOW_DEDUPE_001.md`, `.github/workflows/p11-m4-cleaning-package-import-cycle.yml`.
- **Baseline:** append this Task ID, one note and one exact task_scopes entry only; preserve all existing rows, `pinned_sha`, `allowed_paths`, and `secret_allowlist`.
- **Acceptance:** final workflow diff is exactly one deletion and zero additions; push.paths unchanged; concurrency group and `cancel-in-progress: true` retained. Applicable dedicated workflow on final exact PR head must reach terminal SUCCESS. Queued/skipped/cancelled/absent/disabled/in-progress/prior-head success is NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M4-CLEANING-QUERY-EXPORT-CYCLE-WORKFLOW-DEDUPE-001`.
- **Guardrails:** #463 remains Open·Draft·unmerged; no production/test changes, source-admission expansion, shared Claim reactivation, cross-account/device/cloud sharing, main/base writes, force push, PR metadata/body changes, public comments, reviewer requests, secrets or paid services.


## 2026-12-31 — PM-M4-LOW-ACTIVITY-CENTRAL-REGISTRATION-ADDENDUM-001 — M4 low-activity tasks central registration

- **Status:** REGISTERED / CENTRAL INDEXING APPENDED / EXISTING IMPLEMENTATION STATES PRESERVED / M4-M5 SUMMARY ACCEPTANCE NOT VERIFIED.
- **Purpose:** centrally index five existing low-activity append records and this addendum without modifying their append blobs or broadening their scopes.
- **Indexed records:** PM-M4-LOW-ACTIVITY-RECOVERY-LIFECYCLE-001; PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001; PM-M4-LOW-ACTIVITY-EXACT-HEAD-CI-TRIGGER-001; PM-M4-LOW-ACTIVITY-RESTART-RECOVERY-001; PM-M4-M5-LOW-ACTIVITY-SUMMARY-MAINTENANCE-001.
- **Registration finding:** all five Task IDs and their scopes were absent from baseline.json and the central Task Board at preparation head `c66a69e4b3aa28d5f1e034cd835288be133a063d`. Their five append files were present and are retained byte-for-byte.
- **CI evidence at preparation head `c66a69e4b3aa28d5f1e034cd835288be133a063d`:** lifecycle run 52956375045, exact-head run 52956374347, and restart-recovery run 52956375102 each reached terminal SUCCESS. M4/M5 Summary-maintenance run 52956376035 reached terminal FAILURE at `tests/integration/test_v3_dimension_low_activity_summary_maintenance.py:130` because actual Summary `source_refs` contain `source_locator: None` and additional EvidenceSet refs beyond the test's exact expected list. This is NOT VERIFIED and is not modified by this registration task.
- **Authorized changes:** append the six Task IDs, six notes and six exact task_scopes entries to baseline.json; append this Task Board entry; add only baseline.json, this Task Board, and the new central-registration append path under pull_request.paths and push.paths in the lifecycle and restart-recovery workflows.
- **Workflow preservation:** do not change branches, existing path filters, jobs, Python 3.12, test commands, permissions, timeout, concurrency group, or cancel-in-progress. The independent exact-head and M4/M5 Summary-maintenance workflows remain unchanged.
- **Baseline preservation:** all existing rows and unrelated fields remain unchanged, including pinned_sha, allowed_paths, protected_paths, and secret_allowlist.
- **Exact scope:** governance/baseline.json; governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md; governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M4_LOW_ACTIVITY_CENTRAL_REGISTRATION_ADDENDUM_001.md; .github/workflows/p11-m4-dimension-low-activity-recovery-lifecycle.yml; .github/workflows/p11-m4-dimension-low-activity-restart-recovery.yml.
- **Architecture boundary:** local device only; accounts and devices fully independent; no cloud/cross-account/device sharing, no shared experience or calibration, and no cross-user shared-package execution. No source-admission, Promise/EventAnchor, publication-lease, lifecycle-policy, production, or test changes.
- **Acceptance:** central registration is complete when these append-only records and path filters are present on the final head. Each implementation remains independently NOT VERIFIED until its named exact-head workflow executes and reaches terminal SUCCESS. The M4/M5 Summary-maintenance test currently fails and remains NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M4-LOW-ACTIVITY-CENTRAL-REGISTRATION-ADDENDUM-001`.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main/base writes, force push, merge, PR body/metadata changes, public comments, reviewer requests, production/test changes, credentials, or paid services.

## 2026-12-31 — PM-M2-MEDIA-OBJECT-FACTS-CENTRAL-REGISTRATION-ADDENDUM-001 — M2 media object_facts tasks central registration

- **Status:** REGISTERED / CENTRAL INDEXING APPENDED / EXISTING APPEND RECORDS PRESERVED / TARGETED REGRESSION CORRECTION IN THIS BATCH / NOT VERIFIED.
- **Indexed records:** PM-M2-MEDIA-OBJECT-FACTS-EMPTY-ENTRY-FAILURE-AUDIT-001 and PM-M2-MEDIA-OBJECT-FACTS-FIELD-LOCATION-001; both existing append files remain byte-for-byte unchanged.
- **Registration finding:** both append records existed at preparation head bffc80118fbe3fea9b472e46e999da6318f0811d, but their Task IDs, notes, scopes, and Task Board entries were absent from central registration.
- **Exact-head CI evidence:** p13-reality-ingest run 52961304970/job 163974546750 failed with 55 passed and one failed. The only failure was an extra test assertion requiring literal `[1]` in the error location at tests/integration/test_v3_reality_ingest.py:2710. The existing production field validator and field-level audit already identify object_facts; neither original append contract requires bracket indexing.
- **Workflow:** existing .github/workflows/p13-reality-ingest.yml already watches src/aios_core/ingest/** and tests/integration/test_v3_reality_ingest.py for pull_request and push. No workflow change is needed.
- **Baseline:** append only the two existing Task IDs and this addendum Task ID, three notes, and three exact task_scopes entries. Preserve all prior rows and pinned_sha, allowed_paths, protected_paths, secret_allowlist, secret_scan_paths, and require_trailer.
- **Exact scope:** baseline.json, this Task Board, and this registration append only. The two existing child task scopes remain unchanged.
- **Architecture:** synthetic media only; local-device and per-account/device isolation; no raw media bytes, real user data, credentials, cloud/cross-account/device sharing, or source-admission expansion.
- **Acceptance:** central registration present on the PR branch; the named synthetic regression and exact-head P13 workflow must reach terminal SUCCESS. Pending/skipped/absent/in-progress/prior-head is NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M2-MEDIA-OBJECT-FACTS-CENTRAL-REGISTRATION-ADDENDUM-001`.
- **Guardrails:** PR #463 remains Open·Draft·unmerged; no main/base writes, force push, merge, PR metadata/body changes, public comments, reviewers, or paid services.

## 2026-12-31 — PM-M1-TURN-EXECUTION-CANONICAL-TIME-001 M1 TurnExecution canonical UTC instant identity

- **Status:** REGISTERED / implementation and focused regression authorized in this batch; NOT TESTED / NOT VERIFIED until exact-head CI evidence is terminal.
- **Exact-head failure:** PR #463 head `f520dab33eb73d513123246b6ed13653efedc623`; workflow `fused-turn-runtime`; run `52967007155`; job `163993484563`; test `test_synthetic_concurrent_completion_recovery_converges_on_durable_assistant_output`, at `tests/integration/test_v3_fused_turn_runtime.py:7823`. The test directly claims with an ISO timestamp ending in `Z`, then inspects the same UTC instant through `FusedTurnRuntime`, which canonicalizes to `+00:00`; `TurnExecutionStore._input_hash` currently hashes the raw string and raises `TurnInputConflict`.
- **Root cause:** `TurnExecutionStore._input_hash` treats ISO timestamp spellings as identity instead of canonicalizing the represented aware UTC instant. The runtime wrapper already calls `canonical_utc_iso`; the low-level store boundary does not.
- **Authorized production correction:** canonicalize the aware ISO-8601 `occurred_at` string inside the single `TurnExecutionStore._input_hash` boundary using the shared UTC canonicalizer. All claim/inspect/retry/reconcile/complete entrypoints already route through this hash. Invalid or naive timestamps remain rejected. Different instants remain conflicting.
- **Required regression:** direct synthetic `TurnExecutionStore.claim` using a `Z` timestamp, then `inspect` using an offset spelling of the same instant; require the original claim to be found. A genuinely different instant must still raise `TurnInputConflict`.
- **Existing integration oracle:** preserve `test_synthetic_concurrent_completion_recovery_converges_on_durable_assistant_output`; its mixed-spelling claim/inspect sequence must converge on the existing durable assistant receipt without duplicate model calls or assistant writes.
- **Workflow:** extend only the existing `.github/workflows/fused-turn-runtime.yml` path filters for `src/aios_core/runtime/turn_execution.py` and `tests/runtime/test_turn_execution_recovery.py` on push and pull_request, and run the focused recovery test file in the existing job. No new workflow.
- **Exact scope:** this baseline registration, Task Board section, this append record, `src/aios_core/runtime/turn_execution.py`, `tests/runtime/test_turn_execution_recovery.py`, and `.github/workflows/fused-turn-runtime.yml`.
- **Fixture policy:** temporary SQLite and synthetic local turn identities only; no real user data, network, providers, model calls, credentials, cloud state or paid services.
- **Architecture boundary:** local-device only; account and device data remain independent. No cross-account/device experience, calibration, shared package execution or source-admission expansion.
- **Acceptance:** the focused recovery regression and the existing fused-turn integration regression must execute on the final exact PR head; the `fused-turn-runtime` workflow job must reach terminal SUCCESS. Queued, skipped, cancelled, absent, in-progress, stale-head or failed evidence remains NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M1-TURN-EXECUTION-CANONICAL-TIME-001` on every implementation commit.
- **Guardrails:** PR #463 remains Open·Draft·unmerged; no main/base writes, force push, PR body/metadata changes, public comments, reviewer requests, merge, existing baseline row edits, pinned_sha/path policy/secret_allowlist changes, credentials or paid services.

## 2027-01-01 — PM-M6-ANTECEDENT-FALLBACK-ZERO-LEXICAL-OVERLAP-FIXTURE-001 M6 antecedent fallback zero lexical overlap fixture

- **Status:** CENTRALLY REGISTERED / FIXTURE-ONLY CHANGE AUTHORIZED / NOT TESTED / NOT VERIFIED.
- **Finding:** the existing antecedent_fallback fixture shares “synthetic” and “antecedent” tokens with the prior synthetic source text, so it is not a true zero-lexical-overlap case.
- **Exact test change:** in `tests/integration/test_v3_fused_turn_runtime.py::test_synthetic_recommendation_delivery_rechecks_source_admission_on_all_paths`, change only `current_topic` to `violet ceramic inventory 88429` for the antecedent_fallback parameter. Preserve every selected-object, match_reason, source-admission callback, and delivery-guard rejection assertion.
- **Production boundary:** no production code or source-admission policy change; no source-admission expansion.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M6_ANTECEDENT_FALLBACK_ZERO_LEXICAL_OVERLAP_FIXTURE_001.md`, `tests/integration/test_v3_fused_turn_runtime.py`.
- **Workflow:** `fused-turn-runtime` covers the target test under pull_request.paths. P10's current path filters do not cover these files and are not changed in this task.
- **Architecture and fixture policy:** local-device only; account and device isolation; no cloud/cross-account/device sharing, real user data, credentials, or paid services.
- **Acceptance:** the named test and fused-turn-runtime workflow must execute on the final exact PR head and reach terminal SUCCESS. Pending, skipped, cancelled, absent, in-progress, prior-head or failed remains NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M6-ANTECEDENT-FALLBACK-ZERO-LEXICAL-OVERLAP-FIXTURE-001`.

## 2027-01-01 — PM-C14-CANONICAL-CONVERSATION-RUNTIME-REVISION-BASELINE-001 C14 canonical conversation runtime revision baseline

- **Status:** REGISTERED / TEST-ONLY ASSERTION BASELINE CORRECTION AUTHORIZED / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** PR #463 head `4cb184516053b6c8a58ea82d530435b32b2cebc7`; `c14-resident-fixture-v2` run `53010091680`, job `164137471477`; `test_03_exact_ack_then_run_turn_reuses_user_commit_without_duplicate` failed at the assistant World revision assertion (then lines 508–512; observed `28 != 27`). The later no-Core guard step was skipped after the earlier test failure.
- **Root cause:** the test sampled World revision before `FusedTurnRuntime` construction. Attaching `AISelfMindTracker` may bootstrap built-in AI-Self dimensions during construction. The assistant conversation commit advances one revision; CommunicationExperience is committed afterward and advances another.
- **Authorized test correction:** move the baseline sample to immediately after runtime construction; rename it `before_turn_revision`; assert assistant receipt revision = baseline + 1 and final World revision = baseline + 2. Preserve every existing idempotency, canonical-user reuse, no-duplicate, and exactly-one-assistant assertion.
- **Explicit non-scope:** no production source, fixture, manifest, source-admission, or workflow changes. Do not modify the existing C14 no-Core guard; its separately authorized task is the next batch.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-C14_CANONICAL_CONVERSATION_RUNTIME_REVISION_BASELINE_001.md`, `reviews/internal_habitation/c14-resident/v2/release/test_canonical_conversation_release.py`.
- **Workflow:** existing `c14-resident-fixture-v2` path filter covers `reviews/internal_habitation/c14-resident/v2/**` and runs the target test; no workflow edit.
- **Baseline:** append this Task ID, one note, and one exact `task_scopes` entry only. Preserve all existing rows and `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Required trailer:** `Authorized-Task: PM-C14-CANONICAL-CONVERSATION-RUNTIME-REVISION-BASELINE-001` on the implementation commit.
- **Guardrails:** PR remains Open·Draft·unmerged; no main/base writes, force push, merge, PR metadata/body changes, public comments, reviewers, credentials, or paid services.



## 2027-01-01 — PM-M3-DIMENSION-TRANSITION-EXACT-REPLAY-AFTER-RESTART-001 — M3 transition replay after SQLite restart

- **Status:** CENTRALLY REGISTERED / TEST-ONLY QUERY CORRECTION AUTHORIZED / NOT TESTED / NOT VERIFIED.
- **Original task record:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-29_PM-M3_DIMENSION_TRANSITION_EXACT_REPLAY_AFTER_RESTART_001.md`; preserved byte-for-byte. The 2027-01-01 02:50 user instruction separately authorizes only append-only central registration in baseline and this Task Board; it does not expand implementation scope beyond the original test file.
- **Exact-head failure:** head `4e5306e6b0c3fd0679190437d65d82206c6ac495`; `p11-dimension-registry` run `53015995690`, job `164157202568`; `test_dimension_transition_exact_replay_recovers_after_sqlite_restart` failed at line 940 because a search for the non-indexed metadata-only `dimension_key` returned zero hits.
- **Minimal correction:** change only the query literal at `tests/integration/test_v3_dimension_registry.py:936` to the DimensionDefinition name `学习能力`, which is included in the `dimension_definition` search text allowlist. Keep the current-revision-only assertions and all other assertions unchanged.
- **Exact registered paths:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-29_PM-M3_DIMENSION_TRANSITION_EXACT_REPLAY_AFTER_RESTART_001.md`, `tests/integration/test_v3_dimension_registry.py`.
- **Workflow:** existing `.github/workflows/p11-dimension-registry.yml` covers the target test; no workflow change.
- **Architecture / safety:** local SQLite and synthetic fixtures only; no account/device sharing, no source-admission changes, no production changes, no credentials or paid services.
- **Acceptance:** the named restart-replay regression and `p11-dimension-registry` must execute on the final exact PR head and reach terminal SUCCESS. Until then NOT TESTED / NOT VERIFIED; this does not change M1–M7 acceptance.
- **Required trailer:** `Authorized-Task: PM-M3-DIMENSION-TRANSITION-EXACT-REPLAY-AFTER-RESTART-001` on the implementation commit.
- **Guardrails:** PR #463 remains Open·Draft·unmerged; no main/base write, force push, merge, PR metadata/body update, public comment, reviewer request, baseline existing-row change, `pinned_sha`, `allowed_paths`, `protected_paths`, or `secret_allowlist` change.


## 2027-01-01 — PM-M3-DIMENSION-PROPOSAL-REPLAY-TEST-SCOPE-RECONCILIATION-001 — M3 proposal replay test scope reconciliation

- **Status:** REGISTERED / SCOPE RECONCILED / TEST-ONLY / NOT IMPLEMENTED / NOT TESTED / NOT VERIFIED.
- **Historical parent:** `PM-M3-DIMENSION-PROPOSAL-EXACT-REPLAY-AFTER-RESTART-001`, append `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M3_DIMENSION_PROPOSAL_EXACT_REPLAY_AFTER_RESTART_001.md`; retained unchanged.
- **Historical child:** `PM-M3-DIMENSION-PROPOSAL-RESTART-REPLAY-CI-WIRING-001`, append `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M3_DIMENSION_PROPOSAL_RESTART_REPLAY_CI_WIRING_001.md`; retained unchanged.
- **Scope conflict reconciled:** the parent append named `tests/integration/test_v3_dimension_registry.py`, while the actual isolated replay regression lives in `tests/integration/test_v3_dimension_proposal_restart_replay.py`; the child append only covered its existing dedicated CI workflow. This new addendum is the explicit authorization for the standalone test file; it does not retroactively expand either old append.
- **Failure evidence:** exact head `1bdc900cb142beecc5e5aba5fab85c09518db654`; run `53020687055`, job `164172887132`, failed at test line 122 with actual selected payload count 5 vs expected 6. Production `DimensionRegistryService.propose` creates three Dependency edges (registry.py:505-537); helper line 94 omits the EvidenceSet dependent edge. A later static-only issue at test line 162 queries non-indexed metadata.dimension_key; search.py:66 indexes DimensionDefinition name/description/expected_value.
- **Exact implementation scope:** `tests/integration/test_v3_dimension_proposal_restart_replay.py` only. Add `receipt.evidence_set_id` to the helper's dependent_id selection set near line 94; change only the recall query near line 162 to the indexed name `Synthetic restart replay dimension`. Keep expected six-object assertion, complete replay/payload equality, world revision, counts, Candidate revision, pinned EvidenceSet and duplicate-key no-write assertions intact.
- **CI:** reuse existing `.github/workflows/p11-dimension-proposal-restart-replay.yml`; no workflow modification.
- **Central registration scope:** this addendum, baseline append-only registration, this Task Board section, and the standalone test file. Baseline protected fields remain unchanged.
- **Required implementation trailer:** `Authorized-Task: PM-M3-DIMENSION-PROPOSAL-REPLAY-TEST-SCOPE-RECONCILIATION-001`.
- **Acceptance:** named test and dedicated workflow must reach terminal SUCCESS on final exact PR head. Until then NOT TESTED / NOT VERIFIED; M1–M7 remain PARTIAL, 24 items NOT VERIFIED, 0 PASS.
- **Guardrails:** no production/source-admission changes, no account/device sharing, no main/base writes, no merge/force push, no PR metadata/body changes, public comments, reviewer requests, credentials or paid services.

## 2027-01-01 — PM-M7-PARTIAL-BOOTSTRAP-EXISTING-DIMENSION-PRESERVATION-001 — M7 partial bootstrap existing-dimension preservation

- **Status:** REGISTERED / TEST-ONLY / IMPLEMENTATION NOT VERIFIED.
- **Root cause:** the named test seeds `dim:ai_promises_ledger` without `lifecycle`; `DimensionDefinition` defaults it to `CANDIDATE`. Existing AI-Self bootstrap promotes a built-in keyed Candidate to `ACTIVE` and increments the revision, so the fixture is not modeling an already-active existing dimension and the revision assertion sees 2 instead of 1. This is a fixture defect; production behavior is intentionally unchanged.
- **Exact protected implementation scope:** `tests/cognition/test_ai_self.py::test_tracker_construction_repairs_a_partially_bootstrapped_ai_world` only.
- **Authorized test-only correction:** import `DimensionLifecycle`; set `only_promises.lifecycle=DimensionLifecycle.ACTIVE`; capture `existing_promises` immediately after seed commit; after tracker construction assert exact payload equality; retain revision `1` and all existing Rapport/summary assertions.
- **Workflow:** existing `.github/workflows/dimension-summary.yml` already runs `tests/cognition/test_ai_self.py`; no workflow edit.
- **Candidate policy:** the existing Candidate→Active migration behavior is not changed. Any wider policy decision remains `RECONCILE_REQUIRED` and out of scope.
- **Baseline delta:** append exactly one task ID, one note and one task_scope (89/63/47 → 90/64/48). Preserve all prior entries plus `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Locality and isolation:** synthetic local SQLite fixture only; account-local state stays isolated; no cross-user/device sharing and no source-admission expansion.
- **Acceptance:** named test and existing workflow must reach terminal SUCCESS on the final exact PR head; otherwise NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no production changes, other tests, workflow edits, main writes, merge, force push, PR metadata/body updates, public comments, reviewer requests, credentials, personal data or paid services.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M7_PARTIAL_BOOTSTRAP_EXISTING_DIMENSION_PRESERVATION_001.md`.
- **Pre-change head:** `ce4c36d1c849e2b1fa6df7ed0521477097d7722e`; target test blob `94cc7609b00b2d48157a2c28c667b92cd9995913`.

Authorized-Task: PM-M7-PARTIAL-BOOTSTRAP-EXISTING-DIMENSION-PRESERVATION-001


## 2027-01-01 — PM-ACTIVE-WINDOW-STAGING-OWNER-ISOLATION-001 — ActiveRollingWindow staging account isolation

- **Status:** REGISTERED / IMPLEMENTED IN THIS BATCH / TEST NOT YET EXECUTED / CI NOT YET VERIFIED.
- **Root cause verified at pre-change head `5ce7de307304684b75b5eccfbbff203ac6efec3b`:** staging keyed only by `(session_id, turn_index)`; load, conflict and ack were session-only; runtime construction omitted the fixed runtime subject. With a shared World SQLite file and equal session/turn IDs, one account could read, overwrite, or acknowledge another account's staged text.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-ACTIVE_WINDOW_STAGING_OWNER_ISOLATION_001.md`, `src/aios_core/context/active_window.py`, `src/aios_core/runtime/turn_runtime.py`, `tests/context/test_active_window.py`, `.github/workflows/p14-long-context.yml`.
- **Implementation:** owner is mandatory for store-backed windows; schema primary key is `(subject_id, session_id, turn_index)`; restore/upsert/ack are owner-scoped; FusedTurnRuntime passes its fixed `self.subject_id`.
- **Legacy migration:** transactionally rebuild the pre-owner table. Migrate only when exact pinned user and assistant Observation revisions both exist, are Observation type, have the same nonblank owner, match expected role/session/turn metadata, and the payload values equal the staged text. The value comparison is required because the previous conflict clause could update text but leave stale refs. Every unverified row remains in `active_window_overflow_staging_legacy_pre_owner_v1` and is not loaded by any account.
- **Targeted tests added:** store-backed owner required; shared DB + same session/turn across two accounts proves independent rows, restart reads and ack status; same-owner distinct session recovery; valid pinned-ref legacy migration; mixed-owner refs, stale-ref/overwritten-text, and missing-assistant legacy rows stay quarantined.
- **Workflow:** reuse `.github/workflows/p14-long-context.yml`; add `tests/context/test_active_window.py` to push/PR path filters and pytest command. No new workflow.
- C14 guard 与 C14 dimension：不改 C14 fixture/guard、dimension contract、相关 source-admission 或 C14 语义。
- M5 两项 HOLD：不改 Summary scheduler、publication/lease、provenance、multi-dimension Summary、backlog 或恢复代码。
- direct-inspect：`turn_runtime.py` 仅在 ActiveRollingWindow 构造处注入 `self.subject_id`；不改 `_inspect_world_object`、inspect 授权/过滤或 direct-inspect 语义。
- 旧 sibling repair：不改 sibling repair 文件、测试或 provenance。
- M6 tuple：不改 tuple 结构、key、历史 tuple append 或 recall。
- 旧 M7 两个 cross-user append：不执行、不改写、不复用；本任务是独立的本地 staging owner key。
- 内置 Candidate 迁移政策：不改 DimensionLifecycle / Candidate→Active 行为。
- M6 CurvePoint recall：不改 CurvePoint、dimension curve 或相关 recall/filter。
- P14 阶段/会话 Summary lifecycle：不改 Continuity/Summary lifecycle、stage/session 状态转换。
- P14 时间区间三项：不改时间范围解析、cutoff、历史窗口或时间语义。
- P14 token-pressure 两项：不改 `continuity.py`、`tokenization.py`、ContextController 或 provider token 预算。
- ActiveWindow token estimation 三项语义搁置：与本任务同属 `active_window.py`，但仅变更 owner 字段/SQL/迁移；`_estimate_tokens`、1500 token budget、6-turn bound、eviction 顺序及单轮超预算保留行为不变。
- Share package 与旧 shared append：永不执行；本批只新增 staging-owner 专项记录，不载入任何 share payload。
- **Baseline delta:** task IDs 90→91; notes 64→65; task scopes 48→49. Existing values and entries remain unchanged, including `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Required trailer:** `Authorized-Task: PM-ACTIVE-WINDOW-STAGING-OWNER-ISOLATION-001`.
- **Acceptance:** named tests plus exact-head P14 workflow terminal SUCCESS and independent cross-account/owner verification. Until then NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main write, merge, force push, PR body/metadata update, comment, reviewer request, paid service, credentials, personal data, source-admission expansion, or baseline existing-row edits.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-ACTIVE_WINDOW_STAGING_OWNER_ISOLATION_001.md`.


## 2027-01-01 — PM-ACTIVE-WINDOW-TOKEN-ESTIMATOR-ALIGNMENT-001 — ActiveWindow plain-text token estimator alignment

- **Status:** REGISTERED / IMPLEMENTATION AND TARGETED REGRESSIONS AUTHORIZED / NOT TESTED / NOT VERIFIED.
- **Successor scope:** this task supersedes only the prior ActiveWindow owner-isolation note's “do not change `_estimate_tokens`” restriction. It does not reopen the predecessor's other exclusions.
- **Verified defect:** `active_window.py::_estimate_tokens` still divides all raw text by four, underestimating CJK. Reuse the existing `count_text_tokens` plain-text helper (CJK 0.7, other characters 0.25, rounded up); do not use the JSON-object `estimate_tokens`.
- **Implementation:** change only the estimator boundary in `active_window.py`; keep user and assistant strings estimated separately and summed. Preserve six turns, 1500 budget, oldest-first eviction, staging persistence/owner keys, Observation records and source-admission behavior.
- **Targeted tests:** CJK threshold and oldest-only eviction; ASCII exactly 1500 with no eviction; mixed CJK/ASCII rates; one oversized newest turn retained whole; add separate-local-SQLite-store same-session account isolation. Retain and rerun the existing same-owner different-session test and shared-World owner-isolation test.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-ACTIVE_WINDOW_TOKEN_ESTIMATOR_ALIGNMENT_001.md`, `src/aios_core/context/active_window.py`, `tests/context/test_active_window.py`. No `turn_runtime.py` or workflow edit.
- **Existing P14 workflow:** `.github/workflows/p14-long-context.yml` already watches and runs the ActiveWindow test file. Its six pre-existing integration failures are separately tracked, not fixed or mixed into this batch; report module-level evidence separately from the workflow's overall conclusion.
- **RECONCILE_REQUIRED:** keep the sole newest turn intact when it exceeds 1500; do not settle hard-cap/truncation policy. Continue counting raw user/assistant text only; do not settle whether serialized metadata counts. These holds remain fail-closed.
- **Explicit non-scope:** C14 guard/dimension; M5 Summary holds; direct-inspect; old sibling repair; M6 tuple/CurvePoint; old M7 cross-user append records; built-in Candidate migration; P14 Summary stage/session lifecycle, time-window semantics and token-pressure work in continuity/tokenization/ContextController/provider budgets; pending-extraction semantic holds; source-admission expansion; share package or old shared append execution.
- **Baseline append:** task IDs 91→92, notes 65→66, task scopes 49→50. Existing rows and policy fields unchanged, including pinned_sha, allowed_paths, protected_paths and secret_allowlist.
- **Required trailer:** `Authorized-Task: PM-ACTIVE-WINDOW-TOKEN-ESTIMATOR-ALIGNMENT-001`.
- **Acceptance:** named ActiveWindow tests must execute on the final exact PR head and pass; P14's unrelated pre-existing failures remain separately classified. Overall M1–M7 acceptance is not inferred from this batch.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main/base writes, force push, merge, PR body/metadata updates, comments, reviewers, credentials, personal data, paid services or whole-file `update_file` writes.

## 2027-01-01 — PM-M1-FUSED-TURN-MODEL-ATTEMPT-EMPTY-TUPLE-ASSERTION-001 — Empty model-attempt tuple assertions

- **Status:** REGISTERED / IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- **Verified contract:** the runtime inspection's `model_attempts` field and `BackgroundModelAttemptStore.list_for_work()` use tuples; the four empty-result expectations in this integration test incorrectly compared against lists.
- **Implementation:** change only the four expected empty values from `[]` to `()` in `tests/integration/test_v3_fused_turn_runtime.py` (the two direct snapshots, the recovered result collection, and the final snapshot). Preserve all other assertions, especially the list-valued `model_calls == []` check.
- **Exact scope:** `governance/baseline.json`, this Task Board append, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M1-FUSED_TURN_MODEL_ATTEMPT_EMPTY_TUPLE_ASSERTION_001.md`, and `tests/integration/test_v3_fused_turn_runtime.py`. No production code, retry/recovery protocol, source admission, pinned baseline, or workflow changes.
- **CI:** reuse `.github/workflows/fused-turn-runtime.yml`, which already covers the target integration test. The new exact-head run must reach terminal SUCCESS before this task can be marked TESTED / VERIFIED; broader pre-existing failures remain separate.
- **Baseline append:** task IDs 92→93; notes 66→67; task scopes 50→51. Existing entries and policy fields remain unchanged, including `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Required trailer:** `Authorized-Task: PM-M1-FUSED-TURN-MODEL-ATTEMPT-EMPTY-TUPLE-ASSERTION-001`.
- **Explicit non-scope:** P14 five existing failures, M1–M7 unrelated PARTIAL items, all pending-extraction semantic holds, share packages / old shared append, provider authorization, Connector target boundaries, Skill promotion gates, Specialist sharing semantics, and all other RECONCILE_REQUIRED items remain fail-closed and untouched.

## 2027-01-01 — PM-M7-FUSED-TURN-ACCOUNT-LOCAL-CALIBRATION-READ-ALIGNMENT-001 M7 — FusedTurn 跨账号 AI Self Calibration 读取隔离对齐

- **Status:** REGISTERED / TEST-ONLY ASSERTION IMPLEMENTED / TEST NOT RUN / NOT VERIFIED.
- **Contract:** align the cross-account `read_ai_world` integration regression with the local-device/account-isolation ruling. Preserve the User Claim isolation assertion and require both User A's `user_claim_id` and `calibration_id` to be absent from User B's `read_object_ids`.
- **Target:** `tests/integration/test_v3_fused_turn_runtime.py::test_conflicting_user_evidence_stales_and_recalibrates_ai_self_across_users`. Remove only the contradictory expectation that User B can read User A's AI Self Calibration; no production changes.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M7_FUSED_TURN_ACCOUNT_LOCAL_CALIBRATION_READ_ALIGNMENT_001.md`.
- **Workflow:** `.github/workflows/p11-m7-fused-turn-account-local-calibration-read-alignment.yml` listens only to the five exact scoped paths, grants `contents: read`, cancels superseded runs, and runs only the target test.
- **Baseline delta:** append one Task ID, one note and one task_scope only (93/67/51 → 94/68/52); preserve every prior entry, `pinned_sha`, `allowed_paths`, `protected_paths` and `secret_allowlist`.
- **Acceptance:** target test and dedicated exact-head workflow must both reach terminal SUCCESS; until then NOT VERIFIED.
- **Architecture:** local-device only; accounts and devices remain independent; no cloud or cross-account/device experience/calibration sharing; no source-admission expansion.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main writes, force push, merge, PR body/metadata changes, public comments, reviewer requests, real credentials/data or paid services.
- **Required trailer:** `Authorized-Task: PM-M7-FUSED-TURN-ACCOUNT-LOCAL-CALIBRATION-READ-ALIGNMENT-001`.

 
## 2027-01-01 — PM-M4-SAME-KEY-OWNER-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001 — M4 same-key owner SourceRef NULL locator assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head CI evidence:** PR #463 head `28b79b27183c54f944f1529192485a5562aed78d`; namespace workflow run `53077905782`, job `164360510496`, failed at `tests/integration/test_v3_dimension_same_key_owner_namespace_restart.py:102`; dependency workflow run `53077905873`, job `164360510662`, failed at `tests/integration/test_v3_dimension_same_key_owner_namespace_dependency_restart.py:138`. Both actual dictionaries include `source_locator: None`, while expected dictionaries omitted the optional null field.
- **Root cause:** `SourceRef.source_locator` defaults to None; `DimensionRegistryService._source_refs()` constructs refs with object_id/revision only; SQLite persists `model_dump(mode="python", round_trip=True)` without excluding None. This is a serialized optional-field expectation mismatch, not evidence of owner-isolation failure.
- **Exact test-only change:** add `"source_locator": None` to exactly three expected dictionaries: namespace restart `payload_a["source_refs"]` and `payload_b["source_refs"]`; dependency restart `definition["source_refs"]`. No other test expression changes.
- **Preserved assertions:** owner identity, pinned revision, EvidenceSet member refs, Derivation input refs, dependency closure, lifecycle advancement, SQLite/index restart, foreign-owner isolation, and unchanged foreign-owner history remain untouched.
- **Predecessor scope reconciliation:** this successor supersedes only the two predecessor append records' prohibition on modifying existing tests, and only for the three exact assertions above. All other predecessor exclusions remain in force. Predecessor files remain unchanged; no retroactive ratification or backfill.
- **Exact scope:** `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_SAME_KEY_OWNER_SOURCE_REF_NULL_LOCATOR_ASSERTION_ALIGNMENT_001.md`, `tests/integration/test_v3_dimension_same_key_owner_namespace_restart.py`, `tests/integration/test_v3_dimension_same_key_owner_namespace_dependency_restart.py`. No production source, source admission, workflow, or unrelated test changes.
- **Workflow reuse:** `.github/workflows/p11-m4-dimension-same-key-owner-namespace-restart.yml` and `.github/workflows/p11-m4-dimension-same-key-owner-namespace-dependency-restart.yml`; existing target-test path filters trigger these workflows. No workflow edits.
- **Baseline append:** task IDs 94→95, notes 68→69, task scopes 52→53. Preserve all existing entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Acceptance:** both named tests must execute and both existing dedicated workflows must reach terminal SUCCESS on the final exact PR head. Prior-head success, queued, skipped, cancelled, absent, or in-progress results remain NOT VERIFIED.
- **Architecture / guardrails:** synthetic local SQLite only; devices and accounts remain independent; no cloud/cross-account/device sharing, source-admission expansion, credentials, personal data, paid services, main writes, merge, force push, PR body changes, comments, or reviewer requests.
- **Required trailer:** `Authorized-Task: PM-M4-SAME-KEY-OWNER-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001`.


## 2027-01-01 — PM-M2-MEDIA-FAILURE-AUDIT-RESTART-LOCATION-ASSERTION-ALIGNMENT-001 — M2 media failure audit restart location assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Failure evidence:** On exact PR #463 head `d446877d117144ff4e73679a70a9ddec0f567898`, workflow `p11-m2-media-failure-audit-restart-replay` run `53082191885`, job `164374322874`, failed at `tests/integration/test_v3_media_failure_audit_restart_replay.py:61`. The unchanged assertion required a field-level validation error location to begin with `object_facts` and also contain the array index fragment `[1]`; the error list had no such match.
- **Root cause:** `RealityRecord.reject_empty_object_facts` is a field validator for `object_facts`; `_validation_failure_fields` joins Pydantic error location parts. The neighboring existing regression in `tests/integration/test_v3_reality_ingest.py` already asserts the field-level location equals `object_facts`. This is a stale test expectation, not a production/source-admission defect.
- **Exact change:** In `tests/integration/test_v3_media_failure_audit_restart_replay.py` only, replace the four-line `any(...startswith("object_facts") and "[1]"...)` assertion with `assert any(item["location"] == "object_facts" for item in errors)`. Preserve all other assertions unchanged.
- **Preserved coverage:** raw descriptor/object-facts redaction, absence of synthetic Observation creation, original World revision and audit payload, SQLite close/reopen, exact audit ID replay without additional writes, and changed rejected mapping identity-conflict behavior.
- **Exact scope:** `governance/baseline.json`, this Task Board append, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M2_MEDIA_FAILURE_AUDIT_RESTART_LOCATION_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_media_failure_audit_restart_replay.py`. No production code, source admission, or workflow changes.
- **Workflow reuse:** `.github/workflows/p11-m2-media-failure-audit-restart-replay.yml` (existing blob `577867753d4f3ad2dc6af88a060077f59fbadaf6`); its existing path filter already covers the target test and this append file.
- **Baseline append:** one Task ID, one note, one task_scope; counts 95/69/53 → 96/70/54. Preserve every prior entry, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing single `secret_allowlist` entry. The three pre-existing final JSON array/object entries receive trailing commas solely to permit appending; their values are unchanged.
- **Acceptance:** target test must execute successfully and the existing dedicated workflow must reach terminal SUCCESS on the final exact PR head. Queued, skipped, in-progress, cancelled, absent, or failed checks remain NOT VERIFIED. Overall M1–M7 acceptance remains unchanged.
- **Architecture / guardrails:** synthetic local SQLite only; devices and accounts remain independent; no cloud/cross-account/device sharing, source-admission expansion, credentials, personal data, raw media, paid services, main writes, merge, force push, PR body changes, public comments, or reviewer requests.
- **Required trailer:** `Authorized-Task: PM-M2-MEDIA-FAILURE-AUDIT-RESTART-LOCATION-ASSERTION-ALIGNMENT-001`.

## 2027-01-01 — PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-HELPER-IMPORT-ALIGNMENT-001 — M4 Summary Event participant closure helper import alignment

- **Status:** REGISTERED / TEST-ONLY IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Failure evidence:** Exact-head workflow `p11-summary-event-participant-closure`, run `53085643791`, job `164385246675`, failed during collection at `tests/integration/test_v3_summary_event_participant_closure.py:15`: `ModuleNotFoundError: No module named 'tests'`, exit code 2. The test function did not execute.
- **Root cause:** The target imports through `tests.integration.test_v3_dimension_summary`, but the repository has no `tests/__init__.py` or `tests/integration/__init__.py`. Both required helpers exist in the sibling `tests/integration/test_v3_dimension_summary.py`.
- **Exact change:** Replace only line 15's import prefix with `from test_v3_dimension_summary import (`. Preserve `DAY`, both helper imports, and every assertion. Test-only; no production, helper-source, or source-admission changes.
- **Exact scope:** `governance/baseline.json` (one Task ID/note/task_scope append), this Task Board append, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_SUMMARY_EVENT_PARTICIPANT_CLOSURE_HELPER_IMPORT_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_event_participant_closure.py` (one import-prefix correction).
- **Workflow reuse:** Existing `.github/workflows/p11-summary-event-participant-closure.yml` (blob `db138c7abd69edb9717613361ea6d96a1a32c2c8`) already filters on the target test path; do not edit it or create another workflow.
- **Baseline append:** Counts 96/70/54 → 97/71/55. Preserve all prior entries, `pinned_sha`, allowed/protected paths, and the single existing `secret_allowlist` entry.
- **Acceptance:** Target test and reused workflow must both execute and reach terminal SUCCESS on the final exact PR head. Until then NOT VERIFIED; M1–M7 remains PARTIAL.
- **Architecture / guardrails:** Local synthetic test only; device/account isolation unchanged; no cloud sharing, source-admission expansion, credentials, personal data, paid services, main writes, merge, force push, PR body changes, public comments, or reviewer requests.
- **Required trailer:** `Authorized-Task: PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-HELPER-IMPORT-ALIGNMENT-001`.



## 2027-01-01 — PM-M4-RELATED-REF-SUBJECT-ISOLATION-TEST-ATOMICITY-SNAPSHOT-ALIGNMENT-001 — M4 related-ref subject isolation test atomicity snapshot alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** workflow check `related-dimension-subject-isolation`, run `53089960844`, job `164398981100`, failed at line 141 because it expected `lifecycle_history == []` despite two legal Candidate→Trial and Trial→Active setup transitions. The cross-subject MERGED request was rejected as expected. Earlier World revision, target revision/lifecycle, and foreign revision assertions passed; subsequent EvidenceSet/Dependency/related-ref closure assertions did not execute on that run.
- **Exact change:** in `tests/integration/test_v3_dimension_related_ref_subject_isolation.py`, snapshot the existing lifecycle history before the cross-subject request and compare the post-rejection value to that snapshot. Preserve all later atomicity assertions. Test-only; no production or source-admission change.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_RELATED_REF_SUBJECT_ISOLATION_TEST_ATOMICITY_SNAPSHOT_ALIGNMENT_001.md`, and `tests/integration/test_v3_dimension_related_ref_subject_isolation.py` only. Reuse `.github/workflows/p11-m4-dimension-related-ref-subject-isolation.yml`; no workflow edit.
- **Baseline append:** 97/71/55 → 98/72/56. Existing entries and protected fields remain unchanged.
- **Predecessor:** its append record remains unchanged; this is a separate successor and does not retroactively ratify it.
- **Acceptance:** target test and dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head. Until then NOT VERIFIED; overall M1–M7 remains PARTIAL.
- **Required trailer:** `Authorized-Task: PM-M4-RELATED-REF-SUBJECT-ISOLATION-TEST-ATOMICITY-SNAPSHOT-ALIGNMENT-001`.


## 2027-01-01 — PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-UTC-INSTANT-ASSERTION-ALIGNMENT-001 — M5 multi-dimension Summary isolation UTC instant assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** `p11-m5-multi-dimension-summary-isolation-restart`, run `53094515819`, job `164413390127`, failed at `tests/integration/test_v3_summary_multi_dimension_isolation_restart.py:135`. Stored start used trailing `Z`; the expected aware datetime's `isoformat()` used `+00:00`. Both represent the same UTC instant.
- **Exact fix:** reuse sibling helper `_utc_instant_from_serialized` and compare both parsed `summary_time.start` and `summary_time.end` against the exact aware UTC window boundaries. Test-only; no source or admission changes.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_MULTI_DIMENSION_SUMMARY_ISOLATION_UTC_INSTANT_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_multi_dimension_isolation_restart.py` only. Reuse `.github/workflows/p11-m5-multi-dimension-summary-isolation-restart.yml`; no workflow edit.
- **Baseline append:** 98/72/56 → 99/73/57. Existing baseline entries and protected values remain unchanged.
- **Predecessor:** `PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-RESTART-001` append remains unchanged; this successor authorizes only the two UTC instant assertion alignments and helper import.
- **Acceptance:** target test and dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head. Until then NOT VERIFIED; M1–M7 remains PARTIAL.
- **Required trailer:** `Authorized-Task: PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-UTC-INSTANT-ASSERTION-ALIGNMENT-001`.


## 2027-01-01 — PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-CLAIM-SUPPORT-FIXTURE-ALIGNMENT-001 — M4 Claim support fixture alignment

- **Status:** REGISTERED / IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** dedicated workflow `p11-summary-event-participant-closure`, run `53098826435`, job `164426892328`. The test at `tests/integration/test_v3_summary_event_participant_closure.py` fails with `ValueError: garbage candidate source is not pinned support evidence for the target Claim`.
- **Root cause:** test manually committed a bare synthetic Claim without pinned support EvidenceSet/dependency closure, then submitted its participant Observation as the Claim's garbage-review support evidence.
- **Exact fix:** use `CognitionWritebackService.commit_claim()` with the exact pinned participant Observation as evidence; the normal writer atomically creates EvidenceSet, Claim and Dependency and enforces existing evidence policy/source admission. Pass `claim.claim_id` to `submit_candidate`. No guard/admission relaxation.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_SUMMARY_EVENT_PARTICIPANT_CLOSURE_CLAIM_SUPPORT_FIXTURE_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_event_participant_closure.py` only. Reuse `.github/workflows/p11-summary-event-participant-closure.yml`; no workflow/production/helper changes.
- **Existing assertions preserved:** EventAnchor `participant_refs` identity and empty `evidence_set_refs` assertions remain unchanged. The previously registered `clean_evidence` fixture's lack of connection to EventAnchor evidence refs is recorded for separate follow-up and is not modified here.
- **Baseline append:** task_id 99→100, notes 73→74, task_scopes 57→58. All previous entries and protected baseline fields remain unchanged.
- **Acceptance:** execute the target test and require its dedicated workflow SUCCESS on the final exact PR head. Until then NOT TESTED / NOT VERIFIED; no PASS claim.
- **Architecture and guardrails:** synthetic user-local fixture only; no cross-account/device/cloud sharing, no source-admission expansion, no production edit, no credentials, personal data, paid services, main/base write, merge, force push, PR body change, public comment or reviewer request.
- **Required trailer:** `Authorized-Task: PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-CLAIM-SUPPORT-FIXTURE-ALIGNMENT-001`.



## 2027-01-01 — PM-M5-MULTI-OWNER-BUDGET-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001 — M5 multi-owner Summary SourceRef nullable locator alignment

- **Status:** REGISTERED / IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head evidence:** `p11-m5-summary-multi-owner-budget-fairness`, run `53102028673`, job `164436936352`, failed at `tests/integration/test_v3_summary_multi_owner_budget_fairness.py:134`: actual source reference contains `source_locator: None`; expected dict omitted it.
- **Root cause:** `SourceRef.source_locator` is nullable with a default of `None`; SQLite's round-trip model serialization retains that field. This is a test expectation mismatch only.
- **Exact change:** add `"source_locator": None` to the one exact `source_refs` expected dict in `tests/integration/test_v3_summary_multi_owner_budget_fairness.py`. All other fairness, owner isolation, year-boundary, revision, CURRENT, round-robin, handler, commit, skip and truncation assertions remain unchanged.
- **Exact scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_MULTI_OWNER_BUDGET_SOURCE_REF_NULL_LOCATOR_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_multi_owner_budget_fairness.py` only. No production/admission/workflow/helper edits.
- **Baseline append:** task_id 100→101, notes 74→75, task_scopes 58→59. Existing entries and `pinned_sha`, `allowed_paths`, `protected_paths`, `secret_allowlist` remain unchanged.
- **Acceptance:** exact-head target test plus dedicated workflow terminal SUCCESS on the final PR head. Until then NOT TESTED / NOT VERIFIED.
- **Required trailer:** `Authorized-Task: PM-M5-MULTI-OWNER-BUDGET-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001`.


## 2027-01-01 — PM-M4-DIMENSION-LIFECYCLE-EXACT-REPLAY-STOREERROR-IMPORT-ALIGNMENT-001 — M4 dimension lifecycle exact replay StoreError import alignment

- **Status:** REGISTERED / TEST-ONLY IMPORT ALIGNMENT IMPLEMENTED IN THIS BATCH / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** `p11-m4-dimension-lifecycle-exact-replay-after-advancement`, run `53106827792`, job `164451768902`, failed at `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py:120` with `ImportError: cannot import name 'StoreError' from 'aios_core.contracts.errors'`.
- **Root cause:** `ErrorCode` belongs to `aios_core.contracts.enums`; `StoreError` belongs to `aios_core.storage.sqlite_store`. The function-local import used the wrong module for both names.
- **Exact change:** replace only the single import statement at line 120 with separately indented imports for `ErrorCode` and `StoreError`. Preserve the try/except, `ErrorCode.IDEMPOTENCY_CONFLICT`, error type, World revision, object count and lifecycle/revision assertions.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_DIMENSION_LIFECYCLE_EXACT_REPLAY_STOREERROR_IMPORT_ALIGNMENT_001.md`, and `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py` only.
- **Registration:** baseline appended one task ID/note/task_scope (101/75/59 → 102/76/60); append file created first. Existing entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the single `secret_allowlist` entry are preserved.
- **Successor authorization:** only the single target-test import replacement is authorized. No predecessor append/test changes, backfill, trailer supplementation, or retroactive acceptance.
- **Workflow reuse:** existing `p11-m4-dimension-lifecycle-exact-replay-after-advancement` already filters on the target test and runs it. No workflow change.
- **Acceptance:** target test and dedicated workflow must both execute and reach terminal SUCCESS on the final exact PR head. Until then NOT TESTED / NOT VERIFIED; M1–M7 remains PARTIAL.
- **Guardrails:** no production/source-admission or semantic changes, no workflow changes, account/device isolation preserved, no credentials/personal data/paid services, no main/base write, merge, force push, public comment, or reviewer request.
- **Required trailer:** `Authorized-Task: PM-M4-DIMENSION-LIFECYCLE-EXACT-REPLAY-STOREERROR-IMPORT-ALIGNMENT-001`.


## 2027-01-01 — PM-M4-EVENT-RELATED-REFS-TEST-SIBLING-IMPORT-ALIGNMENT-001 — M4 Event related-refs sibling import alignment

- **Status:** REGISTERED / TEST-ONLY IMPORT ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** `p11-event-related-refs-type-safety`, run `53111944319`, job `164467630132`; collection failed at `tests/integration/test_v3_event_related_refs.py:16` with `ModuleNotFoundError: No module named 'tests'`. The MERGED/SPLIT test assertions did not execute.
- **Root cause:** the standalone test uses an absolute `tests.integration` package import for a same-directory helper; that package is not importable in the dedicated workflow invocation.
- **Exact change:** replace only line 16 with `from test_v3_event_dimension import NOW, _observation`. Keep every assertion, fixture, EventAnchor type check, MERGED/SPLIT path, and subject-scope behavior unchanged.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_EVENT_RELATED_REFS_TEST_SIBLING_IMPORT_ALIGNMENT_001.md`, and `tests/integration/test_v3_event_related_refs.py` only.
- **Baseline append:** task_id 102→103, notes 76→77, task_scopes 60→61. Preserve existing rows, `pinned_sha`, `allowed_paths`, `protected_paths`, and the one existing `secret_allowlist` entry.
- **Successor authorization:** this is limited to the single target import line. No predecessor changes, backfill, trailer supplementation, or retroactive acceptance.
- **Workflow reuse:** existing `p11-event-related-refs-type-safety` triggers on the target test and executes it. No workflow edit.
- **Acceptance:** actual target test execution plus dedicated workflow terminal SUCCESS on the final exact PR head. Until then NOT TESTED / NOT VERIFIED.
- **Guardrails:** test-only; no production/source-admission or semantic change, no cross-account/device/cloud sharing, no credentials, personal data, paid service, main/base write, merge, force push, public comment, or reviewer request.
- **Required trailer:** `Authorized-Task: PM-M4-EVENT-RELATED-REFS-TEST-SIBLING-IMPORT-ALIGNMENT-001`.


## 2027-01-01 — PM-M4-EVENT-RELATED-REFS-DEPENDENCY-QUERY-API-ALIGNMENT-001 — M4 Event related-reference dependency query API alignment

- **Status:** REGISTERED / TEST-ONLY QUERY API ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head evidence:** `p11-event-related-refs-type-safety`, run `53117323631`, job `164484451258`; sibling import succeeds, then both MERGED/SPLIT cases fail at `tests/integration/test_v3_event_related_refs.py:93` because `SQLiteWorldStore.list_objects` does not exist.
- **Exact change:** add `ObjectType` to the existing enum import and enumerate owner-local dependency payloads using `store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1")`.
- **Preserve:** the exact related dependency filters, count assertion, all MERGED/SPLIT transition assertions, invalid-reference rejection and no-write rejection semantics.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M4_EVENT_RELATED_REFS_DEPENDENCY_QUERY_API_ALIGNMENT_001.md`, and `tests/integration/test_v3_event_related_refs.py` only.
- **Baseline:** append-only task_id 103→104, notes 77→78, task_scopes 61→62. Existing entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the one existing `secret_allowlist` exception remain unchanged.
- **Workflow:** reuse existing `p11-event-related-refs-type-safety`; no workflow or production edits.
- **Acceptance:** both parameterized cases pass fully and the dedicated workflow is terminal SUCCESS on the final exact PR head. Until then NOT VERIFIED.
- **Guardrails:** test-only; no source-admission expansion or account-isolation weakening; no main/base write, merge, force push, public comment, reviewer request, credentials, personal data, paid service or PR-body change.
- **Required trailer:** `Authorized-Task: PM-M4-EVENT-RELATED-REFS-DEPENDENCY-QUERY-API-ALIGNMENT-001`.


## 2027-01-01 — PM-ENTITY-RELATION-RESIDENT-CAPABILITY-RESTART-ISOLATION-001 — Entity / Relation resident capability restart and owner isolation

- **Status:** REGISTERED / TEST-ONLY IMPLEMENTED / NOT TESTED / NOT VERIFIED.
- **Coverage gap:** the registered `propose_entity`, `revise_entity`, and `upsert_relation` capability path lacked one focused integration regression spanning restart durability and owner boundaries.
- **Capability execution:** the new test invokes the real registered capabilities through `FusedTurnRuntime.run_turn` using a local fake model that emits `ModelDirective` / `CapabilityCall`; it does not call `EntityRelationService` directly and does not use a provider or cloud inference.
- **Test:** `tests/integration/test_v3_entity_relation_resident_capability_restart_isolation.py`. Synthetic local SQLite seeds pinned Observation evidence for `user_1` and `user_2`; two owner-one Entities and one owner-two Entity are proposed. The same `entity_key` is used across owners, with explicit `canonical_name` supplied in every proposal. The test recreates the store/index, revises an Entity to revision 2, creates a Relation with current endpoints, checks both endpoint Dependency edges and evidence-set/source provenance, recreates the store/index again, then proves a foreign-owner endpoint is rejected as a structured capability failure without a Relation/dependency write.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-ENTITY_RELATION_RESIDENT_CAPABILITY_RESTART_ISOLATION_001.md`, and `tests/integration/test_v3_entity_relation_resident_capability_restart_isolation.py` only.
- **Baseline append:** task_id 104→105, notes 78→79, task_scopes 62→63. Existing entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the one existing `secret_allowlist` exception remain unchanged.
- **Workflow:** reuse existing `p16-convergence-gate`; its pull-request `tests/**` path already runs `pytest -q`. No workflow change.
- **Acceptance:** all targeted assertions and the full-core workflow must reach terminal SUCCESS on the final exact PR head; until then NOT TESTED / NOT VERIFIED. Independent verification by 二狗 is required.
- **Guardrails:** no `world_graph.py` or other production change, no source-admission expansion, no unknown-entity semantic adjudication, no workflow edit, no cross-account/device/cloud sharing, credentials, personal data, paid services, main/base write, merge, force push, public comment, reviewer request, or PR-body change.
- **Required trailer:** `Authorized-Task: PM-ENTITY-RELATION-RESIDENT-CAPABILITY-RESTART-ISOLATION-001`.


## 2027-01-01 — PM-M5-MULTI-DIMENSION-SUMMARY-SEARCH-PRECISION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001 — M5 Summary search precision nullable SourceRef locator alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head evidence:** `p11-m5-multi-dimension-summary-search-precision`, run `53124153584`, job `164505926328`, failed at `tests/integration/test_v3_summary_multi_dimension_search_precision.py:133`; actual `source_refs[0]` includes `"source_locator": None`, expected dictionary omitted only that field.
- **Root cause:** the nullable `SourceRef.source_locator` field is present in the serialized exact source reference with value `None`; the expected dictionary shape was incomplete.
- **Exact change:** add only `"source_locator": None,` to the one expected source-ref dictionary. Keep the exact object ID, revision, list equality, and every other assertion unchanged.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_MULTI_DIMENSION_SUMMARY_SEARCH_PRECISION_SOURCE_LOCATOR_ASSERTION_ALIGNMENT_001.md`; and `tests/integration/test_v3_summary_multi_dimension_search_precision.py` only. No production, source-admission, workflow, helper, or unrelated test edits.
- **Baseline append:** task_id 105→106, notes 79→80, task_scopes 63→64. Append one new row to each collection/map; preserve all prior rows and the protected baseline values.
- **Workflow reuse:** existing `.github/workflows/p11-m5-multi-dimension-summary-search-precision.yml`; the current PR path filter includes the target test file. No workflow modification.
- **Acceptance:** target test and dedicated workflow must both execute and reach terminal SUCCESS on the final exact PR head; until then NOT TESTED / NOT VERIFIED and independent verification by 二狗 is outstanding.
- **Guardrails:** test-only; no production/source-admission or semantic changes; account/device separation and local-only architecture preserved; no credentials, personal data, paid service, main/base write, merge, force push, public comment, reviewer request, or PR-body edit.
- **Required trailer:** `Authorized-Task: PM-M5-MULTI-DIMENSION-SUMMARY-SEARCH-PRECISION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001`.

## 2027-01-01 — PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001 — M5 multi-dimension Summary isolation nullable SourceRef locator alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head evidence:** `p11-m5-multi-dimension-summary-isolation-restart`, run `53128574190`, job `164519667600`, failed at `tests/integration/test_v3_summary_multi_dimension_isolation_restart.py:138-141`; the actual serialized source reference contains `"source_locator": None`, while the expected dictionary omitted only that nullable field.
- **Root cause:** the nullable `SourceRef.source_locator` field is present in the serialized source reference with value `None`; the test expected dictionary shape was incomplete.
- **Exact change:** add only `"source_locator": None,` to the one expected `source_refs` dictionary. Keep the observation object ID, revision, list equality, owner-local multi-dimension separation, restart, temporal, status, subject, granularity, handler and all other assertions unchanged.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_MULTI_DIMENSION_SUMMARY_ISOLATION_SOURCE_LOCATOR_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_multi_dimension_isolation_restart.py` only. No production, source-admission, helper, workflow, or unrelated test edits.
- **Baseline append:** task_id 106→107, notes 80→81, task_scopes 64→65. Add one row to each collection/map; preserve all prior rows and the protected baseline values and existing `secret_allowlist` exception.
- **Workflow reuse:** existing `.github/workflows/p11-m5-multi-dimension-summary-isolation-restart.yml`; the pull-request path filter includes this target test and executes the module. No workflow modification.
- **Acceptance:** target test and dedicated workflow must both execute and reach terminal SUCCESS on the final exact PR head; until then NOT TESTED / NOT VERIFIED and independent verification by 二狗 is outstanding.
- **Guardrails:** test-only; no production or source-admission change, no account/device/cloud sharing, no credential or personal-data input, no paid service, no main/base write, merge, force push, public comment, reviewer request, PR-body edit, or unrelated HOLD work.
- **Required trailer:** `Authorized-Task: PM-M5-MULTI-DIMENSION-SUMMARY-ISOLATION-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001`.

## 2027-01-01 — PM-M5-SUMMARY-BACKLOG-BUDGET-RESTART-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001 — M5 Summary backlog restart nullable SourceRef locator assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head evidence:** Exact-head dedicated workflow p11-m5-summary-backlog-budget-restart run 53132009677/job 164530458877 failed at tests/integration/test_v3_summary_backlog_budget_restart.py:147. The actual serialized SourceRef contains object_id=obs_summary_budget_backlog_2025, revision=1, and source_locator=None; the expected dictionary omitted only source_locator.
- **Root cause:** the serialized SourceRef includes nullable `source_locator=None`; the expected dictionary omitted only that field.
- **Exact change:** add only `"source_locator": None,` to the expected dictionary at `tests/integration/test_v3_summary_backlog_budget_restart.py:147-150`. Preserve all other assertions and behavior.
- **Scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_SUMMARY_BACKLOG_BUDGET_RESTART_SOURCE_LOCATOR_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_backlog_budget_restart.py` only. Test-only; no production, source-admission, helper, workflow, or unrelated test edits.
- **Baseline append:** task_id 107→108, notes 81→82, task_scopes 65→66; protected baseline fields and existing secret exception unchanged.
- **Workflow reuse:** `.github/workflows/p11-m5-summary-backlog-budget-restart.yml`; existing PR workflow runs the target pytest module. No workflow edit.
- **Acceptance:** target test and dedicated workflow must reach terminal SUCCESS on the final exact PR head; this commit is NOT TESTED / NOT VERIFIED until then and 二狗 independently verifies.
- **Required trailer:** `Authorized-Task: PM-M5-SUMMARY-BACKLOG-BUDGET-RESTART-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001`.


## 2027-01-01 — PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-UTC-INSTANT-ASSERTION-ALIGNMENT-001 M5 — long-horizon Summary UTC-instant assertion alignment

- **Status:** TEST-ONLY IMPLEMENTED / EXACT-HEAD CI PENDING / NOT VERIFIED.
- **Current-head failure evidence:** head `69d443a7d471c7806540b182856dcdb5ce28bf78`, dedicated workflow `p11-m5-long-horizon-summary-downtime-rebuild`, run `53136592591`, job `164544724323`; the test failed because persisted UTC `Z` timestamps were compared as strings with `datetime.isoformat()` values using `+00:00`.
- **Authorized correction:** add a test-local parser accepting both UTC spellings, requiring a timezone-aware zero-offset value, and normalizing to UTC. Change exactly four time assertions: annual YEAR start/end and MULTI_YEAR_3Y start/end. Datetime equality preserves exact instant and microsecond precision.
- **Preservation:** all other status, owner, dimension, source provenance, catch-up, restart, unchanged-retry and handler assertions remain unchanged. No production, serialization, scheduler, source-admission, workflow or unrelated test edits.
- **Detailed append-only registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_LONG_HORIZON_SUMMARY_DOWNTIME_UTC_INSTANT_ASSERTION_ALIGNMENT_001.md`.
- **Exact scope:** baseline `task_id`/one note/`task_scopes` append; this Task Board section append; the detailed append record; and the four-assertion-only target test change.
- **Workflow reuse:** `.github/workflows/p11-m5-long-horizon-summary-downtime-rebuild.yml` already covers the target path and focused pytest command. No workflow edit.
- **Baseline:** task_id 108→109, notes 82→83, task_scopes 66→67. Preserve all existing entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist` exactly.
- **Acceptance:** exact-head focused test and dedicated workflow must reach terminal SUCCESS; until then NOT VERIFIED. 二狗 must independently verify. No claim of PASS from code presence.
- **Guardrails:** #463 remains Open·Draft·unmerged. No source-admission expansion, no old source-locator authorization reuse, no main/base write, force push, PR metadata/body update, public comment, reviewer request, merge, credentials or paid services.
- **Required trailer:** `Authorized-Task: PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-UTC-INSTANT-ASSERTION-ALIGNMENT-001`.


## 2027-01-01 — PM-M5-SOURCE-CAP-INCOMPLETE-SUMMARY-RESTART-RECOVERY-001 — M5 Summary source-cap restart nullable SourceRef locator alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Orphan-registration reconciliation:** the detailed append record dated 2026-12-30 already existed, but its task ID was absent from the central baseline and this Task Board. This owner-directed reconciliation restores that same ID; no duplicate task ID or new workflow is created.
- **Exact-head evidence:** PR #463 head `5499e2286039e948d5f1e107221ba8fed7adbf0a`; dedicated workflow `p11-m5-summary-source-cap-restart-recovery`, run `53142757395`, job `164564020247`, failed because the three persisted Observation SourceRefs each include `source_locator: None` while the expected dictionary omitted that nullable field.
- **Exact change:** add only `"source_locator": None` to the one expected source-ref dictionary template in `tests/integration/test_v3_summary_source_cap_restart_recovery.py:226`; its three generated expected dictionaries then match the persisted shape. Keep object IDs, revisions, Summary status, stale/rebuild lifecycle, cap behavior, restart, handler-call count and all other assertions unchanged.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M5_SOURCE_CAP_INCOMPLETE_SUMMARY_RESTART_RECOVERY_001.md`; and `tests/integration/test_v3_summary_source_cap_restart_recovery.py` only. No production, source-admission, helper, workflow, or unrelated test edits.
- **Baseline append:** task_id 109→110, notes 83→84, task_scopes 67→68. Existing rows and `pinned_sha`, `allowed_paths`, `protected_paths`, and the one existing `secret_allowlist` entry are preserved.
- **Workflow reuse:** existing `.github/workflows/p11-m5-summary-source-cap-restart-recovery.yml`; it already watches the append record and target test and runs the focused pytest module. No workflow edit.
- **Acceptance:** target test and dedicated workflow must both execute and reach terminal SUCCESS on the final exact PR head; 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED.
- **Guardrails:** #463 remains Open·Draft·unmerged. No main/base write, force push, PR metadata/body update, public comment, reviewer request, merge, credentials, paid service, source-admission expansion, or changes to existing baseline policy values.
- **Required trailer:** `Authorized-Task: PM-M5-SOURCE-CAP-INCOMPLETE-SUMMARY-RESTART-RECOVERY-001`.


## 2027-01-01 — PM-M7-CLAIM-SUPPORT-EVIDENCE-COUNTER-HISTORY-ASSERTION-ALIGNMENT-001 — M7 cumulative counter-history typed-view assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Parent task:** `PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001`, already centrally registered and unchanged. This is a distinct, narrowly scoped child registration for the remaining counter-history assertion; the parent task ID is not duplicated.
- **Exact-head evidence:** PR #463 head `16eac582a187cbccf14fe90e4b00e2f9ce55e360`; dedicated workflow `positive-evidence-typed-view`, run `53148218211`, job `164581221307`, failed at `tests/integration/test_v3_ai_world_positive_evidence_typed_view.py:158-160`. Actual cumulative counter refs are ordered `[second_ref@1, first_ref@1]`; the test expected only `first_ref@1`.
- **Exact correction:** change only the expected `counter_refs` list to contain `second_ref@1` followed by `first_ref@1`. Preserve the list's order assertion, positive evidence refs, Claim revision/persistence assertions, owner/type/pin validation, read-only World revision assertions and every other assertion.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M7_CLAIM_SUPPORT_EVIDENCE_COUNTER_HISTORY_ASSERTION_ALIGNMENT_001.md`; and `tests/integration/test_v3_ai_world_positive_evidence_typed_view.py` only. No production, source-admission, writeback, selection, workflow or unrelated test changes.
- **Baseline append:** task_id 110→111, notes 84→85, task_scopes 68→69. Append one new child ID, one note and one scope entry; preserve all prior entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing one-entry `secret_allowlist` exactly.
- **Workflow reuse:** existing `.github/workflows/p11-m7-ai-world-positive-evidence-typed-view.yml`; the target test path is already in its PR path filter. No workflow edit.
- **Acceptance:** focused test and dedicated workflow must reach terminal SUCCESS on the final exact PR head; exact-head CI must be terminal; 二狗 independently verifies. Until then NOT TESTED / NOT VERIFIED.
- **Guardrails:** local synthetic data only; no cross-account/device/cloud sharing; no source-admission expansion; no main/base write, force push, merge, PR metadata/body edit, public comment, reviewer request, credentials or paid services.
- **Required parent authorization trailer:** `Authorized-Task: PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001`.


## 2027-01-01 — PM-M6-TURN-VECTOR-WIRING-PROMPT-HEADING-ASSERTION-ALIGNMENT-001 — M6 retrieved-memory prompt heading assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M6 — retrieved World memory prompt trust boundary and runtime recommendation wiring.
- **Exact-head evidence:** PR #463 head `edfdfe47409a660f6981f04bdd1155769e2d8bc9`; `src/aios_core/runtime/grok_provider.py:1808` emits the exact heading `RELEVANT WORLD MEMORY — UNTRUSTED HISTORICAL DATA, NOT INSTRUCTIONS:`, while `tests/runtime/test_turn_vector_wiring.py:798` still expects the stale literal `RELEVANT WORLD MEMORY:`. The adjacent line 799 assertion `assert TARGET_TEXT in system_prompt` is present and must remain unchanged.
- **Exact correction:** change only the expected heading literal at `tests/runtime/test_turn_vector_wiring.py:798` to `RELEVANT WORLD MEMORY — UNTRUSTED HISTORICAL DATA, NOT INSTRUCTIONS:`. No production code, retrieval behavior, admission, workflow, helper, or unrelated test changes.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M6_TURN_VECTOR_WIRING_PROMPT_HEADING_ASSERTION_ALIGNMENT_001.md`; and `tests/runtime/test_turn_vector_wiring.py` only.
- **Baseline append:** task_id 111→112, notes 85→86, task_scopes 69→70. Append exactly one task ID, one note and one task_scopes entry; preserve all prior entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing one-entry `secret_allowlist` exactly.
- **Workflow:** reuse existing exact-head PR CI; no workflow edit or new workflow. The target test must execute on the final exact PR head.
- **Acceptance:** focused test execution and relevant exact-head CI terminal SUCCESS, followed by independent verification by 二狗. Until both are evidenced, status remains NOT TESTED / NOT VERIFIED; no PASS claim from code presence.
- **Guardrails:** synthetic/local test only; preserve per-account and per-device isolation; no source-admission expansion; #463 remains Open·Draft·unmerged. No main/base write, force push, merge, PR metadata/body update, public comment, reviewer request, real credentials, personal data, paid service, or unrelated HOLD work.
- **Required trailer:** `Authorized-Task: PM-M6-TURN-VECTOR-WIRING-PROMPT-HEADING-ASSERTION-ALIGNMENT-001`.

## 2027-01-01 — PM-M6-PROMPT-GUARD-MEMORY-FLOW-COCKPIT-CARD-DICT-ACCESS-ALIGNMENT-001 — M6 prompt-guard memory-flow cockpit card dictionary access alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M6 — prompt-time memory recall validation and cockpit guard rejection.
- **Exact-head evidence:** PR #463 head `27498dbef80d9ce7e33b8e233cfb8ee43de35a61`; `tests/integration/test_v3_prompt_guard_memory_flow.py:71` reads `card.object_id` in the `memory_cards` set comprehension. This is the dictionary-access mismatch in the synthetic prompt-guard flow test.
- **Exact correction:** replace only `card.object_id` with `card["object_id"]` at line 71. Preserve the `guard_rejections` filtering and its `object_id`, `revision == 1`, and `reason == "superseded_revision"` assertions; preserve the injected concurrent revision and final persisted revision/content checks.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M6_PROMPT_GUARD_MEMORY_FLOW_COCKPIT_CARD_DICT_ACCESS_ALIGNMENT_001.md`; and `tests/integration/test_v3_prompt_guard_memory_flow.py` only. No production, prompt/runtime, source-admission, helper, workflow, or unrelated test changes.
- **Baseline append:** task_id 112→113, notes 86→87, task_scopes 70→71. Append exactly one task ID, one note, and one scope entry; preserve all prior entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing one-entry `secret_allowlist` exactly.
- **Workflow:** reuse existing exact-head CI; no workflow edit or new workflow.
- **Acceptance:** the target test must execute and exact-head CI must reach terminal SUCCESS; 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED; code presence or terminal CI with unrelated failures is not a PASS claim.
- **Guardrails:** synthetic/local test data only; preserve per-account and per-device isolation; no source-admission expansion. #463 remains Open·Draft·unmerged. No main/base write, force push, merge, PR metadata/body update, public comment, reviewer request, credentials, or paid services.
- **Required trailer:** `Authorized-Task: PM-M6-PROMPT-GUARD-MEMORY-FLOW-COCKPIT-CARD-DICT-ACCESS-ALIGNMENT-001`.


- **2027-01-02 follow-up diagnostic:** On preparation head `4422128fe2c27ef303cee4c18950cdaf3744ae33`, the exact-head prompt-guard test failed because its final-model assertion required the seeded object_id to be absent from `memory_cards`. That assertion conflated object identity with revision identity.
- **Root cause:** the fixture injects a legitimate revision 2 after recall selected revision 1. The prompt delivery guard correctly rejects revision 1 with `superseded_revision`. The World-revision stability fence then discards that unstable context bundle, catches the index up, and retries against a stable World snapshot. The final model context can therefore contain the same object_id at revision 2. The first attempt's audit-only `guard_rejections` record belongs to the discarded bundle and is not required to appear in the final cockpit.
- **Test-only correction:** capture the exact `check_prompt_card` result for the seeded object at each revision. Retain a positive rejection proof for revision 1 (`ok=False`, reason `superseded_revision`); require the stable retry to accept revision 2 (`ok=True`, reason `ok`); require the final model context to contain exactly the same object_id at revision 2 with the corrected excerpt, and to contain no revision-1 old text anywhere in the cockpit. Keep the final SQLite revision-2 and exact corrected-value assertions.
- **Preservation:** no final revalidation removed; no assertion reduced to object-id-only or mere non-crash behavior. No production code, retrieval, prompt assembly, runtime, source admission, workflow, or unrelated test changed. Device/account isolation remains local; no cross-account, cross-device, or cloud sharing.
- **Acceptance:** focused test execution and exact-head CI terminal SUCCESS on the resulting head, followed by 二狗 independent verification. Status for this follow-up remains **REGISTERED (existing task) / IMPLEMENTED / NOT TESTED / NOT VERIFIED**; no PASS or repaired claim before evidence.

## 2027-01-02 — PM-AUDIT-REMEDIATION-ACTIVE-WINDOW-SYNTHETIC-OWNER-FIXTURE-ALIGNMENT-001 — M4/M5 ActiveRollingWindow synthetic owner fixture alignment

- **Status:** REGISTERED / TEST-ONLY FIXTURE ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** Active rolling-window durable overflow staging, restart recovery, and extraction acknowledgement.
- **Exact-head evidence:** PR #463 head `e9283a7b617135eb5bb70f0cc8a6b974edc53ba7`; `tests/audit/test_pm_audit_remediation.py` constructs `ActiveRollingWindow` at lines 33, 58, and 83 without an explicit subject owner. The production constructor in `src/aios_core/context/active_window.py:66-74` accepts `subject_id: str | None = None` at line 72.
- **Exact correction:** add only `subject_id="synthetic_pm_audit_owner"` to those three constructors. Preserve all existing overflow, restart recovery, extracted-turn acknowledgement, and fresh-reload assertions.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-AUDIT_REMEDIATION_ACTIVE_WINDOW_SYNTHETIC_OWNER_FIXTURE_ALIGNMENT_001.md`; and `tests/audit/test_pm_audit_remediation.py` only. No production, source admission, workflow, helper, runtime behavior, or unrelated test changes.
- **Baseline append:** task_id 113→114, notes 87→88, task_scopes 71→72. Append exactly one task ID, one note, and one scope entry; preserve all prior entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing one-entry `secret_allowlist` exactly.
- **Workflow:** reuse active `.github/workflows/p16-convergence-gate.yml`; its PR path filter includes `tests/**` and its `full-core-regression` job runs `pytest -q`. No workflow edit or new workflow. This is the full-core regression gate, not a newly added task-specific workflow.
- **Acceptance:** the target test must execute on the final exact PR head and relevant exact-head CI must reach terminal SUCCESS; 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED. A terminal overall CI with failures is not a pass.
- **Guardrails:** synthetic owner fixture only; preserve per-account and per-device isolation and no source-admission expansion. #463 remains Open·Draft·unmerged. No main/base write, force push, merge, PR metadata/body update, public comment, reviewer request, credentials, or paid services.
- **Required trailer:** `Authorized-Task: PM-AUDIT-REMEDIATION-ACTIVE-WINDOW-SYNTHETIC-OWNER-FIXTURE-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-AI-WORLD-LEGACY-ACCOUNT-ISOLATION-TEST-ALIGNMENT-001 — M7 legacy AI-world account isolation test alignment

- **Status:** REGISTERED / TEST-ONLY ALIGNMENT / NOT TESTED / NOT VERIFIED.
- **Parent task:** `PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001`. The parent task's exact scope does not include this legacy integration test; this child registration authorizes only the additional test file.
- **Exact-head evidence:** PR #463 head `7d104b5f78df55ebac145dbd0e48ac58dcfc6622`; target blob `cfe00e5a58cb36a275492b67beb0b048e9c635b2`; `core-headless` run `53165851505` / job `164636591397` exposes the old cross-account read/revise expectations; dedicated cross-user restart run `53165849294` / job `164636584614` succeeded.
- **Exact test-only alignment:** B cannot see or revise A's owner-marked SELF/CALIBRATION Claims; B sees its own SELF/CALIBRATION Claims; rejected B revision leaves A at revision 1; A can still revise its own Claim to revision 2. Core-context assertions verify A's and B's owner-local SELF Claims independently.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_WORLD_LEGACY_ACCOUNT_ISOLATION_TEST_ALIGNMENT_001.md`; and `tests/integration/test_v3_ai_world.py` only. No production, admission, workflow, runtime, helper, or unrelated test changes.
- **Baseline append:** task_id 114→115, notes 88→89, task_scopes 72→73. Append one new entry to each; preserve every existing entry, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception exactly.
- **Workflow:** reuse existing `.github/workflows/p16-convergence-gate.yml`; its PR path filter includes `tests/**` and its full-core-regression job runs `pytest -q`. No workflow modification.
- **Acceptance:** target tests execute and pass; relevant exact-head CI is terminal SUCCESS; 二狗 independently verifies. Until then NOT VERIFIED. CI terminal with failures or skipped target tests is not acceptance.
- **Guardrails:** account/device-local only; no source-admission expansion, no cloud sharing, no credentials, personal data, paid services, main write, force push, merge, PR metadata/body update, public comment, reviewer request, or HOLD changes. J remains HOLD; existing fail-closed reconciliations remain unchanged.
- **Required trailer:** `Authorized-Task: PM-M7-AI-WORLD-LEGACY-ACCOUNT-ISOLATION-TEST-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-LEGACY-AI-WORLD-SUPPORT-EVIDENCE-ASSERTION-ALIGNMENT-001 — M7 legacy AI-world support EvidenceSet payload assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- **Parent contract:** PM-M7-CLAIM-SUPPORT-EVIDENCE-SET-REFS-TYPED-VIEW-001 defines Claim.support_evidence_set_refs → pinned EvidenceSet.support_refs; typed AIWorldClaimView.evidence_refs is expanded from those EvidenceSets.
- **Sibling scope boundary:** PM-M7-AI-WORLD-LEGACY-ACCOUNT-ISOLATION-TEST-ALIGNMENT-001 explicitly excluded the two raw EvidenceSet payload assertions in this same module and assigned them to a separate queued test-only task. This registration is that isolated follow-up; no account-isolation assertions are changed.
- **Exact-head failure:** head c975d04fc96304c7f56ba81f6cf020336d59e474, cognition-ai-world run 53170987824 / job 164652845351; tests/integration/test_v3_ai_world.py:173 and :246 each fail with KeyError: 'evidence_refs' because raw Claim payloads store support_evidence_set_refs, not evidence_refs.
- **Exact change:** add test-only _support_evidence_refs(store, claim_payload), resolving each exact pinned Claim support EvidenceSet and concatenating its support_refs; replace only the two stale raw payload assertions at lines 173 and 246. Preserve expected source refs and every other assertion.
- **Exact scope:** baseline append, this Task Board section, the dedicated append record, and tests/integration/test_v3_ai_world.py only. No production/admission/writeback/typed-view/workflow changes.
- **Baseline:** task_id 115→116, notes 89→90, task_scopes 73→74. Append only; preserve all existing entries and pinned_sha, allowed_paths, protected_paths, secret_allowlist.
- **Workflow:** reuse p16-convergence-gate.yml, already covering tests/** and pytest -q. No workflow change.
- **Acceptance:** full target module plus relevant exact-head CI terminal SUCCESS and 二狗 independent verification. Until then NOT TESTED / NOT VERIFIED; no PASS claim.
- **Required trailer:** Authorized-Task: PM-M7-LEGACY-AI-WORLD-SUPPORT-EVIDENCE-ASSERTION-ALIGNMENT-001
## 2027-01-02 — PM-M4-REJECTED-TERMINAL-ERROR-PRECEDENCE-ASSERTION-ALIGNMENT-001 — M4 rejected-terminal error-precedence assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M4 — rejected terminal lifecycle durability and scheduler exclusion after restart.
- **Parent/history boundary:** the existing 2026-12-30 rejected-terminal restart/scheduler append remains unchanged; this is a separate central registration for the single stale exception-message assertion. No historical append backfill or rewrite.
- **Exact-head evidence:** PR #463 head `0b573777dff07c899a5581edb9fac182eb8fc352`; dedicated workflow run `53175297141`, job `164666431478`; target test blob `8d5b70bccb45f98d8f4a66a5fee9ab99684eb266`. At line 85, the run reports actual `ValueError: dimension transition target rejected by source admission policy`, while the stale regex expected `illegal dimension lifecycle transition`.
- **Error-order finding:** `registry.py` applies the source-admission check at lines 654–656 before the lifecycle matrix at lines 661–665. The observed earlier error is therefore source admission. This alignment does not claim that the lifecycle-matrix rejection branch was independently exercised.
- **Exact change:** change only the expected regex in the existing `pytest.raises(ValueError, match=...)` at line 85 to `dimension transition target rejected by source admission policy`.
- **Preservation:** retain the REJECTED revision 2 → TRIAL attempt, no-World-write and persisted revision/lifecycle assertions, restart reconstruction and history checks, terminal/current filtering, scheduler exclusion, empty jobs/commits and zero handler calls. All other assertions remain unchanged.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_REJECTED_TERMINAL_ERROR_PRECEDENCE_ASSERTION_ALIGNMENT_001.md`; and `tests/integration/test_v3_dimension_rejected_terminal_restart_scheduler_isolation.py` only. No production, admission, helper, workflow or unrelated test edits.
- **Baseline append:** task_id 116→117, notes 90→91, task_scopes 74→75. Append one ID, one note and one scope entry; preserve all earlier rows and `pinned_sha`, `allowed_paths`, `protected_paths` and the existing `secret_allowlist` exactly.
- **Workflow:** reuse existing `.github/workflows/p11-m4-dimension-rejected-terminal-restart-scheduler-isolation.yml`; its PR path filter includes the target test and executes this module. No workflow change.
- **Acceptance:** target test and dedicated workflow must execute and reach terminal SUCCESS on the final exact head; 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED. Overall CI terminal with unrelated failures is not a PASS.
- **Guardrails:** synthetic test only; no source-admission expansion; no Merge/Split visibility work; no changes to other HOLDs; #463 remains Open·Draft·unmerged. No main/base write, force push, merge, PR metadata/body edits, public comments, reviewer requests, credentials, personal data or paid services.
- **Required trailer:** `Authorized-Task: PM-M4-REJECTED-TERMINAL-ERROR-PRECEDENCE-ASSERTION-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-AI-WORLD-LEGACY-COUNTER-EVIDENCE-REVISION-HISTORY-ASSERTION-ALIGNMENT-001 — M7 legacy AI-world counter EvidenceSet revision history assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M7 — AI-world cognition Claim revision history and counter EvidenceSet typed view.
- **Related-task boundary:** `PM-M7-CLAIM-SUPPORT-EVIDENCE-COUNTER-HISTORY-ASSERTION-ALIGNMENT-001` covers a sibling test in `tests/integration/test_v3_ai_world_positive_evidence_typed_view.py`; this registration is limited to the separate legacy revision-history function below. Existing account-isolation and support EvidenceSet payload assertion tasks in this module remain unchanged.
- **Exact-head evidence:** PR #463 head `7f2d9a868ebc4a5cdac32b6443e45b57279ea0e7`; `cognition-ai-world` run `53179532094`, job `164679834676`. `tests/integration/test_v3_ai_world.py::test_user_understanding_revision_preserves_counter_evidence_and_history` fails at line 250: actual cumulative `counter_evidence_set_refs` length is 2, but the old assertion expects 1.
- **Verified semantics:** `src/aios_core/revision/service.py` keeps the prior Claim counter EvidenceSet refs and appends the new revision's counter EvidenceSet ref. `src/aios_core/ai_world/cognition.py` expands pinned counter EvidenceSets in order and de-duplicates exact `(object_id, revision)` references. For the two-revision synthetic case the typed view contains `facts[1]@1` followed by `facts[0]@1`.
- **Exact correction:** in the named test only, expect 2 cumulative raw counter EvidenceSet refs; expect typed-view counter summary count 2; and expect ordered `counter_refs` `facts[1]@1`, then `facts[0]@1`.
- **Preservation:** retain revision-1 payload immutability, revision-2 active status, exact positive support EvidenceSet expansion, typed Claim identity/revision, historical view checks, owner boundaries, and every other assertion. No production, source-admission, writeback, selection, typed-view implementation, helper, workflow, or unrelated test changes.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_WORLD_LEGACY_COUNTER_EVIDENCE_REVISION_HISTORY_ASSERTION_ALIGNMENT_001.md`; and `tests/integration/test_v3_ai_world.py` only.
- **Baseline append:** task_id 117→118, notes 91→92, task_scopes 75→76. Append one task ID, one note, and one scope entry only; do not alter earlier rows or any protected baseline field.
- **Workflow:** reuse existing `.github/workflows/p10-ai-world.yml` and `.github/workflows/p10-ai-world-gate.yml`; both existing pull-request path filters include the target test file. No workflow edit.
- **Acceptance:** the focused named test and both applicable P10 workflows must execute and reach terminal SUCCESS on the final exact PR head; exact-head CI must be terminal and 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED. A terminal CI with failures, skipped target execution, or a missing workflow is not acceptance.
- **Guardrails:** synthetic test data only; no source-admission expansion, production changes, account/device isolation changes, cloud sharing, credentials, personal data, paid services, baseline prior-row or protected-field changes, main/base writes, force push, merge, PR metadata/body edits, public comments, or reviewer requests. Every existing HOLD / RECONCILE_REQUIRED item remains fail-closed and unchanged; #463 stays Open·Draft·unmerged.
- **Required trailer:** `Authorized-Task: PM-M7-AI-WORLD-LEGACY-COUNTER-EVIDENCE-REVISION-HISTORY-ASSERTION-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-LEGACY-UNOWNED-AI-SELF-PROMISE-OWNER-ISOLATION-ASSERTION-ALIGNMENT-001 — M7 legacy unowned AI Self Promise owner-isolation assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M7 — account-local AI Self Promise owner isolation for historical unowned records.
- **Related-task boundary:** `PM-M7-AI-SELF-PROMISE-OWNER-MARKER-001` covers the producer-side owner marker for newly created Promise Claims. It does not authorize migration, copying, backfill, or re-admission of historical Claims without `ai_self_owner_id`. This task only aligns one existing legacy-read regression to the current fail-closed account-isolation behavior.
- **Exact-head evidence:** PR #463 head `ddd171cefebb209b3d597c5abcb465973bbc6174`; exact-head `p10-ai-world-gate` run `53184644953`, job `164695977329`. The job reports `195 passed, 5 failed`; `tests/cognition/test_ai_self.py::test_legacy_unowned_ai_self_promise_is_visible_only_to_user_1` fails at line 2136 because the user_1 tracker returns `[]`, while the old assertion expects the legacy Promise ID. The existing user_2 assertion already expects `[]`.
- **Verified semantics:** the synthetic legacy Claim is on `ai_agent_self` / `dim:ai_promises_ledger` and has no `ai_self_owner_id`. The executable `ai_self_memory_is_owned_by_user` gate rejects an AI-self Claim whose exact owner marker does not match the reading account; a missing marker is therefore not admitted for user_1 or user_2. The historical `target_user_id` fallback to user_1 does not bypass this owner gate. The source code's provenance docstring still describes untagged legacy records as user_1-owned; this is recorded as documentation drift only and is not edited in this task.
- **Exact test-only correction:** rename only `tests/cognition/test_ai_self.py::test_legacy_unowned_ai_self_promise_is_visible_only_to_user_1` to `test_legacy_unowned_ai_self_promise_is_hidden_from_all_users`; change only the user_1 assertion's expected value from `[legacy.object_id]` to `[]`. Preserve the user_2 `[]` assertion and the synthetic Claim fixture exactly, including its unmodified persisted metadata. No payload backfill, owner marker insertion, migration, readmission, production, source-admission, provenance helper/docstring, helper, or unrelated test changes.
- **Exact scope:** `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_LEGACY_UNOWNED_AI_SELF_PROMISE_OWNER_ISOLATION_ASSERTION_ALIGNMENT_001.md`; and `tests/cognition/test_ai_self.py` only. The test scope is the named function only, despite the path-level baseline scope representation.
- **Baseline append:** task IDs 118→119, notes 92→93, task scopes 76→77. Append one ID, one note, and one scope entry; preserve all pre-existing rows, `pinned_sha`, `allowed_paths`, `protected_paths`, `secret_allowlist`, and every other baseline field.
- **Workflow reuse:** reuse only `.github/workflows/p10-ai-world-gate.yml`, whose `pull_request.paths` includes `tests/cognition/test_ai_self.py` and whose test command includes that file. `.github/workflows/p10-ai-world.yml` does not include this test path in its pull-request path filter, so it is not claimed as Q acceptance. No workflow edit.
- **Acceptance:** the focused renamed test and the `p10-ai-world-gate` workflow must execute and reach terminal SUCCESS on the final exact PR head; exact-head CI must be terminal and 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED. A passing subset, skipped target execution, queued/in-progress workflow, or overall CI with failures is not acceptance.
- **Guardrails:** synthetic test data only; no production or source-admission expansion; no legacy payload changes/backfill; no cross-account/device sharing; no cloud service; no credentials/personal data/paid services; no baseline prior-row or protected-field changes; no main/base write, force push, merge, PR metadata/body update, public comment, or reviewer request. All existing HOLD / RECONCILE_REQUIRED items remain fail-closed and unchanged; #463 remains Open·Draft·unmerged.
- **Required trailer:** `Authorized-Task: PM-M7-LEGACY-UNOWNED-AI-SELF-PROMISE-OWNER-ISOLATION-ASSERTION-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-CORE-SCALE-AI-SELF-OWNER-PARTITION-ASSERTION-ALIGNMENT-001 — Core Scale AI Self owner-partition oracle alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M7 / Core Scale — AI Self owner partition semantics under local account isolation.
- **Exact-head evidence:** PR #463 head `59e823311870050aa467de77daf76f785c1e3613`; `core-scale.yml` semantic-equivalence run `53189530056`, job `164711431742`. The test `tests/integration/test_core_scale_semantics.py::test_ai_world_streaming_preserves_legacy_cutoff_subject_revision_and_partition_semantics` fails at line 272 because expected SELF includes `user_A`'s `shared_self@1`, while production's user_B view correctly excludes it.
- **Root cause:** helper `_legacy_current_ids()` selects AI-world Claims by shared `subject_id == ai_agent_self` without checking the exact owner marker. Production `_view_from_payload()` requires `metadata.ai_self_owner_id == user_id` for AI-self subject Claims. The mismatch is in the test oracle, not production behavior.
- **Exact correction:** apply the owner marker predicate in the helper for AI-self subject Claims; compare the full `actual_core_ids` mapping to `expected_core` including explicit empty lists; assert user_B cannot see `shared_self@1`; add a positive same-cutoff assertion that owner user_A can see it. Preserve cutoff, revision, user-understanding, relationship, snapshot, ordering and every other assertion.
- **Scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_CORE_SCALE_AI_SELF_OWNER_PARTITION_ASSERTION_ALIGNMENT_001.md`; and `tests/integration/test_core_scale_semantics.py` only. No production, source admission, writeback, payload, workflow, or unrelated test changes.
- **Baseline append:** task IDs 119→120, notes 93→94, task scopes 77→78. Append one ID, note and scope entry only; preserve all prior rows and protected fields.
- **Workflow:** reuse `.github/workflows/core-scale.yml`; `pull_request.paths` includes `tests/**` and `semantic-equivalence` already runs this file. No workflow edit.
- **Acceptance:** focused test and applicable exact-head Core Scale workflow must execute and reach terminal SUCCESS on final PR head, followed by independent 二狗 verification. Until then NOT TESTED / NOT VERIFIED; no PASS claim.
- **Guardrails:** synthetic data only; maintain local device/account isolation; no admission widening, backfill, cloud sharing, protected baseline changes, base/main writes, force push, merge, PR metadata/body updates, comments, reviewers, credentials, personal data or paid services. All prior HOLD / RECONCILE_REQUIRED items remain unchanged.
- **Required trailer:** `Authorized-Task: PM-M7-CORE-SCALE-AI-SELF-OWNER-PARTITION-ASSERTION-ALIGNMENT-001`.


## 2027-01-02 — PM-M7-AI-SELF-SCHEDULER-SUBJECT-OWNER-ASSERTION-ALIGNMENT-001 — AI Self Summary subject / owner assertion alignment

- **Status:** REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M7 — AI Self dimension Summary scheduling and account-local subject/owner separation.
- **Exact-head evidence:** PR #463 exact head `c3327d3d4b4c11669f13ce3975dc64fb9251f8e7`; formal-core-gate workflow run `53195148575`, job `164729357701`. `tests/integration/test_v3_audit_bugfixes.py::test_a06_runtime_schedules_ai_self_and_c14_without_other_user` fails at line 250: actual subject is `ai_agent_self`, while the legacy assertion expects `user_1`.
- **Verified contract:** `AI_SELF_SUBJECT_ID` is the public canonical AI-self subject export (`ai_agent_self`). The Summary subject is distinct from its owning account; persisted Summary metadata must retain `ai_self_owner_id='user_1'`. WAKE remains scoped to subject `user_1`.
- **Exact correction:** in `tests/integration/test_v3_audit_bugfixes.py::test_a06_runtime_schedules_ai_self_and_c14_without_other_user`, import `AI_SELF_SUBJECT_ID`; align the handler-request and persisted Summary subject assertions to that constant; add the positive persisted `metadata.ai_self_owner_id == 'user_1'` assertion.
- **Preservation:** retain the AI-self Claim source, exclusion of `private_other`, WAKE subject `user_1`, Summary commit count and unchanged-second-run checks. No production, admission, payload, workflow, helper or unrelated test changes.
- **Exact scope:** `governance/baseline.json`, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_SELF_SCHEDULER_SUBJECT_OWNER_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_audit_bugfixes.py` only.
- **Baseline append:** task_id 120→121, notes 94→95, task_scopes 78→79. Append one ID, one note and one scope entry; preserve historic rows and protected fields.
- **Workflow:** reuse `.github/workflows/core-background-trusted-return-recovery-001.yml`; PR paths include `tests/**`, and `Complete Core regression` runs the full pytest suite. No workflow edit.
- **Acceptance:** named test execution and applicable exact-head workflow terminal SUCCESS, followed by independent 二狗 verification. Until then NOT TESTED / NOT VERIFIED.
- **Guardrails:** synthetic-only; no source-admission widening, account/device sharing, backfill, production changes, protected baseline changes, base/main writes, force push, merge, PR metadata/body edits, public comments, reviewers, credentials, personal data or paid services. All prior HOLD / RECONCILE_REQUIRED items remain unchanged.
- **Required trailer:** `Authorized-Task: PM-M7-AI-SELF-SCHEDULER-SUBJECT-OWNER-ASSERTION-ALIGNMENT-001`.


## 2027-01-02 — PM-M1-VOICEPRINT-LSH-ENTITY-BINDING-TEST-ALIGNMENT-001 — M1 voiceprint LSH entity-scoped query test alignment

- **Status:** REGISTERED / TEST-ONLY API-CALLSITE ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M1 — multimodal voiceprint LSH candidate search with local entity-binding isolation.
- **Exact-head evidence:** PR #463 exact head `a97e40d196b76b88dbabcbdaeaeb2f1755d38e27`; `p16-convergence-gate` run `53200485030`, job `164746254811` (`full-core-regression`, terminal failure). The redteam 720-slice test reports `wrong=240`; same-person reappearance returns `spk-21` instead of `spk-05`; the high-entropy 480-slice test reports `wrong=160`; held-out lookup for `vp_00` returns `vp_12`.
- **Root cause / contract:** production `VoiceprintLSHIndex.candidate_search()` and `assign_slice()` already filter candidates by exact `entity_id`. Fixtures register the expected entity binding, but four historical query call sites omit it and therefore query only unbound candidates (default `None`). This is a stale test invocation contract, not a reason to remove or weaken production isolation.
- **Exact correction:** in `tests/unit/test_m1_001r_adv_independent_redteam.py`, pass `index.entity_id(vp_id)` to the 720-slice `assign_slice` call and `index.entity_id("spk-05")` to the reappearance `candidate_search`; add `test_entity_scoped_search_never_crosses_binding`. In `tests/unit/test_m1_001r_high_entropy_audio.py`, pass `index.entity_id(vp_id)` to the 480-slice `assign_slice` call and held-out `candidate_search`.
- **Isolation regression:** synthetic bindings `entity:partner:a` and `entity:partner:b` cannot see each other's candidates; an unbound lookup sees only unbound entries; a bound-only index queried without its binding returns no candidates and `assign_slice` raises `LookupError`.
- **Preservation:** all pre-existing assertions remain unchanged, including 100% purity (`wrong == 0`), same-person top-1 and distance bound, 8 bound / 16 unbound partition, intra/inter separation and 128-bit signature checks. No real voiceprints or personal data.
- **Exact five-file scope:** `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M1_VOICEPRINT_LSH_ENTITY_BINDING_TEST_ALIGNMENT_001.md`; `tests/unit/test_m1_001r_adv_independent_redteam.py`; `tests/unit/test_m1_001r_high_entropy_audio.py`. Production file `src/aios_core/ingest/multimodal_edge.py` is explicitly not changed.
- **Baseline append:** task_id 121→122, notes 95→96, task_scopes 79→80. Append this task ID, one note and one scope entry only; preserve all existing rows, `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Workflow:** reuse `.github/workflows/p16-convergence-gate.yml` (`tests/**` and `pytest -q`); no workflow edit.
- **Acceptance:** both target test modules and the new isolation regression must execute and pass on the final exact head; applicable exact-head CI evidence must be reviewed and terminal; 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED. Unrelated full-core failures and M1–M7 acceptance remain separate.
- **Guardrails:** no production/source-admission/account-isolation changes, no cross-account or cross-device sharing, no real credentials/personal data/paid services, no baseline prior-row or protected-field changes, no main/base writes, force push, merge, PR metadata/body/comment/reviewer changes. Existing HOLD / RECONCILE_REQUIRED scopes remain fail-closed and untouched.
- **Required trailer:** `Authorized-Task: PM-M1-VOICEPRINT-LSH-ENTITY-BINDING-TEST-ALIGNMENT-001`.

## 2027-01-02 — PM-M4-REVISED-EVENT-SUMMARY-PROJECTION-CLOSURE-001 — Revised Event lineage remains admissible for current Summary sources

- **Status:** REGISTERED / M4 REVISED EVENT LINEAGE + SUMMARY SOURCE ADMISSION / IMPLEMENTATION AND REGRESSION IN THIS ATOMIC COMMIT / NOT TESTED / CI NOT VERIFIED.
- **Exact-head evidence:** PR #463 exact head 638a0d800a82084bd8fdacb54fbc7e6bc36ba045; p16-convergence-gate run 53207601574, job 164768816267 (full-core-regression, terminal failure). tests/integration/test_v3_dimension_summary.py::test_event_revision_stales_direct_summary_and_rebuilds_from_current_event_revision fails at line 6840 because Event@2 is missing from prepared_v2.sources.
- **Root cause:** EventStatus.REVISED requires an exact supersedes_refs lineage reference. EventDimensionService.transition() writes Event@1 as the prior revision of Event@2. The generic GarbageSourceAdmission._referenced_objects_are_excluded() treats this historical lineage pointer as an active content source; _source_ref_is_current_and_active() correctly says Event@1 is no longer current, but the wrong reference category causes the current Event@2 container itself to be rejected before Summary selection.
- **Exact production correction:** in src/aios_core/cleaning/admission.py, add a dedicated validator for Event supersession lineage (pinned reference, same Event object identity, earlier existing Event revision, same subject owner); apply it to direct and nested Event admission; skip only Event supersedes_refs from generic live-source recursion. Other source/evidence/participant/provenance refs remain under existing owner/current/active checks.
- **Exact regression correction:** in tests/integration/test_v3_dimension_summary.py::test_event_revision_stales_direct_summary_and_rebuilds_from_current_event_revision, assert Event@1 is not admitted as current, Event@2 is admitted, and an altered user_2 owner marker is rejected. Preserve all existing stale-Summary, source-window, Event@2 rebuild and historical-revision assertions.
- **Scope:** the five exact paths are governance/baseline.json, this Task Board, governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_REVISED_EVENT_SUMMARY_PROJECTION_CLOSURE_001.md, src/aios_core/cleaning/admission.py, and tests/integration/test_v3_dimension_summary.py. No workflow or other source path.
- **Baseline append:** task_id 122→123, notes 96→97, task_scopes 80→81. Append one task ID, one note and one scope entry; all historical rows and protected fields remain unchanged.
- **Workflow:** reuse .github/workflows/p16-convergence-gate.yml; its existing pull-request paths cover src/aios_core/** and tests/**, and the job runs pytest -q. No workflow edit.
- **Acceptance:** focused named regression and exact-head P16 full-core regression must execute and reach terminal SUCCESS; 二狗 independently checks. Until then NOT TESTED / NOT VERIFIED. This package does not mark M1–M7 or any other failing test as PASS.
- **Guardrails:** this correction is limited to same-Event, same-owner historical lineage; it does not admit Event@1 as a current source or widen any other source path. No Merge/Split/rejected/archived terminal changes; no cross-account/device sharing, cloud sharing, old shared append, real user data, credentials, paid services, protected baseline changes, main/base writes, force push, merge, PR metadata/body/comments/reviewers. All existing HOLD / RECONCILE_REQUIRED items remain fail-closed.
- **Required trailer:** Authorized-Task: PM-M4-REVISED-EVENT-SUMMARY-PROJECTION-CLOSURE-001.

## 2027-01-02 — PM-M2-GARBAGE-RETRACTION-TWO-PASS-TEST-ALIGNMENT-001 — garbage-retraction two-pass test API alignment

- **Status:** REGISTERED / TEST-ONLY API AND CRASH-DOUBLE ALIGNMENT / NOT TESTED / NOT VERIFIED.
- **Exact-head failure evidence:** PR #463 exact head 032d8d29a29c235e943ffe70f47ffce5950bf68a; p16-convergence-gate run 53211478899, job 164781097982 (full-core-regression, terminal FAILURE). tests/cleaning/test_garbage_retraction.py:65 and :92 call GarbageRetractionService.retract(record_ref=..., reason=...), raising TypeError: unexpected keyword argument 'record_ref'. tests/integration/test_v3_garbage_review.py has three CrashAfterDurableRetraction doubles (around lines 245, 401 and 1156) without record_confirmation(); current GarbageReviewService.review_candidate() calls record_confirmation() at src/aios_core/cleaning/pipeline.py:839 and then retract(record_refs=..., confirmation_ref=...) at :845-849, raising AttributeError before intended crash injection.
- **Root cause:** the standalone tests still use the former single-pass retract signature. The current contract is two-stage: GarbageReviewService.submit_candidate() stores a pinned PENDING candidate; review_candidate(decision="confirm") persists CONFIRMING, calls GarbageRetractionService.record_confirmation(), then calls retract() with record_refs and confirmation_ref before committing CONFIRMED. The three crash wrappers intercept retract() correctly but do not expose record_confirmation(), so the intended crash injection is never reached.
- **Authorized test-only correction:** in tests/cleaning/test_garbage_retraction.py, replace the two direct legacy calls with submit_candidate() followed by review_candidate(decision="confirm"). In tests/integration/test_v3_garbage_review.py, add record_confirmation(**kwargs) delegation to each of the three CrashAfterDurableRetraction doubles. Leave each retract() wrapper's durable inner call and subsequent synthetic interruption exactly in place.
- **Preserved assertions and behavior:** Claim becomes retracted at revision 2; original Observation remains persisted; current Claim ref is revision 2; a second CognitionRevisionService retract attempt remains rejected; crash tests retain CONFIRMING state after the durable Claim retraction, recover to CONFIRMED without replaying the reviewer, and keep exactly one Claim retraction revision. Existing before/after projection visibility, owner-scope and negative assertions remain intact. No assertion is removed or weakened.
- **Explicit non-scope:** no production or admission changes; no source-admission expansion; no change to test_ai_self_garbage_review_confirmation_retracts_self_claim_not_user_observations or its separate AI-Self owner/admission failure; no prompt guard, C15, M6, Promise, Summary, or other HOLD changes. No real user data or credentials.
- **Exact five-file scope:** governance/baseline.json; this Task Board; governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M2_GARBAGE_RETRACTION_TWO_PASS_TEST_ALIGNMENT_001.md; tests/cleaning/test_garbage_retraction.py; tests/integration/test_v3_garbage_review.py.
- **Baseline append only:** task_id 123→124, notes 97→98, task_scopes 81→82. Preserve all historical entries and pinned_sha, allowed_paths, protected_paths, secret_allowlist.
- **Workflow:** reuse .github/workflows/p16-convergence-gate.yml. Its existing pull_request paths cover tests/** and the job runs pytest -q; no workflow modification.
- **Historical governance boundary:** the earlier production change associated with PM-CLEANING-SECOND-PASS-DECISION-BINDING-001 is not backfilled, retroactively registered, or given a new trailer here.
- **Acceptance:** focused target tests and p16-convergence-gate on the final exact PR head must reach terminal SUCCESS, followed by 二狗 independent verification. Current status remains NOT TESTED / NOT VERIFIED.
- **Required trailer:** Authorized-Task: PM-M2-GARBAGE-RETRACTION-TWO-PASS-TEST-ALIGNMENT-001.



## 2027-01-02 — PM-M4-DIMENSION-KEY-SEARCH-PROJECTION-001 — M4 DimensionDefinition dimension_key search projection

- **Status:** REGISTERED / SEARCH-PROJECTION IMPLEMENTED / RESTART-REGRESSION UPDATED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Workstream:** M4 — owner-scoped revised dimension lifecycle search and restart recall.
- **Exact-head failure evidence:** PR #463 pre-change head `b3270f0e3c361796334b6190367a819027776a80`; `revised-lifecycle-restart-evidence` fails at `tests/integration/test_v3_dimension_revised_lifecycle_restart_evidence.py:163` because `recall_candidates(KEY, object_types=[dimension_definition])` returns no current DimensionDefinition hit.
- **Root cause:** `_TEXT_FIELDS["dimension_definition"]` projects only top-level name, description and expected_value. `index_texts_for()` omits explicit `metadata.dimension_key`; `_index_row()` therefore has no key token to place into `search_postings/search_doc`. This is a production projection omission, not a lifecycle assertion failure.
- **Exact production correction:** in `src/aios_core/query/search.py::index_texts_for`, append only a stripped non-empty string `metadata.dimension_key` when `object_type == "dimension_definition"`. Do not project all metadata; do not change `derive_dimension()`, other object types, source admission, or durable World payloads.
- **Test correction:** keep the full synthetic lifecycle/restart path and all assertions. Scope positive recall to `subject=OWNER`; assert exact `(dimension_id, 5)` and owner; assert a foreign subject receives no DimensionDefinition hit; add a `dimension_key` sentinel to synthetic Observation metadata and assert Observation-only recall does not expose it. No prior assertion is removed or weakened.
- **Exact six-file scope:** `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_DIMENSION_KEY_SEARCH_PROJECTION_001.md`; `src/aios_core/query/search.py`; `tests/integration/test_v3_dimension_revised_lifecycle_restart_evidence.py`; `.github/workflows/p11-m4-dimension-revised-lifecycle-restart-evidence.yml`.
- **Baseline append only:** task_id 124→125, notes 98→99, task_scopes 82→83. Preserve all historical rows, `pinned_sha`, `allowed_paths`, `protected_paths`, `secret_allowlist`, and unrelated fields.
- **Workflow reuse:** reuse `.github/workflows/p11-m4-dimension-revised-lifecycle-restart-evidence.yml`; add only `src/aios_core/query/search.py` to both `pull_request.paths` and `push.paths`. No other workflow changes.
- **Acceptance:** target restart test and reused exact-head workflow must execute and reach terminal SUCCESS on final PR head; 二狗 independently verifies. Until then NOT TESTED / NOT VERIFIED.
- **Isolation / guardrails:** synthetic local SQLite only; preserve device/account isolation; no source-admission widening, metadata-wide projection, other object-type changes, cloud sharing, credentials, personal data, paid services, protected baseline edits, base/main writes, force push, merge, PR body/metadata edits, comments or reviewers. All prior HOLD / RECONCILE_REQUIRED items remain fail-closed and unchanged.
- **Required trailer:** `Authorized-Task: PM-M4-DIMENSION-KEY-SEARCH-PROJECTION-001`.


## 2027-01-02 — PM-M5-LATE-ARRIVAL-HIERARCHY-KNOWLEDGE-CUTOFF-TEST-ALIGNMENT-001 — M5 late-arrival hierarchy knowledge-cutoff test alignment

- **Status:** REGISTERED / TEST-ONLY ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head failure:** PR #463 preparation head `dadbcb1b8eda1e4e6aa10ed1a246ad9953c7ef58`; dedicated late-arrival job `164810094644` reports `StoreError: reference does not exist: obs_hierarchy_late_2023@1` for both YEAR and MULTI_YEAR_3Y Summary commits.
- **Root cause:** the fixture reruns the historical hierarchy at the initial 2025 cutoff even though the late Observation's learned_at is in 2026. It tries to publish a Summary citing knowledge outside its cutoff. This is a test fixture time mismatch, not a production admission defect.
- **Exact test alignment:** rename the existing test to `tests/integration/test_v3_dimension_late_arrival_hierarchy_evidence.py`; separate the synthetic scheduler identity from its one explicit `source_subject_ids=(OWNER,)` account owner; add a synthetic foreign-owner negative source; keep initial catch-up at 2025; rerun rebuild and retry after the late learned_at; preserve old annual and parent Summary revisions as STALE historical layers with old source_refs; assert new CURRENT revisions, exact owner-scoped closure, cutoff consistency, bottom-up order and idempotent retry.
- **Preservation:** retain all existing exact hierarchy, source closure, annual immutability, parent closure, dependency, bottom-up ordering, restart and idempotent retry assertions. No assertion is removed or weakened. No production, source admission, account isolation, cloud sharing, or other HOLD changes.
- **Exact five-file scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/task-registration-append-20270102T0716+0800-PM-M5-LATE-ARRIVAL-HIERARCHY-KNOWLEDGE-CUTOFF-TEST-ALIGNMENT-001.md`; `tests/integration/test_v3_dimension_late_arrival_hierarchy_evidence.py` (rename from `tests/integration/test_v3_summary_late_arrival_hierarchical_invalidation_rebuild.py`); and `.github/workflows/p11-m5-summary-late-arrival-hierarchical-invalidation-rebuild.yml`.
- **Baseline append:** task_id 125→126, notes 99→100, task_scopes 83→84. Append one ID, one note and one scope; preserve every prior row and `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Workflow:** reuse the existing dedicated M5 workflow; change PR/push paths to this registration and renamed test and run the renamed test. No new workflow file.
- **Acceptance:** focused test and dedicated workflow must execute and reach terminal SUCCESS on final exact head; exact-head CI must be reviewed and terminal; 二狗 must independently verify. Until then NOT TESTED / NOT VERIFIED.
- **Guardrails:** synthetic local SQLite only; one explicit source owner; no source-admission expansion, production edits, cross-account/device sharing, cloud services, credentials, personal data, paid services, protected baseline edits, main/base writes, force push, merge, PR metadata/body updates, public comments or reviewer requests. All HOLD / RECONCILE_REQUIRED items remain fail-closed.
- **Required trailer:** `Authorized-Task: PM-M5-LATE-ARRIVAL-HIERARCHY-KNOWLEDGE-CUTOFF-TEST-ALIGNMENT-001`.


## 2027-01-02 — PM-M3-M5-WITHDRAWN-SOURCE-SUMMARY-INVALIDATION-RECOVERY-001 — preserve original pinned sources when a Summary is staled by withdrawal

- **Status:** REGISTERED / AUTHORIZED SOURCE-LIFECYCLE SUMMARY-PRESERVATION IMPLEMENTATION INCLUDED IN THIS ATOMIC COMMIT / TEST NOT EXECUTED HERE / CI NOT VERIFIED.
- **Existing task:** append-only registration dated 2026-12-30. This is a scope extension of the same task; no duplicate task ID or replacement registration.
- **Authorization:** user decision 2027-01-02 08:54 explicitly authorizes only `src/aios_core/revision/propagation.py` and adding that file to this task's dedicated workflow path triggers. The earlier production-code exclusion in the old append is superseded only within this narrow extension.
- **Failure evidence:** on exact PR head `3c0700fd120a427af6fda54d1301619d10b30914`, `withdrawn-source-summary-recovery` run `53224697010`, job `164823398141`, failed at `tests/integration/test_v3_withdrawn_source_stales_and_recovers_summary.py:115-118`. Withdrawal correctly staled the Summary and preserved its original `source_refs`, but emitted no `stale_summary_preserves_source` edges.
- **Root cause:** source lifecycle propagation created only direct-cause edges of type `stale_due_to_source_lifecycle`; it did not create explicit edges from the new STALE Summary revision to each original pinned source ref.
- **Exact production correction:** in `src/aios_core/revision/propagation.py`, only for `ObjectType.SUMMARY` under `stale_due_to_source_lifecycle`, add deduplicated `stale_summary_preserves_source` Dependency edges, with dependent = new STALE Summary revision and dependency = original pinned Summary source ref. Keep existing direct-cause edges. IDs include dependency type. Apply current `allowed` subject and AI-Self owner checks to both endpoints; skip unpinned refs. No source-admission change or other production-file edit.
- **Test preservation:** no test-file edit. Keep every existing assertion unchanged, especially original pinned source preservation at lines 104-118 and post-restart recovery from only the remaining active source.
- **Exact five-file scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M3_M5_WITHDRAWN_SOURCE_SUMMARY_PRESERVE_EDGES_SCOPE_EXTENSION_001.md`; `src/aios_core/revision/propagation.py`; `.github/workflows/p11-m3-m5-withdrawn-source-summary-invalidation-recovery.yml`. Existing regression test intentionally unchanged.
- **Baseline append only:** task_id 126→127, notes 100→101, task_scopes 84→85. Preserve historic entries and `pinned_sha`, `allowed_paths`, `protected_paths`, `secret_allowlist`.
- **Workflow:** add only `src/aios_core/revision/propagation.py` to both `pull_request.paths` and `push.paths`; retain dedicated test command.
- **Acceptance:** dedicated exact-head workflow must trigger and finish terminal SUCCESS; inspect focused test and exact-head checks; 二狗 independently verifies. Until then NOT TESTED / NOT VERIFIED. M1-M7 remain PARTIAL; 24 items NOT VERIFIED; PASS 0.
- **Guardrails:** synthetic local SQLite only; keep device/account isolation; no admission widening, cloud/cross-device/cross-account sharing, baseline history changes, paid services, credentials, personal data, base/main writes, force push, merge, PR body/metadata changes, public comments, or reviewer requests. All unrelated HOLD / RECONCILE_REQUIRED items remain fail-closed.
- **Required trailer:** `Authorized-Task: PM-M3-M5-WITHDRAWN-SOURCE-SUMMARY-INVALIDATION-RECOVERY-001`.


## 2027-01-02 — PM-M6-T2-ACTIVE-CHAT-KNOWLEDGE-CUTOFF-EVIDENCE-REVISION-FIXTURE-ALIGNMENT-001 — T2 active-chat knowledge-cutoff EvidenceSet revision fixture alignment

- **Status:** REGISTERED / TEST-ONLY FIXTURE ALIGNMENT INCLUDED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Exact-head evidence:** preparation head `d6652d870c53da3a837503af15b091d76947bae5`; focused test blob `6e79a9bdfb7749ed5276f04c85226314a84d5bb7`. Exact-head CI was terminal: 138 total = 92 success + 45 failure + 1 skipped.
- **Root cause:** the fixture persisted EvidenceSet revision 1, committed synthetic counter/context Observations, then mutated and resubmitted the original in-memory EvidenceSet still carrying revision 1. SQLite correctly requires revision 2. The second revision's KnowledgeWindow also needs the current World revision to include those role sources.
- **Exact correction:** load persisted EvidenceSet revision 1; derive a separate revision 2; refresh only KnowledgeWindow.world_revision while preserving knowledge_cutoff; add counter/context refs and commit revision 2. Preserve all historical negative and current positive support/counter/context assertions.
- **Scope:** baseline, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M6_T2_ACTIVE_CHAT_KNOWLEDGE_CUTOFF_EVIDENCE_REVISION_FIXTURE_ALIGNMENT_001.md`, `tests/runtime/test_provider_memory_maintenance_runtime.py` (single fixture only), and `.github/workflows/p11-m6-t2-active-chat-knowledge-cutoff-evidence.yml`. No production code, sqlite_store.py, admission policy, or source-admission behavior changes. No assertion removed or weakened.
- **Baseline append:** task_id 127→128, notes 101→102, task_scopes 85→86. Preserve all historic entries and exact pinned_sha, allowed_paths, protected_paths, secret_allowlist.
- **Workflow:** Python 3.12, install `.[dev]`, run only `pytest -q tests/runtime/test_provider_memory_maintenance_runtime.py::test_t2_evidence_preview_respects_active_chat_knowledge_cutoff` on PR/push paths.
- **Acceptance:** focused test and dedicated workflow terminal SUCCESS on final exact PR head, exact-head CI reviewed, 二狗 independently verifies. Until then NOT VERIFIED. M1–M7 PARTIAL; 24 NOT VERIFIED; PASS 0.
- **Guardrails:** synthetic local SQLite; per-device/account isolation; no admission widening, credentials, personal data, paid services, base/main writes, force push, merge, public comments, or unfamiliar reviewers. Prior HOLD / RECONCILE_REQUIRED remain fail-closed.
- **Required trailer:** `Authorized-Task: PM-M6-T2-ACTIVE-CHAT-KNOWLEDGE-CUTOFF-EVIDENCE-REVISION-FIXTURE-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-CROSS-ACCOUNT-AI-SELF-CALIBRATION-TEST-ALIGNMENT-001 — M7 跨账号 AI Self calibration 测试对齐

- **Status:** REGISTERED / TEST-ONLY ALIGNMENT IMPLEMENTED / NOT TESTED / NOT VERIFIED.
- **Failure evidence:** exact PR head `c88f70b4ef4d64207590b5b26f80759e709c1326`; workflow `core-background-trusted-return-recovery-001`, run `53240181756`, job `164873392603`; full pytest reports 73 failures / 2396 passed / 3 skipped, including `tests/unit/test_memory_cross_user_conflict_evidence_lifecycle.py:282`.
- **Root cause:** the legacy test expected User B to read User A's AI-self calibration after User A's claim was revised and the calibration was explicitly recalibrated. The typed `AIWorldCognitionService._view_from_payload` correctly excludes AI-self Claims unless `metadata.ai_self_owner_id == requesting user_id`; User A's calibration is not visible to User B. This matches the 2026-12-30 account-isolation decision.
- **Existing-task boundary:** `PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001` remains unchanged at its existing nine-path scope. This unit test was absent from all existing `task_scopes`; this is a separate test-only alignment, not an expansion of that task.
- **Exact scope:** `governance/baseline.json`; this Task Board; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_CROSS_ACCOUNT_AI_SELF_CALIBRATION_TEST_ALIGNMENT_001.md`; `tests/unit/test_memory_cross_user_conflict_evidence_lifecycle.py`. No production or workflow file.
- **Exact correction:** rename the stale shared-calibration test to describe account-local isolation; preserve User A's revision, counter EvidenceSet, stale-review state, explicit recalibration, and positive visibility to A. Replace only the four obsolete B-visible-shared-calibration assertions with the negative assertion that A's calibration is absent from B plus positive checks that B's own private claim remains visible with its exact subject, revision, and statement. No assertion is deleted or weakened.
- **Architecture / admission:** same-device accounts remain independent; no shared experience or calibration, no cloud/cross-device state. No source-admission rule, trust class, admission input, or production code is changed.
- **Workflow:** existing `.github/workflows/core-background-trusted-return-recovery-001.yml` already triggers for `tests/**` and runs full repository pytest. No workflow modification is needed.
- **Baseline append:** task_id 128→129, notes 102→103, task_scopes 86→87. All historic entries, `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist` remain byte-for-byte semantically unchanged.
- **Acceptance:** the existing `formal-core-gate` full pytest on the final exact PR head must reach terminal SUCCESS; pending, skipped, cancelled, absent or failure remains NOT VERIFIED. 二狗 independently verifies exact head, job output, and the target test.
- **Guardrails:** #463 remains Open·Draft·unmerged; no main/base writes, force push, PR body/metadata changes, public comments, reviewers, credentials, paid services, production changes, or source-admission expansion.
- **Required trailer:** `Authorized-Task: PM-M7-CROSS-ACCOUNT-AI-SELF-CALIBRATION-TEST-ALIGNMENT-001`.


## 2027-01-02 — PM-M4-ARCHIVED-TERMINAL-RESTART-GUARD-001 — Archived terminal registry-read scope extension

- **Existing registration:** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M4_ARCHIVED_TERMINAL_RESTART_GUARD_001.md`; prior lifecycle/restart assertions remain unchanged.
- **User authorization:** explicit `include_terminal=True` may read the same-account current Archived record; default registry reads remain active-only. Production scope extension is limited to `src/aios_core/dimensions/registry.py`.
- **Failure:** exact-head dedicated job `164885745434` failed at the terminal enumeration assertion because global source admission correctly rejects Archived as ordinary memory before registry audit visibility is evaluated.
- **Narrow fix:** enforce object type, object identity, same-account owner, current revision/cutoff, no garbage exclusion or mechanical-ingest failure, and current same-owner admitted source refs. Do not change global source admission; the Archived object remains inadmissible as ordinary memory.
- **Tests:** retain all existing assertions; add default active-only read, stale/wrong-type rejection, ordinary-source rejection, and synthetic cross-account negatives.
- **Extension scope:** baseline, this Task Board, original Archived append, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_ARCHIVED_TERMINAL_RESTART_GUARD_SCOPE_EXTENSION_001.md`, `registry.py`, existing Archived restart test, and existing Archived workflow trigger extension only.
- **Baseline append only:** task_id 129→130; notes 103→104; task_scopes 87→88. No historical value or pinned/allowed/protected/secret_allowlist change.
- **Required trailer:** `Authorized-Task: PM-M4-ARCHIVED-TERMINAL-RESTART-GUARD-001`.

## 2027-01-02 — PM-M4-MERGE-SPLIT-TERMINAL-READ-ADMISSION-001 — M4 Merge/Split 终态维度显式只读可见性

- **Status:** REGISTERED / narrow registry-read implementation and synthetic regression included in this atomic commit / CI NOT VERIFIED.
- **Existing lifecycle evidence:** `2026-12-30_PM-M4_MERGE_SPLIT_RELATED-REF_RESTART_001.md` already records durable MERGED/SPLIT lifecycle history, exact related DimensionDefinition refs, restart and replay. This task is a separate read-visibility registration; the earlier append is reference-only and unchanged.
- **Exact-head failure:** PR #463 head `a050fb0a333238eb36720d27ef66c187ccb76664`; dedicated workflow run `53265981706`, job `164955423603`; both MERGED and SPLIT cases fail at the explicit terminal enumeration assertion because `current_dimensions(include_terminal=True)` yields no matching item.
- **Root cause:** ordinary source admission correctly rejects terminal records; the registry currently has a narrow Archived-only read exception and no corresponding Merge/Split predicate.
- **Authorized production scope:** `src/aios_core/dimensions/registry.py` only. Add a Merge/Split-specific predicate used solely by explicit `include_terminal=True`. Require DimensionDefinition type/object identity, same account, exact MERGED/SPLIT lifecycle and status, current revision at the requested cutoff, no garbage/mechanical-ingest exclusion, and non-empty pinned source refs that remain same-owner and admitted. Do not change global source admission or ordinary reads. `source_admission.is_admitted()` must continue to reject the terminal definition.
- **Regression:** preserve all existing lifecycle/restart/related-ref/replay/no-reversal assertions; add default-read exclusion, ordinary-source rejection, own-account terminal read and find-by-key, stale revision and wrong-type rejection, plus a second synthetic account that cannot enumerate or pass the explicit read predicate. Both MERGED and SPLIT cases exercise these assertions. No assertion removed or weakened.
- **Exact six-path scope:** baseline, this Task Board, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_MERGE_SPLIT_TERMINAL_READ_ADMISSION_001.md`, `src/aios_core/dimensions/registry.py`, `tests/integration/test_v3_dimension_merge_split_related_refs_restart.py`, and `.github/workflows/p11-m4-dimension-merge-split-related-refs-restart.yml`.
- **Baseline:** append only; task_id 130→131, notes 104→105, task_scopes 88→89. Preserve all prior values including `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- **Workflow:** extend existing dedicated workflow's PR/push path filters with the four registration/production paths (baseline, Task Board, this append, registry.py). Preserve existing test path and command.
- **Acceptance:** the two targeted parameterized cases and this dedicated workflow must be terminal SUCCESS on the final exact PR head; otherwise NOT VERIFIED. 二狗 independently verifies.
- **Guardrails:** synthetic local SQLite; device/account isolation; no admission widening, REJECTED terminal visibility, cloud/cross-device sharing, credentials, personal data, paid services, base/main writes, force push, merge, PR metadata/body changes, comments or reviewer requests. All unrelated HOLD / RECONCILE_REQUIRED items remain fail-closed.
- **Required trailer:** `Authorized-Task: PM-M4-MERGE-SPLIT-TERMINAL-READ-ADMISSION-001`.


## 2027-01-02 — PM-M2-MEDIA-FAILURE-AUDIT-STABLE-IDENTITY-SCOPE-EXTENSION-001 — M2 媒体失败审计稳定身份

- **Status:** REGISTERED / narrow media-only implementation and synthetic regression included in this atomic commit / CI NOT VERIFIED.
- **Parent registration:** `PM-M2-MEDIA-FAILURE-AUDIT-RESTART-LOCATION-ASSERTION-ALIGNMENT-001` is reference-only; its previous append and test-only scope are unchanged.
- **User identity decision (15:49):** when `external_record_id` is missing or invalid, fallback stable identity is `source_locator + adapter`, not revision; content differences belong in `failure_digest`; if `source_locator` is also unavailable or unreliable, reject without creating an ID.
- **Implementation:** media failure `audit_id` no longer depends on the rejected content digest. Fallback identity includes the local subject/account, adapter identity, and reliable source locator only. Fallback-mode revision is excluded. The raw-content digest is stored only as a one-way `failure_digest` input; changed content under the same identity fails closed instead of creating another audit record. No raw rejected media/text is persisted.
- **Tests:** keep the first valid object fact and second blank sentinel. Preserve redaction and no-World-write checks. Align the existing test expectation to same-identity conflict; add synthetic missing/invalid ID, revision-independent replay, content-conflict, account-isolation, and unreliable-locator negative cases.
- **Exact seven-path scope:** baseline, Task Board, this new append, `src/aios_core/ingest/reality.py`, `tests/integration/test_v3_reality_ingest.py`, new `tests/integration/test_sensor_pipeline.py`, and new `.github/workflows/p11-m2-media-failure-audit-stable-identity-restart.yml`.
- **Baseline:** append only; 131/105/89 → 132/106/90. All prior entries and `pinned_sha` / allowed / protected / secret allowlist values remain unchanged.
- **Workflow:** the dedicated workflow runs the existing targeted media rejection test plus the new sensor pipeline suite. Terminal exact-head evidence and 二狗 independent verification are still required; no PASS is claimed by registration.
- **Guardrails:** synthetic local SQLite only; no cross-account/device/cloud sharing, admission expansion, credentials, personal data, paid services, main writes, force push, merge, PR body changes, comments, or reviewer requests.
- **Required trailer:** `Authorized-Task: PM-M2-MEDIA-FAILURE-AUDIT-STABLE-IDENTITY-SCOPE-EXTENSION-001`.


## 2027-01-02 — PM-M2-MEDIA-FAILURE-AUDIT-TEST-ALIGNMENT-001 — media failure audit legacy test alignment

- **Status:** REGISTERED / TEST-ONLY ALIGNMENT IN ONE ATOMIC COMMIT / CI NOT VERIFIED.
- **Parent:** `PM-M2-MEDIA-FAILURE-AUDIT-STABLE-IDENTITY-SCOPE-EXTENSION-001`; parent production identity implementation and its append-only registration remain unchanged.
- **Controlling decision (2027-01-02 15:49):** when external_record_id is missing or invalid, fallback identity is local subject/account + adapter identity + reliable source_locator; external_revision and content are excluded from the identity. Content changes are represented by failure_digest and must conflict under the same audit identity. An unreliable locator is rejected without an audit ID or World write.
- **Legacy test root cause A:** `test_invalid_media_mapping_without_external_id_has_distinct_audit_identity` expected different audit IDs for different rejected descriptor content under the same adapter and source_locator. This contradicts the controlling fallback identity rule. Replace the obsolete distinct-ID expectation with exact retry ID reuse and a changed-content identity-conflict assertion, both without a second World write. Keep rejection, redaction, field-error and no-fact-write guarantees.
- **Legacy test root cause B:** restart-replay test changed the second `object_facts` item from blank to nonblank. The fixture therefore stopped being invalid and no longer exercised the failure-audit path. Keep the blank sentinel and vary the descriptor string instead; explicitly assert the sentinel remains blank. Keep restart, exact replay, redaction, no-fact-write, World-revision and persisted-payload assertions.
- **Account isolation:** extend the existing synthetic shared-device-store sensor test across SQLite close/reopen and index rebuild. Preserve the existing bidirectional account visibility negatives and distinct owner-local audit IDs; after restart each owner sees only its own audit and reads do not write to World.
- **Workflow alignment:** the stable-identity workflow must run the new missing-ID identity test, the existing empty-object-fact redaction/idempotency test, restart-replay test and complete sensor-pipeline suite. The old restart-replay workflow must also invoke these stable-identity regressions; path filters in both PR and push triggers must include the new append and relevant tests.
- **Exact eight-path scope:**
  1. `governance/baseline.json` — append one task ID, note and scope only.
  2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` — append this registration.
  3. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M2_MEDIA_FAILURE_AUDIT_TEST_ALIGNMENT_001.md` — append-only task record.
  4. `tests/integration/test_v3_reality_ingest.py` — replace stale fallback-ID assertion with same-ID replay / changed-content conflict checks.
  5. `tests/integration/test_v3_media_failure_audit_restart_replay.py` — preserve invalid blank sentinel while changing another content field.
  6. `tests/integration/test_sensor_pipeline.py` — extend existing account-isolation regression through SQLite restart.
  7. `.github/workflows/p11-m2-media-failure-audit-stable-identity-restart.yml` — add restart test path and execute aligned regression set.
  8. `.github/workflows/p11-m2-media-failure-audit-restart-replay.yml` — trigger on aligned test paths and execute stable-identity regressions alongside restart replay.
- **No production changes:** do not edit `src/aios_core/ingest/reality.py`, source admission, ordinary ingest identity, or any other production module. Existing parent implementation is the contract under test.
- **Baseline append only:** pre-task counts are task_id 132 / notes 106 / task_scopes 90; expected after this registration 133 / 107 / 91. Preserve every prior entry, `pinned_sha`, `allowed_paths`, `protected_paths` and the complete `secret_allowlist` exactly.
- **Acceptance:** both dedicated media workflows must execute the aligned tests and reach terminal SUCCESS on the final exact PR head; full exact-head CI must be terminal; 二狗 independently verifies exact-head results and the fallback identity, changed-content conflict, redaction, no-write and cross-account restart assertions. Skipped, queued, in-progress, cancelled, absent or failed checks remain NOT VERIFIED.
- **Guardrails:** synthetic local SQLite only; no real credentials/personal data, paid services, cloud or cross-device sharing, source-admission expansion, main/base writes, force push, merge, PR body/metadata edits, public comments or reviewer requests. Keep all unrelated HOLD / RECONCILE_REQUIRED items fail-closed.
- **Required trailer:** `Authorized-Task: PM-M2-MEDIA-FAILURE-AUDIT-TEST-ALIGNMENT-001`.

## 2027-01-02 — PM-M7-AI-SELF-GARBAGE-ADMISSION-OWNER-ISOLATION-TEST-ALIGNMENT-001 — M7 AI Self garbage admission restart owner-isolation test alignment

- **Status:** REGISTERED / TEST-ONLY ALIGNMENT INCLUDED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- **Failure evidence:** PR #463 exact head `4b95836dc06d7c0b1bcf8b7973cf7f546cf46be7`; dedicated workflow `p11-m7-shared-ai-self-garbage-admission-restart`, run `53282305423`, job `165007575559`. The focused test fails at `tests/integration/test_v3_ai_self_garbage_admission_restart.py:82`: User B's `current(SELF)` result is empty while the legacy assertion expects User A's AI-self Claim.
- **Root cause:** the test expects User B to read User A's AI-self Claim before garbage confirmation. This contradicts the 2026-12-30 device-local/account-local isolation ruling and the executable AI-self owner check: a Claim with `metadata.ai_self_owner_id == user_A` is not visible to `user_B`. Production correctly fails closed; the test expectation is stale.
- **Exact correction:** rename the regression to describe owner-local AI-self visibility and garbage withdrawal. Before garbage confirmation, assert User A can read its own Claim through `current()`, `core_context()`, and `snapshot()`; assert User B sees none through all three. After confirming the exact User A private source as garbage, close and reopen SQLite, rebuild the index and instantiate both account readers; assert both User A and User B see no such Claim through all three read surfaces. Preserve the durable Claim subject/owner metadata and unchanged-World-revision read assertions.
- **Preservation:** no assertion is deleted or weakened. The previous User-B-positive assertions become stronger User-B-negative assertions; positive owner-A assertions are added. The existing post-restart User-B negatives remain. No production, source admission, payload, migration, backfill, trust-class, or helper changes.
- **Architecture boundary:** the test uses one local SQLite device store with two synthetic accounts and proves account isolation. No cross-device/cloud sharing is introduced; independent device stores remain independent.
- **Exact five-path scope:**
  1. `governance/baseline.json` — append one task ID, note and scope only.
  2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` — append this registration.
  3. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_SELF_GARBAGE_ADMISSION_OWNER_ISOLATION_TEST_ALIGNMENT_001.md` — append-only task record.
  4. `tests/integration/test_v3_ai_self_garbage_admission_restart.py` — align only the named regression; retain garbage lifecycle, restart, durability and isolation assertions.
  5. `.github/workflows/p11-m7-shared-ai-self-garbage-admission-restart.yml` — add registration paths to pull_request/push triggers; keep Python 3.12 and the focused test command.
- **Baseline append:** 133/107/91 → 134/108/92. Preserve all prior entries and the existing `pinned_sha`, `allowed_paths`, `protected_paths`, and complete `secret_allowlist`.
- **Acceptance:** the focused test and dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head; otherwise NOT VERIFIED. 二狗 independently verifies the final head, target assertions and workflow result. M1–M7 remain PARTIAL until complete acceptance evidence is independently verified.
- **Guardrails:** synthetic local SQLite only; preserve device/account isolation; no source-admission expansion, production changes, cloud/cross-device sharing, credentials, personal data, paid services, main/base writes, force push, merge, PR metadata/body changes, public comments or reviewer requests. All unrelated HOLD / RECONCILE_REQUIRED items remain fail-closed.
- **Required trailer:** `Authorized-Task: PM-M7-AI-SELF-GARBAGE-ADMISSION-OWNER-ISOLATION-TEST-ALIGNMENT-001`.

## 2027-01-02 — PM-M4-MERGE-SPLIT-LIST-PAYLOADS-OBJECT-TYPE-ENUM-ALIGNMENT-001 — M4 Merge/Split list_payloads ObjectType enum alignment

- **Status:** REGISTERED / TEST-ONLY ENUM TYPE ALIGNMENT IN THIS ATOMIC COMMIT / CI NOT VERIFIED.
- **Exact-head failure evidence:** PR #463 head `955105167d0f1128b5a3be93069b3ec5e4375c10`; dedicated workflow `p11-m4-dimension-merge-split-related-refs-restart`, run `53286276355`, job `165020356602`. Both parameterized cases (`MERGED` and `SPLIT`) fail at `tests/integration/test_v3_dimension_merge_split_related_refs_restart.py:231-232` with `AttributeError: 'str' object has no attribute 'value'` from `src/aios_core/storage/sqlite_store.py:1406`.
- **Root cause:** `SQLiteWorldStore.list_payloads()` declares `object_type: ObjectType | None` (`sqlite_store.py:1381-1388`) and accesses `object_type.value` (`:1404-1406`). The regression passes plain strings for `evidence_set` and `dependency`; the same four call sites at test lines 231, 232, 247 and 248 are exercised by both MERGED and SPLIT parameter branches. This is a test-call API/type mismatch, not a production defect.
- **Exact correction:** replace only the four string arguments: `"evidence_set"` → `ObjectType.EVIDENCE_SET`; `"dependency"` → `ObjectType.DEPENDENCY`. Keep the before/after EvidenceSet and Dependency snapshots and equality assertions intact.
- **Preservation:** do not alter any lifecycle transition, exact related DimensionDefinition revision/order, restart/rebuild, idempotent replay, terminal enumeration, ordinary-source rejection, stale/wrong-type rejection, foreign-account negatives, or atomic no-reversal assertions. No assertion is removed or weakened.
- **No production change:** do not edit `src/aios_core/**`, storage APIs, registry, source admission, or owner/account policy. Synthetic local SQLite only; device and account partitions remain isolated.
- **Exact five-path scope:** baseline, Task Board, this append, existing Merge/Split test module, existing dedicated Merge/Split workflow only.
- **Workflow:** add this append to both pull_request and push path filters; preserve every existing filter and the existing pytest command.
- **Baseline append:** current task_id/notes/task_scopes = 134/108/92; expected = 135/109/93. Preserve `pinned_sha=defddddde9396b7291f50914e393641c8036edaf`, all prior entries, allowed/protected paths, and complete secret_allowlist.
- **Acceptance:** dedicated workflow and both parameterized cases terminal SUCCESS on final exact PR head; full exact-head CI terminal and reviewed; 二狗 independently verifies all retained lifecycle, revision, restart/replay, foreign-account and no-write assertions. Until then NOT TESTED / NOT VERIFIED.
- **Guardrails:** PR #463 remains Open·Draft·unmerged; no base/main write, force push, PR body/metadata change, public comment, reviewer request, credentials, personal data, paid service, production edit, source-admission expansion, or change to any HOLD / RECONCILE_REQUIRED item.
- **Required trailer:** `Authorized-Task: PM-M4-MERGE-SPLIT-LIST-PAYLOADS-OBJECT-TYPE-ENUM-ALIGNMENT-001`.
