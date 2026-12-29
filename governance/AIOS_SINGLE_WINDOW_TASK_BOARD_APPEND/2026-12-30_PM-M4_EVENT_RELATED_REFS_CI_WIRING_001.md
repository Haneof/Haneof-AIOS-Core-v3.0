# PM-M4-EVENT-RELATED-REFS-CI-WIRING-001 — INDEPENDENT REGRESSION WORKFLOW

- **Status:** REGISTERED / CI COLLECTION GAP / ADDITIVE WORKFLOW ONLY.
- **Parent capability:** `PM-M4-EVENT-RELATED-REFS-MUST-BE-EVENT-ANCHORS-001`.
- **Existing evidence:** task registration `e028fa18e0145a7de00270b4255e5aeb194cf181`, test `0c47b76ee96172cc3c5995e5990629652f4ba34d`, production validation `1b5758acfcc67e1fa8acc1565a292c612e5d419d`.
- **Observed CI gap:** existing `p11-dimension-gate.yml` and `p11-dimension-registry.yml` use explicit pytest file lists that omit `tests/integration/test_v3_event_related_refs.py`; no dedicated event-related-reference workflow exists on the current PR branch.
- **Required action:** add a new independent workflow that runs only `pytest -q tests/integration/test_v3_event_related_refs.py` when the production source, standalone test, this registration, or the workflow itself changes in a pull request targeting main.
- **Acceptance:** exact-head Actions run for the new workflow reaches `completed/success`; queued, skipped, absent, cancelled, or in-progress is NOT VERIFIED.
- **Scope:** this append-only registration and new `.github/workflows/p11-event-related-refs-type-safety.yml` only.
- **Explicit exclusions:** do not update or replace existing workflow/test files; no baseline, pinned_sha, or secret_allowlist changes; no credentials, network/provider calls, paid services, public comments, reviewers, PR-body edits, main writes, merge, or force push.
- **Test execution:** registration does not claim the test has executed or passed.
- **Authorized-Task:** `PM-M4-EVENT-RELATED-REFS-CI-WIRING-001`.
