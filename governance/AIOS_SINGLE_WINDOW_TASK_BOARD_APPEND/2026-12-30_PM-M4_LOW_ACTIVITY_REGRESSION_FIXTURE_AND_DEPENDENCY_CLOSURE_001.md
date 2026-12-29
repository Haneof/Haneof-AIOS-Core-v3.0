# PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001

- Date: 2026-12-30
- Workstream: M4 — dimension low-activity recovery regression quality
- Status: REGISTERED / repair standalone test prerequisites and complete declared provenance assertions
- Related PR: #463
- Parent task: PM-M4-LOW-ACTIVITY-RECOVERY-LIFECYCLE-001
- Verified finding: `tests/integration/test_v3_dimension_low_activity_recovery_lifecycle.py` references `_seed`, `_request`, and `NOW` but defines none of them. Neither `tests/conftest.py` nor `tests/integration/conftest.py` exists at this branch head. The dedicated workflow invokes this file directly, so the test would fail before exercising the lifecycle unless its fixture prerequisites are supplied.
- Second verified finding: the parent task explicitly requires asserting the Dependency closure for each transition, but the current regression only verifies EvidenceSet members and lifecycle history; it does not inspect Dependency rows.
- Required change: make the existing low-activity test self-contained with deterministic synthetic Observation setup, temporary SQLite, an explicit DimensionProposalRequest factory, and a fixed UTC timestamp. Preserve the Candidate → Trial → Active → LOW_ACTIVITY → Active sequence and all existing assertions.
- Required additional assertions: for each transition, verify the DimensionDefinition revision depends on that transition's exact EvidenceSet revision through `dimension_lifecycle_uses_evidence_set`, and that the EvidenceSet depends on the exact source Observation revision through `dimension_transition_evidence_contains_source`. Verify exact changed_at timestamps and that the four transition EvidenceSets are distinct.
- Acceptance: dedicated `p11-m4-dimension-low-activity-recovery-lifecycle` workflow executes the corrected test successfully on an exact head. Queued, skipped, absent or otherwise unexecuted remains NOT VERIFIED.
- Exact scope: append this registration and make a targeted correction to `tests/integration/test_v3_dimension_low_activity_recovery_lifecycle.py`. No production-code change, no unrelated workflow changes, no semantic changes to lifecycle policy.
- Fixture policy: synthetic owner and evidence only; fixed UTC timestamps; temporary SQLite; no credentials, external services, model/provider calls, real user data, Promise/EventAnchor semantics, publication lease semantics, or paid services.
- Guardrails: do not edit `governance/baseline.json`, existing baseline rows, `pinned_sha`, or `secret_allowlist`; no main/base writes, force push, PR body/metadata changes, public comments, reviewer requests, or merge.
- Required trailer on the test-fix commit: `Authorized-Task: PM-M4-LOW-ACTIVITY-REGRESSION-FIXTURE-AND-DEPENDENCY-CLOSURE-001`.
