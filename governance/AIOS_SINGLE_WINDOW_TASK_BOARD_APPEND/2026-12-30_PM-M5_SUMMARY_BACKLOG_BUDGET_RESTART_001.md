# PM-M5-SUMMARY-BACKLOG-BUDGET-RESTART-001

- Date: 2026-12-30
- Workstream: M5 — bounded historical Summary backlog recovery
- Status: REGISTERED / exact budget and restart-resume regression
- Related PR: #463
- Verified coverage gap: the existing M5 downtime regression exercises a four-job annual + three-year catch-up with a budget above the workload. Current Summary integration tests use generous `max_jobs` limits; none asserts that a multi-year backlog is completed across multiple fresh scheduler processes when each run reaches its semantic job budget.
- Behavior under test: `MultiScaleSummaryScheduler.run_due(max_jobs=N)` must persist completed summaries, report truncation while eligible work remains, recompute the durable backlog after restart, skip already-current unchanged windows, and eventually complete the backlog without duplicate Summary revisions.
- Required regression: seed six synthetic annual Observation windows (2020–2025) for one owner and one dimension in temporary SQLite. At a fixed 2026-01-01 UTC cutoff, invoke YEAR scheduling with `max_jobs=2` across fresh SQLite store/index/scheduler instances. Assert run 1 commits exactly 2 and reports truncated; run 2 skips exactly 2 unchanged windows, commits 2, and reports truncated; run 3 skips exactly 4 unchanged windows, commits the final 2, and is not truncated; run 4 skips all 6 as unchanged and creates no commit.
- Required evidence assertions: each annual Summary has exact inclusive UTC year bounds, CURRENT status, the correct owner/dimension and exactly its own Observation revision; six distinct Summary objects exist, all remain revision 1; handler invocation count is exactly six across every restart; no failed jobs; no sources cross year boundaries.
- Exact scope: this registration; new `tests/integration/test_v3_summary_backlog_budget_restart.py`; new `.github/workflows/p11-m5-summary-backlog-budget-restart.yml`. No production edits unless the regression exposes a concrete defect; any such edit requires a separate narrow registration.
- Fixture policy: synthetic observations, deterministic UTC, temporary SQLite, local index rebuild only; no real user data, provider/model/network calls, credentials or paid services.
- Acceptance: dedicated workflow executes the exact test on the exact PR head and reaches terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress remains NOT VERIFIED. File presence is not execution evidence.
- Semantic exclusions: no publication lease/replay/idempotency policy, Promise lineage, EventAnchor participant semantics, or historical cognition cutoff changes.
- Guardrails: no baseline or existing baseline entries, `pinned_sha`, or `secret_allowlist` edits; no main/base write, force push, PR body/metadata changes, public comments, reviewers, merge, real credentials or secrets.
- Required trailer on implementation commit: `Authorized-Task: PM-M5-SUMMARY-BACKLOG-BUDGET-RESTART-001`.
