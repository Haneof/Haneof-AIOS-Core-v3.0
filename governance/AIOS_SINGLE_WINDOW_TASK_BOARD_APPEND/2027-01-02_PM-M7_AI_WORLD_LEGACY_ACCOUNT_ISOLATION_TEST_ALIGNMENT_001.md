# PM-M7-AI-WORLD-LEGACY-ACCOUNT-ISOLATION-TEST-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M7 — AI-world legacy cross-account test alignment
- Parent task: `PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001`
- Status: REGISTERED / TEST-ONLY ALIGNMENT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Device/account contract: accounts are independent; AI Self and Calibration records are owner-local. This task aligns a legacy same-store synthetic integration fixture with the already-enforced `ai_self_owner_id` boundary. It does not introduce shared learning or cross-account/device synchronization.
- Exact-head evidence before change: PR #463 head `7d104b5f78df55ebac145dbd0e48ac58dcfc6622`; target test blob `cfe00e5a58cb36a275492b67beb0b048e9c635b2`. `core-headless` run `53165851505` / job `164636591397` fails the old cross-account core-context, SELF/CALIBRATION read, and AI-self revision expectations. The dedicated cross-user restart workflow run `53165849294` / job `164636584614` is SUCCESS and is retained as supporting positive isolation evidence.
- Implementation contract already present: `AIWorldCognitionService.commit()` stamps AI-self Claims with the requesting account's `ai_self_owner_id`; typed reads exclude claims whose owner marker does not exactly match; typed revise/retract reject a mismatched owner. This task changes tests only and does not adjust that implementation.
- Exact test-only corrections in `tests/integration/test_v3_ai_world.py`:
  1. Core context: user A's SELF Claim is visible to A but not B; B's own SELF Claim is visible to B; neither account sees the other's SELF Claim.
  2. SELF continuity: A and B each read only their respective owner-marked SELF Claim.
  3. CALIBRATION continuity: A and B each read only their respective owner-marked CALIBRATION Claim.
  4. Revision: B's attempt to revise A's SELF/CALIBRATION Claim is rejected; A's persisted revision remains 1; B has no typed view of A's Claim; A can revise its own Claim to revision 2.
- Preserve all unrelated assertions, evidence fixtures, user-scoped-domain checks, source-admission behavior, and every other test in the file. The separate two EvidenceSet raw-payload assertion failures in this file are out of scope and remain assigned to a separately queued test-only task.
- Exact scope: `governance/baseline.json`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`; `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M7_AI_WORLD_LEGACY_ACCOUNT_ISOLATION_TEST_ALIGNMENT_001.md`; `tests/integration/test_v3_ai_world.py` only.
- Baseline change: append exactly one task ID, one task_scope, and one note. Expected counts: task_id 114→115, notes 88→89, task_scopes 72→73. Preserve every existing row, `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception exactly.
- Workflow: reuse existing `.github/workflows/p16-convergence-gate.yml`; its pull-request path filter already includes `tests/**` and its full-core-regression job runs `pytest -q`. No workflow edit.
- Acceptance: the corrected target tests execute successfully; relevant M7 tests and exact-head CI reach terminal SUCCESS; 二狗 independently verifies the final exact head. Until then NOT VERIFIED. A terminal overall CI with failures, a skipped test, or code presence alone is not acceptance.
- Guardrails: no production code, source-admission, workflow, runtime, or helper changes; no cloud or cross-account/device sharing; no real data/credentials, paid services, main write, force push, merge, PR body/metadata update, public comment, reviewer request, or existing HOLD changes. J remains HOLD; all prior fail-closed reconciliations remain unchanged.
- Required trailer: `Authorized-Task: PM-M7-AI-WORLD-LEGACY-ACCOUNT-ISOLATION-TEST-ALIGNMENT-001`
