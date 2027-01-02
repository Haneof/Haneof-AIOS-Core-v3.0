# PM-M1-TURN-EXECUTION-CANONICAL-TIME-001

- Date: 2026-12-31
- Workstream: M1 — TurnExecution canonical UTC instant identity
- Status: REGISTERED / implementation authorized in the same batch; acceptance pending exact-head CI.
- Related PR: #463
- Exact-head failure evidence: head `f520dab33eb73d513123246b6ed13653efedc623`; `fused-turn-runtime` run `52967007155`, job `163993484563`; failing integration test `tests/integration/test_v3_fused_turn_runtime.py::test_synthetic_concurrent_completion_recovery_converges_on_durable_assistant_output` at line 7823. The fixture writes a direct `TurnExecutionStore.claim` using `occurred_at` ending in `Z`, then calls `FusedTurnRuntime.inspect_turn_execution` with the same datetime, whose existing `canonical_utc_iso` emits `+00:00`. The store hashes the raw string and incorrectly raises `TurnInputConflict`.
- Root cause: `src/aios_core/runtime/turn_execution.py::TurnExecutionStore._input_hash` hashes timestamp text instead of the UTC instant. The public runtime wrapper is already canonical; the low-level store boundary is not.
- Required implementation: normalize aware ISO-8601 `occurred_at` to the shared fixed-shape UTC instant in `_input_hash`. Invalid/naive timestamps remain fail-closed. Distinct instants must continue to conflict.
- Required synthetic regression: call low-level `claim` with a `Z` timestamp and `inspect` with an equivalent non-Z offset representation of the same instant; require a successful match and the expected recovery disposition. A different instant must raise `TurnInputConflict`.
- Preserve the existing fused-turn integration regression proving concurrent completion recovery converges on the single durable assistant output with no duplicate model invocation or assistant write.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append file, `src/aios_core/runtime/turn_execution.py`, `tests/runtime/test_turn_execution_recovery.py`, `.github/workflows/fused-turn-runtime.yml`.
- Workflow change: existing fused-turn workflow only; add the source/test paths to push and pull_request filters, and add `tests/runtime/test_turn_execution_recovery.py` to its pytest command. No new workflow.
- Fixture policy: synthetic local identities and temporary SQLite only; no real credentials, provider/model/network calls, paid service or user data.
- Architecture: local-device only; full same-device account isolation; no cross-account/device sharing or shared package execution.
- Acceptance: focused regression plus existing integration regression pass in the exact-head `fused-turn-runtime` job and that job reaches terminal SUCCESS. Otherwise NOT VERIFIED.
- Required trailer: `Authorized-Task: PM-M1-TURN-EXECUTION-CANONICAL-TIME-001`.
- Guardrails: PR remains Open·Draft·unmerged; no main/base write, force push, merge, PR body/metadata change, public comment, reviewer request, old baseline row changes, pinned_sha/path policy/secret_allowlist changes or source-admission expansion.
