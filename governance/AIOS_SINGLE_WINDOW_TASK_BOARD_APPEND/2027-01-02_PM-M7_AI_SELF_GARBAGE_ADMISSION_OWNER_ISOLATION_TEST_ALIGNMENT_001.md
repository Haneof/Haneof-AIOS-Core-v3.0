# PM-M7-AI-SELF-GARBAGE-ADMISSION-OWNER-ISOLATION-TEST-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M7 — AI Self owner isolation and garbage-source admission across restart
- Status: REGISTERED / test-only alignment included in the same atomic Git Data commit / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Failure evidence: exact head 4b95836dc06d7c0b1bcf8b7973cf7f546cf46be7; workflow run 53282305423, job 165007575559. The focused test currently expects User B to read User A's AI-self Claim before garbage confirmation; the job fails at line 82 because the owner-scoped typed view correctly returns no Claim.
- Controlling architecture: AIOS World data is local to each device. On one device, each account owns an independent memory/experience/calibration partition. AI-self Claims are account-owned by their exact ai_self_owner_id. No account may read another account's AI-self Claim; no cloud or cross-device sharing.
- Root cause: tests/integration/test_v3_ai_self_garbage_admission_restart.py asserts cross-account visibility before garbage confirmation. That expectation is obsolete under the controlling isolation ruling; production owner checks remain unchanged.
- Exact correction: before source-garbage confirmation, User A must read its own SELF Claim via current/core_context/snapshot, while User B must receive an empty result from all three. After the exact User A private source is confirmed garbage, the test closes SQLite, reopens it, rebuilds WorldSearchIndex, constructs fresh readers for both users and requires both to receive empty results from all three. The persisted AI-self Claim remains in World under AI_SELF_SUBJECT_ID with User A ownership metadata; reads do not advance World revision.
- Preservation: rename the test to owner-local wording. Keep the synthetic two-account shared-device SQLite fixture, confirmed garbage lifecycle, durable Claim existence, restart/rebuild flow and all negative isolation assertions. Strengthen rather than weaken User B's pre-garbage negative assertions. No production/admission/writeback/source/trust change, migration, backfill or payload edit.
- Exact five-path scope:
  1. governance/baseline.json
  2. governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md
  3. governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_SELF_GARBAGE_ADMISSION_OWNER_ISOLATION_TEST_ALIGNMENT_001.md
  4. tests/integration/test_v3_ai_self_garbage_admission_restart.py
  5. .github/workflows/p11-m7-shared-ai-self-garbage-admission-restart.yml
- Workflow: extend the existing dedicated workflow's pull_request and push path filters with baseline.json, Task Board and this append. Keep its existing test path, Python 3.12 setup and focused pytest command unchanged.
- Baseline append-only delta: 133/107/91 → 134/108/92. Existing pinned_sha=defddddde9396b7291f50914e393641c8036edaf; allowed_paths, protected_paths, secret_allowlist and every prior task/note/scope remain unchanged.
- Acceptance: focused test and dedicated workflow terminal SUCCESS on final exact PR head; full exact-head CI must be reviewed independently. Queued, skipped, cancelled, in-progress, absent or failed remains NOT VERIFIED. No PASS claim at registration.
- Guardrails: synthetic local SQLite only; no source-admission expansion, production change, cloud/cross-device sharing, real credentials/personal data, paid services, main/base write, force push, merge, PR metadata/body change, public comment or reviewer request. All unresolved HOLD / RECONCILE_REQUIRED items remain fail-closed.
- Required trailer: Authorized-Task: PM-M7-AI-SELF-GARBAGE-ADMISSION-OWNER-ISOLATION-TEST-ALIGNMENT-001
