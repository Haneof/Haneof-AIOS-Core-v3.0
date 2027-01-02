# PM-M6-INDEX-CATCHUP-ABSENT-ASSISTANT-ASSERTION-FIX-001

- Date: 2026-12-31
- Workstream: M6 — ordinary-turn index catch-up fails closed before model dispatch; prove no assistant Observation was persisted.
- Status: REGISTERED / TEST-ONLY ASSERTION FIX AUTHORIZED / NOT IMPLEMENTED / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Preparation head: `4f30cbcc113530c6a45946b443fd34f13a31166e`
- Constitutional boundary: conversation turns are committed as owner-local World Observations. If ordinary-turn search projection catch-up makes no progress while the durable World has lag, runtime must fail closed before model dispatch; no synthetic assistant response or assistant Observation may be written. This test asserts only the absence of the current turn's assistant Observation and preserves the positive assertion that the current user Observation was durably accepted.
- Exact-head failure evidence: workflow `fused-turn-runtime`, run `52980612057`, job `164038598853`, exact PR head `4f30cbcc113530c6a45946b443fd34f13a31166e`. The named test `tests/integration/test_v3_fused_turn_runtime.py::test_synthetic_index_catchup_no_progress_fails_closed_before_model_call` failed at the absence assertion (then line 7947). The log reports `aios_core.storage.sqlite_store.StoreError: object not found: obs_conv_ai_ef1d32596a94769a9f68ca8b`, raised at `src/aios_core/storage/sqlite_store.py:1367`.
- Root cause: `SQLiteWorldStore.get_payload(object_id)` returns a payload dict when found and raises `StoreError(ErrorCode.NOT_FOUND)` when absent; it does not return `None`. The current test's `assert store.get_payload(assistant_id) is None` therefore uses a non-existent Optional contract. `SQLiteWorldStore.list_payloads(object_type=ObjectType.OBSERVATION)` is the existing supported way to enumerate current Observation objects and check that the computed assistant ID is absent.
- Minimal exact diff — only the assistant-absence assertion in the named test:
  ```diff
  -    assert store.get_payload(assistant_id) is None
  +    assert assistant_id not in {
  +        payload["object_id"]
  +        for payload in store.list_payloads(object_type=ObjectType.OBSERVATION)
  +    }
  ```
  No additional assertion, import, fixture, production behavior, or workflow change is authorized.
- Preserved assertions: keep `catch_up_calls == [50_000]`, `runtime_calls == []`, `index.lag() > 0`, the prior user Observation presence assertion, and the current user Observation presence assertion unchanged. In particular, do not remove or weaken the check that the current user input is durably admitted before projection recovery fails.
- Repository callsite audit at the preparation head:
  - All 236 tracked Python files under `tests/` were scanned. The only `get_payload(assistant_id) is None` assertion is this target line. Other relevant tests already use `list_payloads(object_type=ObjectType.OBSERVATION)` or inspect assistant payloads when they are expected to exist.
  - All 189 other tracked Python files outside `tests/` and outside the four directly relevant production subtrees were scanned for `assistant_id`, `_turn_identity`, `index.catch_up()`, and the fail-closed error marker. No second matching absence assertion or alternate runtime callsite was found. Separate review/probe and maintenance catch-up calls are outside this test-only change.
  - All 34 tracked Python files under production `src/aios_core/{runtime,ingest,query,storage}/` were scanned. `ConversationIngestor._turn_identity()` generates the assistant ID. `FusedTurnRuntime._ensure_search_index_caught_up()` is the ordinary-turn pre-model fail-closed check, called by `run_turn()`; the test monkeypatches the index instance's `catch_up` method to return zero. Other `catch_up()` calls belong to unrelated post-write, maintenance, query/vector, or background paths and are not changed.
  - The inventory confirms this task is a single test assertion correction; no production callsite or workflow needs editing.
- Existing CI coverage: `.github/workflows/fused-turn-runtime.yml` already includes `tests/integration/test_v3_fused_turn_runtime.py` in pull-request and push path filters and runs that file. Reuse it unchanged; do not add or edit a workflow.
- Exact scope: this append-only registration file and `tests/integration/test_v3_fused_turn_runtime.py` only.
- Acceptance: the named test must execute on the final exact PR head and pass in the existing `fused-turn-runtime` job. Until the job reaches terminal SUCCESS for that test on the final head, status remains NOT TESTED / NOT VERIFIED. Whole-workflow or whole-PR success must not be inferred from this one test.
- Registration handling: do not update `governance/baseline.json` or `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; central registration remains `RECONCILE_REQUIRED`. Preserve all existing baseline fields and rows, including `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception.
- Device/account architecture: this test uses synthetic local SQLite data for one synthetic owner only. No cloud sharing, cross-account/device memory, experience, or calibration sharing is permitted.
- Guardrails: no production edits; no source-admission expansion; no new CI workflow; no main/base writes; no force push; no merge; no PR metadata/body changes; no public comments; no reviewer requests; no paid services; no real credentials or personal data. Keep all unresolved items fail-closed.
- Required trailer on the test commit: `Authorized-Task: PM-M6-INDEX-CATCHUP-ABSENT-ASSISTANT-ASSERTION-FIX-001`.
