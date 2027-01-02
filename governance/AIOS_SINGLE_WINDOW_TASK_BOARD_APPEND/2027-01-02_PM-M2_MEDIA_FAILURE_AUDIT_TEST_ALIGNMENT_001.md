# PM-M2-MEDIA-FAILURE-AUDIT-TEST-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M2 — media failure audit legacy test alignment.
- Status: REGISTERED / TEST-ONLY ALIGNMENT IN ONE ATOMIC COMMIT / CI NOT VERIFIED.
- Parent task: `PM-M2-MEDIA-FAILURE-AUDIT-STABLE-IDENTITY-SCOPE-EXTENSION-001`.

## Controlling identity rule

The 2027-01-02 15:49 user decision governs: when `external_record_id` is missing or invalid, fallback identity is current local subject/account + adapter identity + reliable `source_locator`. `external_revision` and content do not participate in the fallback identity. Content is distinguished with `failure_digest`; changed content under the same fallback identity must fail closed with an identity-conflict error. Missing, blank or unreliable locator means reject without an audit ID or World write.

## Root cause A — obsolete missing-ID assertion

`tests/integration/test_v3_reality_ingest.py::test_invalid_media_mapping_without_external_id_has_distinct_audit_identity` expected two different audit IDs for different descriptor content under the same adapter and locator. That expectation conflicts with the controlling identity rule. Replace it with: exact replay returns the same audit ID with no additional World write; changed descriptor content under the same owner/adapter/locator raises `ingest failure identity conflict`, leaves the World revision unchanged, and does not persist rejected raw content. No production implementation or admission behavior is changed.

## Root cause B — restart fixture stopped being invalid

`tests/integration/test_v3_media_failure_audit_restart_replay.py` changed the second `object_facts` item from blank to nonblank. The validator rejects blank object facts, so the changed fixture became valid and bypassed failure-audit handling. Keep the blank sentinel, vary the descriptor instead, assert the sentinel is still blank, and preserve the existing redaction, no-fact-write, restart, exact-replay, World-revision and stored-payload assertions.

## Owner isolation after restart

Extend the existing `tests/integration/test_sensor_pipeline.py::test_media_failure_fallback_identity_is_owner_local_on_shared_device_store` with close/reopen and index rebuild. Preserve the original negative assertions: account_alpha audit is absent from account_beta's view and vice versa; IDs remain distinct. Repeat the bidirectional visibility checks after restart and assert reads do not advance World revision.

## Exact eight-path scope

1. `governance/baseline.json` — append one task ID, note and scope only.
2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` — append registration.
3. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M2_MEDIA_FAILURE_AUDIT_TEST_ALIGNMENT_001.md` — this task record.
4. `tests/integration/test_v3_reality_ingest.py` — align missing-ID fallback identity regression.
5. `tests/integration/test_v3_media_failure_audit_restart_replay.py` — keep rejected fixture invalid while changing content.
6. `tests/integration/test_sensor_pipeline.py` — preserve and recheck account isolation after SQLite restart.
7. `.github/workflows/p11-m2-media-failure-audit-stable-identity-restart.yml` — expand path filters and targeted regression command.
8. `.github/workflows/p11-m2-media-failure-audit-restart-replay.yml` — trigger on aligned test paths and execute stable-identity regressions alongside restart replay.

## Workflow and acceptance

Both dedicated media workflows run the new fallback identity test, the existing empty-object-fact redaction/idempotency regression, the complete restart-replay test file and the complete sensor pipeline test file. Both workflows must execute and reach terminal SUCCESS on the final exact PR head. Full exact-head CI must also be terminal, and 二狗 independently verifies exact-head test results, redaction, no-write and cross-account restart assertions. Skipped, queued, in-progress, cancelled, absent or failed is NOT VERIFIED.

## Baseline and guardrails

Baseline append only: task_id 132→133, notes 106→107, task_scopes 90→91. Preserve all previous entries, `pinned_sha`, `allowed_paths`, `protected_paths` and `secret_allowlist` exactly. No source code, source-admission, ordinary ingest identity, unrelated HOLD, cloud sharing, cross-device sharing, real credentials, personal data, paid service, main/base writes, force push, merge, PR body/metadata, public comments or reviewer requests.

Required trailer: `Authorized-Task: PM-M2-MEDIA-FAILURE-AUDIT-TEST-ALIGNMENT-001`.
