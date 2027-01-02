# PM-M5-SOURCE-CAP-INCOMPLETE-SUMMARY-RESTART-RECOVERY-001

- Date: 2026-12-30
- Workstream: M5 — bounded Summary source completeness and restart recovery
- Status: REGISTERED / synthetic source-cap stale-and-rebuild regression
- Related PR: #463
- Constitutional basis: the Dimension Summary constitution requires persisted CURRENT summaries to represent a complete, admitted source set, preserve revision-pinned provenance, and be rebuilt when the source set changes. A capped/truncated source selection is incomplete and must not be published as CURRENT.
- Verified implementation contract: `DimensionSummaryService.prepare()` sets `truncated` when admitted source count exceeds the effective `max_source_objects` cap; `MultiScaleSummaryScheduler.run_due()` must not invoke the model handler for truncated inputs and must mark an existing Summary stale. A later scheduler instance with a sufficient cap must rebuild the same owner/dimension/window from the complete source set.
- Verified coverage gap: existing M5 tests cover semantic job-budget backlog across restarts, late-arrival hierarchical invalidation, and scheduler lease retry. They do not exercise the distinct source-object completeness cap changing between fresh scheduler instances, including stale marking of an already-current Summary and recovery without dropping any source revisions.
- Required regression: seed two synthetic Observations for one owner/dimension and one closed YEAR window; with a sufficient cap, publish the first CURRENT Summary. Add a third synthetic late-learned Observation whose occurred time belongs to that same closed year. Reconstruct the SQLite store/index/scheduler with a cap of two, then run that YEAR window. The selected source count exceeds the cap: the scheduler must not call the model handler or publish a partial CURRENT Summary, must report truncation, and must mark the existing Summary STALE. Reconstruct again with a sufficient cap, run the same window, and require the same Summary object to rebuild as CURRENT with all three exact pinned Observation revisions. A final fresh-process retry must skip unchanged and create no further Summary revision.
- Required assertions:
  - Initial Summary is CURRENT, revision 1, with exactly the first two synthetic Observation refs.
  - The capped run has no failed jobs, no handler call, no Summary publication, `truncated is True`, and the same Summary becomes STALE at revision 2 with the incomplete-source coverage marker.
  - The recovery run has no failed jobs, `truncated is False`, calls the handler exactly once more, and commits the same Summary object at revision 3.
  - Recovered Summary is CURRENT, has `coverage.truncated == False`, has source count 3, and cites exactly the three synthetic Observation revision-1 refs (including the late-learned source); no duplicate or missing refs.
  - A fresh-process retry skips that unchanged Summary, makes no handler call, and leaves its revision at 3.
- Exact scope: this append-only registration; new `tests/integration/test_v3_summary_source_cap_restart_recovery.py`; new `.github/workflows/p11-m5-summary-source-cap-restart-recovery.yml`. No production edits, no edits to existing tests, workflows, baseline, or task-board aggregate.
- Fixture policy: synthetic owner/dimension/Observation IDs only; fixed UTC dates; temporary SQLite and local index rebuild; no real user data, provider/model/network calls, credentials, secrets, or paid services.
- CI contract: the dedicated workflow triggers for pull_request and push changes to this registration, standalone test, or workflow; uses Python 3.12; runs only the new pytest file. Acceptance requires the workflow to execute on the exact PR head and reach terminal SUCCESS. Queued, skipped, cancelled, absent, or in-progress remains NOT VERIFIED.
- Semantic exclusions: no Summary publication lease/replay/idempotency policy, Promise lineage, EventAnchor participant semantics, Merge/Split Dependency graph semantics, historical cognition cutoff, or ALL_DIMENSIONS policy changes.
- Guardrails: do not edit `governance/baseline.json`, existing baseline rows, `pinned_sha`, or `secret_allowlist`; no main/base write, force push, PR metadata/body changes, public comments, reviewer requests, merge, real credentials, or paid services.
- Required trailer on every implementation commit: `Authorized-Task: PM-M5-SOURCE-CAP-INCOMPLETE-SUMMARY-RESTART-RECOVERY-001`.


## 2027-01-01 — Owner-directed central-registration reconciliation and test-only alignment

- **Authority:** the later explicit owner instruction for PR #463 authorizes reconciling this already-existing append-only task into `governance/baseline.json` and `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`. This narrow governance reconciliation supersedes the earlier append's exclusion of baseline/Task Board edits solely for recording this task centrally; all semantic exclusions and other guardrails remain unchanged.
- **Identity:** retain the existing ID `PM-M5-SOURCE-CAP-INCOMPLETE-SUMMARY-RESTART-RECOVERY-001`; do not create or substitute another ID. The pre-existing append record remains intact above.
- **Exact-head failure:** `tests/integration/test_v3_summary_source_cap_restart_recovery.py` at head `5499e2286039e948d5f1e107221ba8fed7adbf0a`; dedicated workflow run `53142757395`, job `164564020247`. The only target assertion difference is that each actual Observation SourceRef has `source_locator: None`.
- **Authorized test-only correction:** add `"source_locator": None` to the one expected dictionary template, yielding the three expected entries. No other assertion or behavior is changed.
- **Central baseline append:** append one task ID, one note, and one scope entry; counts 109/83/67→110/84/68. The scope is exactly the baseline, Task Board, this append record, and `tests/integration/test_v3_summary_source_cap_restart_recovery.py`.
- **Workflow:** reuse the existing `p11-m5-summary-source-cap-restart-recovery`; no workflow modification.
- **Acceptance:** test and dedicated workflow terminal SUCCESS on the final exact head plus independent verification remain required. This implementation is NOT TESTED / NOT VERIFIED until then.
