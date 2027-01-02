# PM-M6-FOREIGN-OWNER-INSPECTION-AUDIT-COUNTER-001

- Date: 2026-12-31
- Workstream: M6 — direct World object inspection / private-owner isolation
- Status: REGISTERED / IMPLEMENTATION NOT VERIFIED
- Related PR: #463
- Current enforcement: `FusedTurnRuntime._scoped_payload()` rejects any object whose subject is outside `_runtime_subject_scope()`; `_inspect_world_object()` currently exposes no attempt counter or audit surface.
- Technical contract: every foreign-owner `inspect_world_object` read attempt is counted and audit-recorded on the denial path. The increment occurs in a `finally` block and therefore executes when the foreign-owner rejection is raised. Denial remains fail-closed: no foreign payload, sentinel, owner metadata or content is returned or surfaced to model-facing capability data. The minimal audit event is runtime-instance-local and metadata-only (capability + denied outcome); never store rejected payload/private content. Same-owner reads do not increment the counter.
- Required implementation: distinguish the foreign-owner rejection with a private exception; catch only around the direct inspection path; increment the count and append a metadata-only audit record in `finally`; expose read-only count/audit accessors. Do not modify GarbageSourceAdmission or any admission predicate.
- Required regression: extend the existing synthetic FusedTurnRuntime integration test to assert exactly one denied attempt, one metadata-only event, no count for same-owner read, no foreign sentinel in history, and no mutation of either inspected object.
- Pre-change blob SHAs: `src/aios_core/runtime/turn_runtime.py` `141d983d95346e01612f7a08dfa670fcf8d020f7`; test `240732dcc3842f8f845c2fe67f1342aa1bd3ce0b`.
- Exact scope: this append record, Task Board / baseline registration delta, the listed runtime module and standalone integration test only.
- Acceptance: focused synthetic direct-read test passes; foreign attempt is counted once in the finally path without payload exposure; exact-head M6 check terminal SUCCESS. Otherwise NOT VERIFIED.
- Guardrails: no cross-owner exception, no source-admission expansion, no World write/audit object, no sharing/Claim mutation, no real data, credentials, provider/network calls, paid service, main write, force push, PR metadata/body changes, comments, reviewer requests, pinned_sha change or merge.
- Required trailer: `Authorized-Task: PM-M6-FOREIGN-OWNER-INSPECTION-AUDIT-COUNTER-001`.
