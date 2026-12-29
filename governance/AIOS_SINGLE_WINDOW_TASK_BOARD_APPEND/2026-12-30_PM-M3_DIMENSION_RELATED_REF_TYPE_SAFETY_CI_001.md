# PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-CI-001

- Date: 2026-12-30
- Parent task: PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-001
- Status: REGISTERED; workflow-only wiring
- Scope: add an isolated GitHub Actions workflow for `tests/integration/test_v3_dimension_related_ref_type_safety.py`.
- Trigger: pull_request and push path filters for the test, its parent task registration, this wiring registration, and the workflow file.
- Execution: Python 3.12, install project dev dependencies, run only the standalone regression test.
- No production source changes, baseline edits, secrets, PR body edits, comments, reviewers, or merge.
- Acceptance: workflow must appear on the new exact PR head; queued/in-progress is NOT VERIFIED, and only completed success counts as test pass.
