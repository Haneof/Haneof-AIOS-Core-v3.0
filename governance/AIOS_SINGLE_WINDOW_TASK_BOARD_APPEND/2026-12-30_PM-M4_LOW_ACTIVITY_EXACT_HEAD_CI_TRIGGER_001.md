# PM-M4-LOW-ACTIVITY-EXACT-HEAD-CI-TRIGGER-001

- Date: 2026-12-30
- Workstream: M4 — low-activity DimensionDefinition lifecycle regression / exact-head CI dispatch
- Status: REGISTERED / focused path-filter-independent workflow wiring
- Related PR: #463
- Parent work: PM-M4-LOW-ACTIVITY-RECOVERY-LIFECYCLE-001 and PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001
- Verified trigger gap: exact PR head `c2e1b173507bc114c0b91fd736f44019d4fd6e5f` includes both the repaired low-activity test path and its existing dedicated workflow path in the PR changed-file list, yet GitHub lists 62 pull_request workflow runs and none named `p11-m4-dimension-low-activity-recovery-lifecycle`. The workflow is active; the absence of its exact-head run means that particular test is not yet proven to be dispatched.
- Runner observation: the 62 returned workflow runs are queued and their queued jobs have no runner identity or execution steps. Repository runner inventory cannot be retrieved through the currently exposed GitHub connector endpoint. Do not infer runner outage or a GitHub-wide cause from this alone.
- Required action: add a second minimal, focused workflow with no `paths` filter on `pull_request` to guarantee an independent exact-head trigger for the repaired test. It runs only `tests/integration/test_v3_dimension_low_activity_recovery_lifecycle.py`.
- Acceptance: the new workflow must appear on the exact current PR head and the focused job must reach terminal SUCCESS. Queued, skipped, cancelled, absent or in-progress is NOT VERIFIED.
- Exact scope: this append-only task registration plus new `.github/workflows/p11-m4-dimension-low-activity-recovery-exact-head.yml`. It does not modify the existing workflow or tests.
- Existing repaired test scope remains governed by `PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001`.
- Fixture policy: synthetic data only; no credentials, external services, paid services, real user data, provider/model calls or secrets.
- Guardrails: no production edits, no `governance/baseline.json`, existing baseline rows, `pinned_sha`, or `secret_allowlist` edits; no main/base writes, force push, PR metadata/body change, public comments, reviewers, merge or force update.
- Required trailer on the workflow commit: `Authorized-Task: PM-M4-LOW-ACTIVITY-EXACT-HEAD-CI-TRIGGER-001`.
