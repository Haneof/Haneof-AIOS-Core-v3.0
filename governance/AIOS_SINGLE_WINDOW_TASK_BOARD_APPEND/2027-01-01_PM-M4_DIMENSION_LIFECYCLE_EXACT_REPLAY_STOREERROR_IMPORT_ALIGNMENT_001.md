# PM-M4-DIMENSION-LIFECYCLE-EXACT-REPLAY-STOREERROR-IMPORT-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M4 — Dimension lifecycle exact replay after later advancement
- Status: REGISTERED / TEST-ONLY IMPORT ALIGNMENT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head failure evidence: workflow `p11-m4-dimension-lifecycle-exact-replay-after-advancement`, run `53106827792`, job `164451768902`, failed in `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py:120` with `ImportError: cannot import name 'StoreError' from 'aios_core.contracts.errors'`. The targeted test did not execute beyond the invalid import.
- Root cause: `ErrorCode` is exported by `aios_core.contracts.enums`; `StoreError` is defined by `aios_core.storage.sqlite_store`. The test imported both from the wrong module.
- Exact change: only at the existing function-local import on line 120 of `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py`, replace the one import with these two imports, preserving the four-space indentation:
  ```python
      from aios_core.contracts.enums import ErrorCode
      from aios_core.storage.sqlite_store import StoreError
  ```
- Preserved assertions and behavior: do not change the try/except structure, `ErrorCode.IDEMPOTENCY_CONFLICT`, the exception type, World revision assertions, object counts, DimensionDefinition revision/lifecycle assertions, or any other test line.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append file, and `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py` only.
- Successor limitation: this is a narrow successor authorization for the single import-line replacement described above. It does not authorize edits to predecessor append files or predecessor test scopes, backfill or alter prior registrations, add missing trailers to prior commits, or retroactively accept/ratify any earlier work.
- Workflow reuse: existing `.github/workflows/p11-m4-dimension-lifecycle-exact-replay-after-advancement.yml` already triggers on the target test path and runs that exact pytest file. Do not modify or add a workflow.
- Baseline append: expected counts task_id 101→102, notes 75→76, task_scopes 59→60. Append exactly one new task ID, one note, and one four-path task scope; preserve all existing entries and the exact values of `pinned_sha`, `allowed_paths`, `protected_paths`, and the single `secret_allowlist` entry.
- Acceptance: the named target test and its dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head. Until then NOT TESTED / NOT VERIFIED; queued, skipped, cancelled, absent or in-progress is not PASS.
- Architecture and guardrails: test-only import correction; no production code, Source Admission, account/device isolation, or workflow changes; synthetic local SQLite only; no cloud sharing, real credentials, personal data, paid services, main/base writes, merge, force push, public comments or reviewer requests.
- Required trailer: `Authorized-Task: PM-M4-DIMENSION-LIFECYCLE-EXACT-REPLAY-STOREERROR-IMPORT-ALIGNMENT-001`.
