# PM-M4-REVISED-EVENT-SUMMARY-PROJECTION-CLOSURE-001

## Purpose

Correct M4 Event revision provenance so a valid current REVISED EventAnchor remains admissible as a direct Summary source. A supersedes_refs pointer is historical identity lineage, not a claim that the superseded revision is still an active source of content.

## Exact-head failure evidence

- Repository: Haneof/Haneof-AIOS-Core-v3.0, PR #463.
- Pre-change exact head: 638a0d800a82084bd8fdacb54fbc7e6bc36ba045.
- Workflow: p16-convergence-gate, run 53207601574, job 164768816267 (full-core-regression, terminal failure).
- tests/integration/test_v3_dimension_summary.py::test_event_revision_stales_direct_summary_and_rebuilds_from_current_event_revision fails at line 6840 because prepared_v2.sources does not contain (event.event_id, 2); Event@1 is correctly superseded and the test expects the new current revision.
- Event model requires supersedes_refs for EventStatus.REVISED. EventDimensionService.transition() writes the same Event object ID at the preceding revision into this field.
- GarbageSourceAdmission._referenced_objects_are_excluded() currently walks supersedes_refs as ordinary provenance. It applies _source_ref_is_current_and_active(), which compares the pin against the latest Event revision. Thus Event@2 is rejected because its legitimate lineage pointer Event@1 is no longer latest. DimensionSummaryService.prepare() then filters Event@2 before it can be selected.

## Production correction

In src/aios_core/cleaning/admission.py only:

1. Add a dedicated Event supersession-lineage validator.
2. Require each lineage reference to be pinned, unique, to the same Event object ID, to an earlier revision, to resolve to an existing Event revision, and to have the same subject owner.
3. Apply this check to directly admitted Events and to Event objects encountered inside recursive provenance.
4. Exclude only Event supersedes_refs from the generic live-source recursion. All source_refs, evidence references, participant references, Claim/Summary/EvidenceSet references and other provenance fields retain the existing fail-closed current/active and owner checks.

This is not an admission widening: only a same-object, same-owner historical lineage pointer is validated under its own contract. Event@1 remains inadmissible as a current source after Event@2 exists.

## Regression coverage

Extend the existing synthetic test test_event_revision_stales_direct_summary_and_rebuilds_from_current_event_revision in tests/integration/test_v3_dimension_summary.py:

- Assert Event@1 is no longer admitted as a current source.
- Assert current Event@2 is admitted through its pinned same-owner supersession lineage.
- Change only the synthetic payload owner to user_2 and require admission rejection, preserving account isolation.
- Keep the existing assertions that Event@2 is selected, Event@1 is not selected, the previous Summary revision becomes stale, and the rebuilt Summary references Event@2 only.

No assertion is removed, relaxed, or reclassified. Synthetic local SQLite fixtures only.

## Exact five-file scope

- governance/baseline.json
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_REVISED_EVENT_SUMMARY_PROJECTION_CLOSURE_001.md
- src/aios_core/cleaning/admission.py
- tests/integration/test_v3_dimension_summary.py

Baseline append only: task_id 122→123, notes 96→97, task_scopes 80→81. Existing rows and pinned_sha, allowed_paths, protected_paths, and secret_allowlist remain unchanged.

## Workflow and acceptance

Reuse .github/workflows/p16-convergence-gate.yml; its pull-request paths already include src/aios_core/** and tests/**, and it runs pytest -q. No workflow edit.

Status on registration: NOT TESTED / NOT VERIFIED. Acceptance requires the targeted regression and full exact-head P16 workflow to execute and reach terminal SUCCESS, followed by 二狗 independent verification. No PASS claim before that. Unrelated exact-head failures remain independent.

## Guardrails

No changes to Merge/Split/rejected/archived terminal semantics, source-admission scope for other object types, account/device isolation, World search indexing, Summary window selection, baseline historic rows, protected policy fields, workflows, PR metadata, or any existing HOLD / RECONCILE_REQUIRED item. No real user data, credentials, paid services, main/base writes, force push, merge, public comments, or reviewer requests.

Required trailer: Authorized-Task: PM-M4-REVISED-EVENT-SUMMARY-PROJECTION-CLOSURE-001.
