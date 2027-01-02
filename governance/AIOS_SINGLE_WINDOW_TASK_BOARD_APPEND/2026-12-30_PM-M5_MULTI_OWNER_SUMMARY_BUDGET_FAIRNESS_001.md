# PM-M5-MULTI-OWNER-SUMMARY-BUDGET-FAIRNESS-001

- Date: 2026-12-30
- Workstream: M5 — multi-owner Summary scheduler budget fairness and isolation
- Status: REGISTERED / bounded round-robin owner fairness regression
- Related PR: #463
- Verified implementation contract: `MultiScaleSummaryScheduler.run_due()` prepares work by owner, stores owner queues in `pending_by_owner`, sorts `owner_order`, and advances one candidate per owner per round before checking the shared `max_jobs` budget. Its code comment claims this prevents a lexically earlier owner's backlog from monopolizing each scheduler tick.
- Verified coverage gap: existing `test_scheduler_keeps_same_dimension_summaries_scoped_to_each_world_owner` proves owner-scoped output when the budget is large enough for all jobs. Existing multi-owner runtime tests likewise do not pin the round-robin behavior under a constrained shared semantic-job budget across fresh scheduler processes.
- Required regression: seed two synthetic owners (`user_1`, `user_2`) with the same dimension key and three distinct closed YEAR windows each (2020, 2021, 2022). Create a scheduler with `subject_id=user_1`, `source_subject_ids=(user_2,)`, and run YEAR scheduling at 2026-01-01 UTC with `max_jobs=2`.
- Required fairness assertions: first run publishes exactly one YEAR Summary per owner (not two for the lexically earlier owner); after a fresh store/index/scheduler restart, the next run skips the already-current first window for each owner and publishes the second year for both; the third run skips both first and second windows for each owner and publishes the final year for both. A fourth fresh-process retry skips all six windows with zero commits. The budget must never starve either owner.
- Required isolation assertions: every Summary `subject_id` matches its owner; every annual Summary cites exactly that owner's year-specific Observation revision; object IDs/revisions are distinct; no source reference points across owners; exactly six handler invocations across all restarts; no failed jobs; truncation is true only while at least one due window remains unpublished.
- Exact scope: this append-only registration, new `tests/integration/test_v3_summary_multi_owner_budget_fairness.py`, and new `.github/workflows/p11-m5-summary-multi-owner-budget-fairness.yml`. No production edit unless the regression exposes a concrete defect; any such edit requires a separate narrow registration first.
- Fixture policy: synthetic observations and owner IDs only; deterministic UTC, temporary SQLite, local index rebuild; no real user data, network/provider/model calls, credentials, secrets or paid services.
- Acceptance: the dedicated workflow must execute this test on the exact PR head and reach terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress remains NOT VERIFIED. Presence of a test file is not execution evidence.
- Semantic exclusions: no Promise lineage, EventAnchor participant semantics, historical cognition cutoff, or publication lease/replay semantics.
- Guardrails: no baseline or existing baseline rows, `pinned_sha`, or `secret_allowlist` edits; no main/base write, force push, PR body/metadata changes, public comments, reviewers, merge, real credentials or secrets.
- Required trailer on implementation commit: `Authorized-Task: PM-M5-MULTI-OWNER-SUMMARY-BUDGET-FAIRNESS-001`.
