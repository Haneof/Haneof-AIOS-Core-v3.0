# PM-M3-DIMENSION-RELATED-REF-TYPE-SAFETY-001

- Date: 2026-12-30
- Workstream: M3 — dimension registration and lifecycle writes
- Status: REGISTERED; test-only scope
- Owner: AIOS implementation
- Related PR: #463
- Capability boundary: `DimensionRegistryService.transition()` must accept only exact `DimensionDefinition` objects in `related_dimension_refs`. A non-dimension object reference must be rejected before any EvidenceSet, DimensionDefinition revision, Dependency, or World revision is committed.
- Gap observed: existing registry coverage exercises a valid related-dimension reference in a `REVISED` transition but has no dedicated negative regression proving that `MERGED` and `SPLIT` transitions reject a pinned non-DimensionDefinition reference without writes.
- Authorized change: add one independent synthetic integration test, parameterized over `MERGED` and `SPLIT`, using a real synthetic active target DimensionDefinition and an Observation reference in the related-reference slot. Assert the type-specific rejection, unchanged World revision, unchanged target revision/lifecycle, and no additional write artifacts.
- Explicitly out of scope: all production source changes, dimension lifecycle semantics, admission-policy changes, task-board edits outside this new append-only registration, baseline/pinned_sha changes, real user data, credentials, PR metadata, comments, reviewers, and merging.
- Validation: a dedicated workflow shall run only the new test. A queued or in-progress run is NOT VERIFIED; only a completed successful run plus independent review can close this task.
- Acceptance: test is committed after this registration; workflow wiring receives its own append-only registration before the workflow file is created. No PASS claim before exact-head CI completes successfully.
- If the test exposes a production defect, stop before source edits and register a separate production-fix task first.
