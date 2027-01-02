# PM-M3-DIMENSION-PROPOSAL-RESTART-REPLAY-CI-WIRING-001 — ISOLATED WORKFLOW FOR THE STANDALONE REGRESSION

- **Status:** REGISTERED / P11 TEST DISCOVERY AND EXACT PATH CI WIRING.
- **Parent task:** `PM-M3-DIMENSION-PROPOSAL-EXACT-REPLAY-AFTER-RESTART-001`.
- **Observed wiring gap:** `.github/workflows/p11-dimension-registry.yml` runs only `pytest tests/integration/test_v3_dimension_registry.py`; `.github/workflows/p11-dimension-gate.yml` passes an explicit pytest file list that also omits `tests/integration/test_v3_dimension_proposal_restart_replay.py`. Therefore the independent regression file is not executed by either existing P11 workflow.
- **Required behavior:** add a separate workflow file, without replacing or editing any existing workflow, that triggers on pull requests touching the standalone test or its relevant source/dependency paths and runs exactly `pytest -q tests/integration/test_v3_dimension_proposal_restart_replay.py`.
- **Exact scope:** this append-only registration and new file `.github/workflows/p11-dimension-proposal-restart-replay.yml`. No existing workflow edits, no test-file edits, and no production edits.
- **Workflow contract:** use the repository's existing Python 3.12 setup and `pip install -e ".[dev]"`; no secrets, credentials, provider calls, paid services, write permissions, comments or reviewer requests.
- **Required trailer:** `Authorized-Task: PM-M3-DIMENSION-PROPOSAL-RESTART-REPLAY-CI-WIRING-001` on the workflow commit.
- **Explicit exclusions:** no baseline/pinned_sha/secret_allowlist changes; no direct main writes; no PR-body replacement, merge or force push.
- **Acceptance:** the new workflow is present in the PR and exact-head Actions show a run whose job executes the standalone regression. Queued/skipped/in-progress/no-run remains NOT VERIFIED.
