# PM-M5-SUMMARY-SCHEDULER-LEASE-RETRY-CI-001

- Date: 2026-12-30
- Parent task: PM-M5-SUMMARY-SCHEDULER-LEASE-RETRY-001
- Status: REGISTERED; isolated workflow wiring
- Scope: dedicated workflow for `tests/integration/test_v3_summary_scheduler_lease_retry.py`.
- Trigger: pull_request and push path filters include the test, parent task registration, this wiring registration, and the workflow file.
- Execution: Python 3.12; install project dev dependencies; run only the new synthetic M5 scheduler regression.
- No production changes, baseline edits, `pinned_sha` or `secret_allowlist` changes, credentials, external providers, PR metadata/comments/reviewers, or merge.
- Acceptance: exact-head workflow must complete successfully; queued/running/skipped is NOT VERIFIED.
