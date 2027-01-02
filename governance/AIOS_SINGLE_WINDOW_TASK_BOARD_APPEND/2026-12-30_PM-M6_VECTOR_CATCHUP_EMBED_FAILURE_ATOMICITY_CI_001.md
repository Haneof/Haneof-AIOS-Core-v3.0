# PM-M6-VECTOR-CATCHUP-EMBED-FAILURE-ATOMICITY-CI-001

- Date: 2026-12-30
- Parent task: PM-M6-VECTOR-CATCHUP-EMBED-FAILURE-ATOMICITY-001
- Status: REGISTERED; workflow-only wiring
- Scope: isolated workflow for `tests/unit/test_vector_index_embedding_failure_atomicity.py`.
- Trigger: pull_request and push path filters include the new test, parent task registration, this wiring registration, and the workflow file.
- Execution: Python 3.12, install project dev dependencies, execute only the new synthetic regression.
- No production source changes, existing baseline edits, secret changes, external services, PR metadata edits, comments, reviewers, or merge.
- Acceptance: workflow must be present on the exact new PR head. Queued/running is NOT VERIFIED; only completed success establishes this test's CI pass.
