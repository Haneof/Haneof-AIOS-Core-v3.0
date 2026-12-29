# PM-M6-VECTOR-LEGACY-SUBJECT-BACKFILL-CI-001 — DEDICATED TEST WORKFLOW WIRING

- **Parent task:** `PM-M6-VECTOR-LEGACY-SUBJECT-BACKFILL-001`.
- **Status:** REGISTERED / WORKFLOW WIRING.
- **Purpose:** independently execute `tests/unit/test_vector_index_legacy_subject_backfill.py` on pull requests without replacing or modifying any existing workflow.
- **Workflow:** `.github/workflows/m6-vector-legacy-subject-backfill.yml`.
- **Trigger:** pull_request and push to main, path-filtered to the M6 vector implementation, standalone regression, this registration and its workflow.
- **Job:** `legacy-subject-backfill`; Python 3.12; install `.[dev]`; run only the dedicated test file.
- **Acceptance:** exact-head workflow must complete with conclusion SUCCESS; queued/skipped/absent/in-progress is NOT VERIFIED.
- **Exclusions:** no changes to existing workflows, baselines, pinned_sha, secret_allowlist, PR text/comments/reviewers; no merge, credentials, paid dependencies or model downloads.
