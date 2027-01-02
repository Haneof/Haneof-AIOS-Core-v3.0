# PM-M5-MULTI-OWNER-BUDGET-TEST-ASSERTION-FIX-001

- Date: 2026-12-30
- Workstream: M5 — multi-owner Summary scheduler budget fairness test quality
- Status: REGISTERED / correct invalid SummaryCommit owner assertion
- Related PR: #463
- Verified test defect: `tests/integration/test_v3_summary_multi_owner_budget_fairness.py` asserts `commit.subject_id`, but the actual `SummaryCommit` dataclass in `src/aios_core/summaries/dimension_summary.py` exposes only `object_id`, `revision`, `world_revision`, and `reused_existing`. The dedicated workflow runs the affected test file directly, so the original assertion will raise `AttributeError` when executed.
- Required correction: record each scheduler run's emitted Summary owners by loading the just-committed payload from `SQLiteWorldStore.get_payload(commit.object_id, revision=commit.revision)` and reading the durable payload's `subject_id`; assert that the first three runs publish one Summary for each owner and the terminal no-op run publishes none.
- Preserve all existing round-robin, restart, window, owner-isolation, source-reference, CURRENT, no-failure, and six-handler-call assertions. Do not add a subject_id attribute to SummaryCommit or change production API.
- Exact scope: this append-only registration and targeted correction of the existing test file only; existing workflow remains unchanged.
- Fixture policy: synthetic owner/source data and temporary SQLite only.
- Acceptance: the existing dedicated workflow `p11-m5-summary-multi-owner-budget-fairness` must execute on the exact PR head and finish terminal SUCCESS. Queued, absent, skipped, cancelled or in-progress remains NOT VERIFIED.
- Guardrails: no production edits, no baseline/pinned_sha/secret_allowlist edits, no main/base writes, force push, PR metadata/body changes, public comments, reviewers, merge, credentials or paid services.
- Required trailer on correction commit: `Authorized-Task: PM-M5-MULTI-OWNER-BUDGET-TEST-ASSERTION-FIX-001`.
