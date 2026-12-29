# PM-M1-REALITY-RECORD-RESTART-EXACT-REPLAY-CI-001

- Date: 2026-12-30
- Parent task: PM-M1-REALITY-RECORD-RESTART-EXACT-REPLAY-001
- Status: REGISTERED; isolated workflow wiring
- Scope: add a dedicated workflow for `tests/integration/test_v3_reality_record_restart_exact_replay.py`.
- Trigger: pull_request and push path filters include the test, parent registration, this wiring registration, and the workflow file.
- Execution: Python 3.12, install project dev dependencies, run only the new synthetic integration test.
- No production source changes, baseline edits, `pinned_sha` changes, `secret_allowlist` changes, real credentials/data, external providers, PR metadata edits, comments, reviewers, or merge.
- Acceptance: workflow must be present on the exact PR head. Queued/running is NOT VERIFIED; only completed success establishes this regression's CI pass.
