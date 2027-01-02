# PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-REBUILD-001

- Date: 2026-12-30
- Workstream: M5 — multi-scale Summary scheduling, long-horizon downtime recovery
- Status: REGISTERED / synthetic restart and catch-up regression
- Related PR: #463
- Verified coverage gap: existing long-horizon coverage in `tests/integration/test_v3_summary_scale_window_boundaries.py` validates period arithmetic and one-microsecond adjacency, but does not drive `MultiScaleSummaryScheduler.run_due()` over a multi-year outage. Existing `test_v3_dimension_summary.py` recovery tests exercise DAY/WEEK windows, not YEAR → MULTI_YEAR_3Y catch-up from a fresh process.
- Required regression: persist synthetic observations in three successive historical calendar years (2022, 2023, 2024); reopen SQLite and rebuild the search projection to simulate a fresh process after downtime; at 2025-01-01 UTC run YEAR then MULTI_YEAR_3Y scheduling and assert all three historical YEAR summaries plus the closed 2022–2024 three-year Summary are generated in the same catch-up run.
- Required evidence assertions: each annual Summary is CURRENT, owner-scoped, has its exact annual window and only its matching Observation revision; the 3Y Summary has exact 2022-01-01 through 2024-12-31 23:59:59.999999 UTC bounds and includes all three current annual Summary revisions as sources; the referenced annual summaries remain CURRENT and preserve their exact source leaves. A subsequent fresh-process retry with no new sources must create no new Summary revisions and must classify the four due jobs as unchanged.
- Exact scope: this append-only task registration, new `tests/integration/test_v3_long_horizon_summary_downtime_rebuild.py`, and new `.github/workflows/p11-m5-long-horizon-summary-downtime-rebuild.yml`. No production source edit unless the test exposes a concrete defect; any such edit requires a separate narrow registration before implementation.
- Fixture policy: synthetic Observation records, deterministic UTC, temporary SQLite; no real user data, provider/model/network calls, credentials or paid services.
- Acceptance: the new named test must execute in the independent workflow on the exact PR head and report terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress is NOT VERIFIED. Code presence is not test execution evidence.
- Semantic exclusions: no Promise lineage, EventAnchor participant semantics, historical cognition cutoff, publication lease/replay/idempotency policy changes.
- **Guardrails:** `governance/baseline.json` may receive only this task's append-only `task_id`, `notes`, and `task_scopes` entries; preserve every existing baseline entry, `pinned_sha`, and `secret_allowlist` exactly. No main/base writes, force push, PR body/metadata changes, public comments, reviewer requests, merge, real credentials or secrets.
- Required trailer on test/workflow commit: `Authorized-Task: PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-REBUILD-001`.
