# PM-M7-PROMISE-SELF-LINEAGE-CI-WIRING-001

- **Status:** REGISTERED / ADDITIVE WORKFLOW.
- **Parent test task:** `PM-M7-PROMISE-SELF-LINEAGE-DOES-NOT-MASK-GARBAGE-001`.
- **Registration commit:** `2b7bd1cc25cc66ab83f5514ec6b456d5d9d01c12`.
- **Standalone regression commit:** `5bff99d87987d83d24b2c6ef1ceeb9414a159e6f`.
- **Test path:** `tests/integration/test_v3_ai_self_promise_garbage_lineage.py`.
- **Gap:** the current P11 dimension registry/gate workflows use explicit test paths and do not guarantee collection of this new M7 integration regression.
- **Action:** add a separate workflow at `.github/workflows/p11-m7-promise-garbage-lineage.yml` running only `pytest -q tests/integration/test_v3_ai_self_promise_garbage_lineage.py`.
- **Acceptance:** the dedicated exact-head run must complete successfully with both parameter cases. Queued/skipped/absent/in-progress is NOT VERIFIED.
- **Scope:** this append-only registration and one new workflow only; no existing test/workflow/production files may be edited.
- **Safety:** synthetic local SQLite only; no credentials/provider/network/paid service. No baseline, pinned_sha, or secret_allowlist changes. No PR body/comment/reviewer, main write, merge, or force push.
- **Test execution:** not yet executed by this registration.
