# PM-M4-EVENT-TRANSITION-EXACT-REPLAY-AFTER-RESTART-001

- Date: 2026-12-30
- Workstream: M4 — Event dimension and evidence-linked lifecycle writes
- Status: REGISTERED; synthetic test-only scope
- Related PR: #463
- Constitution basis: `AIOS_v3.0_Event_Dimension_Constitution.md`: Event is an independent observation axis and preserves its evidence chain.
- Gap observed: existing Event tests cover participant reference preservation during transition, participant owner isolation, and rejection of participant replacement fields. `EventDimensionService.transition()` also resolves a stable operation identity from the pinned Event revision and canonical request, but no dedicated `tests/integration/test_v3_event_dimension.py` case was found that repeats the exact same transition after discarding/reopening SQLite.
- Authorized change: add an independent synthetic integration test that seeds owner-local participant and evidence Observations, forms an Event, applies one `REVISED` transition with fixed timestamp/reason/evidence, closes all objects, reopens SQLite and rebuilds the index, reconstructs the EventDimensionService, and submits the identical transition request pinned to the original Event revision.
- Required assertions: replay returns the same Event ID, revision 2, status, evidence-set ID, and original transition World revision; current World revision does not advance; latest Event remains revision 2; exact participant refs from revision 1 are preserved in revision 2; evidence/support refs do not duplicate; only one revision-2 Event and its transition evidence/dependency closure exist.
- Negative boundary: changing the transition reason or timestamp while reusing the same pinned request must be rejected as an idempotency identity conflict, without advancing World revision or changing the durable Event revision. Keep this as a separate attempt after proving exact replay.
- Out of scope: production source changes, Event semantics or transition graph changes, participant semantics changes, baseline/pinned_sha/secret_allowlist changes, real user data, credentials, providers/network, paid services, PR metadata/comments/reviewers, and merge.
- Validation: a dedicated workflow runs only the new synthetic test under Python 3.12. Queued/running is NOT VERIFIED; a completed successful exact-head run plus independent review is required before closing.
- If the regression exposes a production defect, stop before editing production code and create a separate append-only production-fix registration.
