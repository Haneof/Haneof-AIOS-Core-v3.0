# PM-ENTITY-RELATION-RESIDENT-CAPABILITY-RESTART-ISOLATION-001

- Date: 2027-01-01
- Workstream: Entity / Relation resident capabilities
- Status: REGISTERED / TEST-ONLY IMPLEMENTED / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Coverage gap: no focused integration regression currently exercises the registered `propose_entity`, `revise_entity`, and `upsert_relation` capabilities together through `FusedTurnRuntime` across database recreation and owner boundaries.
- Test path: `tests/integration/test_v3_entity_relation_resident_capability_restart_isolation.py`
- Test design: synthetic local SQLite only. Seed separately owned pinned Observation evidence for `user_1` and `user_2`; use a local fake model handler which emits real `ModelDirective` / `CapabilityCall` requests to the registered capabilities. No provider, network, or cloud inference is called.
- Required coverage:
  1. Create two `user_1` Entities from pinned owner-local evidence through the registered `propose_entity` capability.
  2. Create a `user_2` Entity with the same `entity_key` as a `user_1` Entity and verify the owner-scoped identities are distinct.
  3. Recreate the SQLite store and search index, then verify the Entities remain durable and owner-local.
  4. Revise a current `user_1` Entity from revision 1 to revision 2 through the registered `revise_entity` capability.
  5. Create a `user_1` Relation through the registered `upsert_relation` capability using the current pinned Entity revisions.
  6. Verify the Relation's exact left/right endpoint Dependency edges, evidence-set edge, and pinned source-evidence provenance.
  7. Recreate the SQLite store and index again; verify the Entity revision, Relation, endpoint dependencies, evidence and owner isolation remain durable.
  8. Attempt a `user_1` Relation using a `user_2` endpoint; require a structured capability failure and no Relation or Relation-dependency write.
- Unknown-entity HOLD: every proposal supplies an explicit `canonical_name`; this test does not adjudicate or alter the five unresolved unknown-entity paths and does not change `world_graph.py`.
- Exact scope: `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; this append file; `tests/integration/test_v3_entity_relation_resident_capability_restart_isolation.py`.
- Workflow reuse: existing `.github/workflows/p16-convergence-gate.yml`; its `tests/**` pull-request path already runs `pytest -q`. No workflow edit.
- Baseline append only: task_id 104→105, notes 78→79, task_scopes 62→63. Preserve all existing rows, `pinned_sha`, `allowed_paths`, `protected_paths`, and the one existing `secret_allowlist` exception.
- Acceptance: all synthetic registered-capability, restart, relation dependency/provenance, and cross-owner negative assertions pass in the full-core workflow on the final exact PR head. The task remains NOT VERIFIED until the exact-head CI evidence is available and independently checked by 二狗.
- Architecture: device-local and subject-scoped; no cross-account, cross-device, or cloud sharing.
- Guardrails: no production edits, no source-admission expansion, no semantic changes, no credentials, personal data, paid services, main/base writes, merge, force push, PR-body changes, public comments, or reviewer requests.
- Required trailer: `Authorized-Task: PM-ENTITY-RELATION-RESIDENT-CAPABILITY-RESTART-ISOLATION-001`
