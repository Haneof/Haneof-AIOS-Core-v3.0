# PM-M5-SUMMARY-SCHEDULER-LEASE-RETRY-001

- Date: 2026-12-30
- Workstream: M5 — dimension Summary publication and scheduler recovery
- Status: REGISTERED; synthetic test-only scope
- Related PR: #463
- Parent governance: `PM-M5-SUMMARY-PUBLICATION-LEASE-RECONCILIATION-001` already registered the service-level lease invariants and three direct negative regressions.
- Gap observed: the existing tests prove stale lease rejection at `DimensionSummaryService.commit()` (guard reconciliation, a write after source validation, and guard failure). They do not prove the scheduler's cross-tick recovery contract after a one-time publication-lease race: the failed tick must publish no Summary/Dependency, and the next tick must re-prepare a fresh World snapshot and publish successfully rather than reusing the prior stale prepared input.
- Authorized change: add one independent synthetic integration test module and a dedicated workflow. Inject exactly one unrelated owner-local World write during the first Summary commit's source-snapshot guard, after the service captured its publication expected World revision. The first scheduler tick must report one failed job and publish no Summary/Dependency. The next scheduler tick, after the one-time guard mutation is exhausted, must invoke the handler with the fresh source World revision, publish one CURRENT Summary with exact selected source refs, and leave the unrelated owner-local fact intact.
- Test isolation: restrict scheduler work to one explicit synthetic dimension and DAY scale; the guard mutation uses a different synthetic dimension so it cannot introduce another candidate summary window. No provider/model call.
- Out of scope: production Summary/scheduler changes, changes to publication lease semantics, summary source selection policy, baseline/pinned_sha/secret_allowlist changes, real user data, credentials, external/paid services, PR metadata/comments/reviewers, and merge.
- Validation: the new workflow runs only the independent synthetic test under Python 3.12. Queued/running is NOT VERIFIED; completed success plus independent review is required before closing.
- If this regression exposes a defect, stop before changing production implementation and register a separate production-fix task first.
