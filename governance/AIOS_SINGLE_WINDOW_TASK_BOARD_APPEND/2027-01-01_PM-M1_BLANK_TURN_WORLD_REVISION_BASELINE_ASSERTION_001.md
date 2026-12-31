# PM-M1-BLANK-TURN-WORLD-REVISION-BASELINE-ASSERTION-001

- Date: 2027-01-01
- Workstream: M1 — fused-turn input validation / blank-turn side-effect boundary
- Status: REGISTERED / TEST-ONLY FIXTURE BASELINE CORRECTION / NOT IMPLEMENTED / NOT TESTED / NOT VERIFIED
- Related PR: #463; branch remains Open·Draft and unmerged.
- Registration base head: `c65288786793522f1d10b56b085c623f0ece2b55`.
- Exact target: `tests/integration/test_v3_fused_turn_runtime.py::test_run_turn_rejects_blank_user_input_before_persisting_or_calling_model`.
- Pre-change target blob: `7e04d3e157ed833e560376f0cf2e223a669038db`; function lines 3344–3370.
- Exact-head failure evidence: `fused-turn-runtime` run `52999186806`, job `164100802470`; assertion at `tests/integration/test_v3_fused_turn_runtime.py:3369` expected World revision 0 but observed revision 1. The preceding `model_calls == []` assertion passed.
- Root cause: `FusedTurnRuntime.__init__` constructs the AI-Self tracker; its `_ensure_ai_dimensions()` bootstraps the two missing AI-Self dimension definitions through a WorldStore commit. On a new World this legitimately advances the revision before `run_turn()` begins. The blank-input guard in `FusedTurnRuntime.run_turn()` already rejects non-blank-invalid input before turn admission, model invocation, and transcript persistence. The test's absolute-zero baseline is therefore invalid; no production correction is warranted by this failure.
- Authorized correction: in the named test only, capture `world_revision_before_turn = store.current_world_revision()` immediately after constructing `FusedTurnRuntime`; after the expected `ValueError`, assert the current revision equals that captured value. Preserve the specified error message, `model_calls == []`, and no Observation payload assertions unchanged.
- Required diff shape:
  ```diff
  @@
       runtime = FusedTurnRuntime(
           store=store,
           index=index,
           model_handler=model,
       )
  +    world_revision_before_turn = store.current_world_revision()
       with pytest.raises(ValueError, match="user_input must be non-blank text"):
  @@
       assert model_calls == []
  -    assert store.current_world_revision() == 0
  +    assert store.current_world_revision() == world_revision_before_turn
       assert store.list_payloads(object_type=ObjectType.OBSERVATION) == []
  ```
- Exact change scope for the implementation commit: `tests/integration/test_v3_fused_turn_runtime.py` only. No production files, other tests, workflow files, baseline rows, Task Board body, PR body, or unrelated append records.
- CI path: existing `.github/workflows/fused-turn-runtime.yml` and `.github/workflows/p10-ai-world-gate.yml` already include this integration test file in their pull-request path filters and pytest commands. No new workflow is authorized or needed.
- Acceptance: targeted test and relevant exact-head CI must execute on the resulting head and reach terminal SUCCESS. Queued, in-progress, skipped, cancelled, failure, or evidence from a prior head remains NOT VERIFIED. Independent user verification remains required.
- Guardrails: synthetic temporary SQLite only; no real user data, credentials, network provider, or paid service. Do not alter `pinned_sha`, existing baseline rows, `allowed_paths`, `protected_paths`, or `secret_allowlist`. Do not merge, force-push, write main, change PR metadata/body, post public comments, or request unfamiliar reviewers. Keep #463 Open·Draft·unmerged.
- Governance note: this append is the standalone registration record for this bounded task. Central baseline and Task Board full-file updates are intentionally excluded from this batch; no existing governance entries are rewritten.
- Required implementation trailer: `Authorized-Task: PM-M1-BLANK-TURN-WORLD-REVISION-BASELINE-ASSERTION-001`.

Authorized-Task: PM-M1-BLANK-TURN-WORLD-REVISION-BASELINE-ASSERTION-001
