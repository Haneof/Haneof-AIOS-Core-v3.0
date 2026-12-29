# PM-M6-TURN-COMPLETION-RECOVERY-NO-RETRY-MUTATION-001 — ASSERT NO RETRY AUTHORIZATION MUTATION DURING DURABLE COMPLETION RECOVERY

- **Status:** REGISTERED / M6 CHAT-TIME RUNTIME LIFECYCLE / SYNTHETIC ASSERTION COMPLETION.
- **Parent registered capability:** `PM-RUNTIME-TURN-COMPLETION-RECONCILIATION-RACE-001` in `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`.
- **Observed test gap:** `test_synthetic_concurrent_completion_recovery_converges_on_durable_assistant_output` already runs two concurrent `recover_turn_completion` calls and checks convergence on one durable assistant ref. It does not assert the task's explicit no-retry-mutation condition using the inspection receipt's durable `retry_authorized` and `retry_count` fields.
- **Required behavior:** a durable assistant output is sufficient to reconcile an interrupted execution to completed; this recovery path must not authorize a model retry, consume a retry authorization, increment retry_count, or create model attempts.
- **Required regression assertions:** before durable assistant output, after assistant output but before recovery, and after both concurrent recovery callers converge: `retry_authorized is False`, `retry_count == 0`, and `model_attempts == []`. Both returned inspections and the final inspection must retain the same assistant ref and completed state. Keep the exact-one-assistant-output and zero-model-call assertions.
- **Fixture policy:** existing deterministic synthetic turn only; no provider/network calls, credentials, real user data or paid services.
- **Exact scope:** this append-only registration record and `tests/integration/test_v3_fused_turn_runtime.py` only. No production or workflow changes. Existing P11 workflow runs the test file.
- **Required trailer:** `Authorized-Task: PM-M6-TURN-COMPLETION-RECOVERY-NO-RETRY-MUTATION-001` on the test commit.
- **Explicit exclusions:** no `turn_runtime.py`, `turn_execution.py`, `all_dimensions.py`, baseline, `pinned_sha` or `secret_allowlist` edits; no main/base writes, PR metadata, comments, reviewers, merge or force push.
- **Acceptance:** enhanced test executes and exact-head fused-turn/P11 workflow reports SUCCESS. Committed assertions without an executed test remain NOT VERIFIED.
