# PM-M3-DIMENSION-PROPOSAL-REPLAY-TEST-SCOPE-RECONCILIATION-001 — explicit test-scope reconciliation for durable proposal replay

- **Date:** 2027-01-01
- **Status:** REGISTERED / SCOPE RECONCILED / TEST-ONLY / NOT IMPLEMENTED / NOT TESTED / NOT VERIFIED.
- **Parent append (historical, immutable):** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M3_DIMENSION_PROPOSAL_EXACT_REPLAY_AFTER_RESTART_001.md` — `PM-M3-DIMENSION-PROPOSAL-EXACT-REPLAY-AFTER-RESTART-001`.
- **Child CI append (historical, immutable):** `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-30_PM-M3_DIMENSION_PROPOSAL_RESTART_REPLAY_CI_WIRING_001.md` — `PM-M3-DIMENSION-PROPOSAL-RESTART-REPLAY-CI-WIRING-001`.
- **Purpose:** the parent append restricted its test scope to `tests/integration/test_v3_dimension_registry.py`, while the separately-created durable proposal replay regression is `tests/integration/test_v3_dimension_proposal_restart_replay.py`. The child append authorizes only the already-created dedicated workflow. This new append is the explicit 2027-01-01 scope reconciliation; it does not rewrite, backdate, or reinterpret either historical append or prior commits.

## Exact failure evidence and diagnosis

- Exact preparation head: `1bdc900cb142beecc5e5aba5fab85c09518db654`.
- Dedicated workflow: `p11-dimension-proposal-restart-replay`, run `53020687055`, job `164172887132`, terminal FAILURE.
- Failure: `tests/integration/test_v3_dimension_proposal_restart_replay.py:122`, actual selected payload count 5, expected 6 (one DimensionDefinition + one EvidenceSet + one DimensionDerivation + three Dependency edges).
- Production implementation: `src/aios_core/dimensions/registry.py:505-537` creates two fixed Dependency edges and one `EvidenceSet → each evidence source` edge. With the one-observation synthetic fixture, three edges are expected. The CI failure is in test helper selection, not evidence that production proposal omitted an edge.
- Test helper: `tests/integration/test_v3_dimension_proposal_restart_replay.py:94-95` does not include `receipt.evidence_set_id` in the `dependent_id` set, so it omits the `EvidenceSet → Observation` edge.
- A second statically identified assertion at `tests/integration/test_v3_dimension_proposal_restart_replay.py:162` queries metadata-only `dimension_key`. `src/aios_core/query/search.py:66` indexes DimensionDefinition `name`, `description`, and `expected_value`, not metadata `dimension_key`. This second failure was not reached in the cited run and is a static test/index-contract diagnosis, not an observed CI failure.

## Explicitly authorized exact implementation scope

Only `tests/integration/test_v3_dimension_proposal_restart_replay.py`, with exactly two test-only changes:

1. Near line 94, extend the helper's `dependent_id` membership set to include `receipt.evidence_set_id`. Do not lower or remove the line 122 expected count (6); preserve full payload equality before/after restart.
2. Near line 162, change the recall query from `dim:synthetic_proposal_restart_replay` to the indexed DimensionDefinition name `Synthetic restart replay dimension`.

Preserve every other assertion, including receipt equality, unchanged World revision, unchanged object counts and payloads, Candidate revision 1, pinned proposal EvidenceSet reference, single current indexed revision, and duplicate-key rejection without writes.

## CI and exclusions

- Reuse the existing `.github/workflows/p11-dimension-proposal-restart-replay.yml`; it already runs exactly `pytest -q tests/integration/test_v3_dimension_proposal_restart_replay.py`. No workflow edit is authorized.
- No production edits, no `registry.py` or `search.py` edits, no source-admission changes or expansion, no cross-account/device/cloud sharing.
- Preserve both historical parent/child append files byte-for-byte. Do not edit `tests/integration/test_v3_dimension_registry.py` as part of this reconciliation task.
- Synthetic fixture and temporary local SQLite only; no real user data, credentials, provider/network calls or paid services.

## Registration / acceptance

- This append, one baseline `task_id`, one baseline `notes`, one exact `task_scopes` entry, and one appended Task Board section are the central registration for this scope reconciliation package.
- Required implementation commit trailer: `Authorized-Task: PM-M3-DIMENSION-PROPOSAL-REPLAY-TEST-SCOPE-RECONCILIATION-001`.
- Acceptance requires the named test and dedicated proposal-replay workflow to execute on the final exact PR head and reach terminal SUCCESS. Queued, skipped, cancelled, in-progress, missing, or failed checks remain NOT VERIFIED. M1–M7 acceptance is unchanged.

## Guardrails

PR #463 remains Open·Draft·unmerged. No main/base writes, force push, merge, PR metadata/body updates, public comments, reviewer requests, pinned_sha/allowed_paths/protected_paths/secret_allowlist changes, baseline existing-row edits, paid services, secrets, or real personal data.
