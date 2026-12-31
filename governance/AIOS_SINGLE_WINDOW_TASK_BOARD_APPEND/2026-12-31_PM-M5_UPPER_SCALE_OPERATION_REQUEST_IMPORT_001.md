# PM-M5-UPPER-SCALE-OPERATION-REQUEST-IMPORT-001

- Date: 2026-12-31
- Workstream: M5 — upper-scale Summary ladder acceptance fixtures
- Status: REGISTERED / TEST FIX NOT VERIFIED
- Related PR: #463; registration parent: `afbf6060f93cccf267acaa4208867b43997c9a17`
- Root cause verified in exact-head CI logs: both upper-scale Summary tests import `OperationRequest` from `aios_core.contracts.models`, where it is not defined. The canonical contract is `aios_core.contracts.operations.OperationRequest`.
- Required correction: change only the imports in the two listed tests to import `Observation` from `aios_core.contracts.models` and `OperationRequest` from `aios_core.contracts.operations`. Preserve all synthetic seed data, exact anchors, Summary ladder expectations, restart behavior and assertions.
- Pre-change blob SHAs:
  - `tests/integration/test_v3_summary_upper_scale_ladder_anchor_restart.py`: `11ee411d09409cd53db82658ab671acb9c9c9589`
  - `tests/integration/test_v3_summary_upper_scale_dependency_window_closure.py`: `bd17fa8f72593c81564c4df6afd7c3c53036db0b`
- Canonical import confirmation: `src/aios_core/contracts/operations.py` = `769c82738f75c529e9ff9f19c6865daefbac521d`.
- Exact protected scope: this append record, Task Board / baseline registration delta and the two listed integration test files only.
- Acceptance: both focused upper-scale Summary tests collect and pass; both exact-head M5 workflow jobs terminal SUCCESS. Until then NOT VERIFIED.
- Guardrails: test-only; no Summary production semantics, source refs convention, scheduler or baseline rows changed; no existing row / `pinned_sha` / `secret_allowlist` edits, main writes, force push, PR metadata/body update, public comment, reviewer request, credentials, paid service or merge.
- Required trailer: `Authorized-Task: PM-M5-UPPER-SCALE-OPERATION-REQUEST-IMPORT-001`.
