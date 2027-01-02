# PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-CLAIM-SUPPORT-FIXTURE-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M4 — Summary Event participant provenance / Claim support evidence fixture
- Status: REGISTERED / IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- Related PR: #463; implementation parent `8df350a5f53c88b6a2740ee5df8ef348901376d7`.
- Failure evidence: exact-head workflow `p11-summary-event-participant-closure`, run `53098826435`, job `164426892328`; `tests/integration/test_v3_summary_event_participant_closure.py` fails with `ValueError: garbage candidate source is not pinned support evidence for the target Claim`. The guard is fail-closed: the fixture manually commits a bare Claim and then submits a participant Observation not reachable through a pinned Claim support EvidenceSet.
- Exact implementation: replace the manually constructed/directly stored Claim with `CognitionWritebackService.commit_claim(ClaimWriteRequest(...))`, supplying the exact pinned `participant` Observation as `evidence_refs`, retaining the same synthetic FACT/REPORTED semantics. The normal writer atomically creates EvidenceSet + Claim + Dependency and invokes existing `CognitionEvidencePolicy` and source-admission checks. Pass `claim.claim_id` to `GarbageReviewService.submit_candidate`.
- Existing test assertions remain unchanged outside that Claim fixture/import/reference: EventAnchor `participant_refs`, empty `evidence_set_refs`, Summary admission before/after garbage review, and restart recheck remain in place.
- Deferred discrepancy: the predecessor registration describes an independent `clean_evidence` Observation connected to Event evidence, but the current test has `evidence_set_refs=[]` and does not connect that Observation. This successor intentionally does not modify that discrepancy; keep it for a separate review.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append, and `tests/integration/test_v3_summary_event_participant_closure.py`. Reuse `.github/workflows/p11-summary-event-participant-closure.yml`; no production/helper/workflow/admission edits.
- Baseline append only: task_id 99→100, notes 73→74, task_scopes 57→58. No existing row, pinned_sha, allowed_paths, protected_paths, secret_allowlist, secret_scan_paths or require_trailer change.
- Acceptance: target test execution and dedicated workflow terminal SUCCESS on final exact PR head. Queued/skipped/cancelled/in-progress/absent/failure remains NOT VERIFIED.
- Device/account architecture: synthetic same-owner local SQLite only; no cloud, cross-account/device sharing, paid provider, real credential or personal data.
- Required trailer: `Authorized-Task: PM-M4-SUMMARY-EVENT-PARTICIPANT-CLOSURE-CLAIM-SUPPORT-FIXTURE-ALIGNMENT-001`
