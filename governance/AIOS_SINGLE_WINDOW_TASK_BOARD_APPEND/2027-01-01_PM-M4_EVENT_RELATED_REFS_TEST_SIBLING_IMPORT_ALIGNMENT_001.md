# PM-M4-EVENT-RELATED-REFS-TEST-SIBLING-IMPORT-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M4 — EventAnchor MERGED/SPLIT related-reference type safety
- Status: REGISTERED / TEST-ONLY SIBLING IMPORT ALIGNMENT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head failure evidence: workflow `p11-event-related-refs-type-safety`, run `53111944319`, job `164467630132`, failed during pytest collection at `tests/integration/test_v3_event_related_refs.py:16` with `ModuleNotFoundError: No module named 'tests'`. The test function did not execute, so its MERGED/SPLIT related-reference assertions were not reached.
- Root cause: the standalone target test imports the same-directory helper through `tests.integration.test_v3_event_dimension`, but this repository does not expose `tests` as an importable package for the dedicated pytest invocation. The sibling helper is available as the top-level module `test_v3_event_dimension`.
- Exact change: replace only line 16 in `tests/integration/test_v3_event_related_refs.py`:
  ```python
  from tests.integration.test_v3_event_dimension import NOW, _observation
  ```
  with:
  ```python
  from test_v3_event_dimension import NOW, _observation
  ```
  Preserve all other imports, fixtures, setup, assertions, MERGED/SPLIT behavior, subject scope, and source/type validation.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append file, and `tests/integration/test_v3_event_related_refs.py` only.
- Successor limitation: this authorization is restricted to the single import line above. Do not edit or backfill predecessor append files or tests, add trailers to external/predecessor commits, or retroactively accept earlier work.
- Workflow reuse: existing `.github/workflows/p11-event-related-refs-type-safety.yml` already selects the target test and runs `pytest -q tests/integration/test_v3_event_related_refs.py`. Do not change or add a workflow.
- Baseline append: task_id 102→103, notes 76→77, task_scopes 60→61. Append exactly one new ID, note, and four-path task scope. Preserve every previous entry, `pinned_sha`, `allowed_paths`, `protected_paths`, and the single `secret_allowlist` exception.
- Acceptance: the target test must pass collection and execute all MERGED/SPLIT assertions successfully, and the dedicated workflow must reach terminal SUCCESS on the final exact PR head. Queued, skipped, cancelled, absent, in-progress, or failure remains NOT VERIFIED.
- Architecture / guardrails: synthetic local fixtures only; device and account isolation unchanged; no cloud sharing, source-admission expansion, production or workflow changes, credentials, real personal data, paid services, main/base write, merge, force push, PR body changes, public comments, or reviewer requests.
- Required trailer: `Authorized-Task: PM-M4-EVENT-RELATED-REFS-TEST-SIBLING-IMPORT-ALIGNMENT-001`.
