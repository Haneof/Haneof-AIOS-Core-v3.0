# PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-CI-WIRING-001 — ISOLATED WORKFLOW FOR THE PARTICIPANT CLOSURE REGRESSION

- **Status:** REGISTERED / DEDICATED PYTEST PATH CI WIRING.
- **Parent task:** `PM-M4-SUMMARY-EVENT-PARTICIPANT-GARBAGE-CLOSURE-001`.
- **Observed wiring:** `.github/workflows/dimension-summary.yml` explicitly lists test files and runs `tests/integration/test_v3_dimension_summary.py`; it does not collect `tests/integration/test_v3_summary_event_participant_closure.py`. Existing P11 registry/gate workflows also do not run this M4 file.
- **Required behavior:** add a separate workflow file without editing existing workflows. It must trigger on pull requests touching the new test or relevant admission, summary, Event model, garbage-review and storage source paths and execute exactly `pytest -q tests/integration/test_v3_summary_event_participant_closure.py`.
- **Environment:** Python 3.12; `pip install -e ".[dev]"`; no secrets, provider calls, network calls, paid services, or write permissions.
- **Exact scope:** this append-only registration and new workflow `.github/workflows/p11-summary-event-participant-closure.yml`.
- **Required trailer:** `Authorized-Task: PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-CI-WIRING-001` on workflow commit.
- **Acceptance:** exact-head dedicated workflow SUCCESS with test output. Queued/skipped/in-progress/no-run remains NOT VERIFIED.
- **Exclusions:** no existing workflow/test edits, no baseline/pinned_sha/secret_allowlist changes, no main writes, PR-body replacement, comments, reviewer requests, merge or force push.
