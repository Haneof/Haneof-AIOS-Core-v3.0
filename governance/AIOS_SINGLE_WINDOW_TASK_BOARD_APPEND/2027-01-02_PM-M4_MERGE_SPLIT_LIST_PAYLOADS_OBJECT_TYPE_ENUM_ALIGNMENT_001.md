# PM-M4-MERGE-SPLIT-LIST-PAYLOADS-OBJECT-TYPE-ENUM-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: M4 — Merge/Split related DimensionDefinition restart regression.
- Status: REGISTERED / test-only ObjectType enum alignment / NOT TESTED / NOT VERIFIED.
- Related PR: #463
- Exact-head failure: `955105167d0f1128b5a3be93069b3ec5e4375c10`; dedicated workflow `p11-m4-dimension-merge-split-related-refs-restart`, run `53286276355`, job `165020356602`. The MERGED and SPLIT parameter cases fail at test line 231 because list_payloads receives a string and storage accesses .value.
- API contract: `SQLiteWorldStore.list_payloads(object_type: ObjectType | None)` at `src/aios_core/storage/sqlite_store.py:1381-1388`; implementation uses `object_type.value` at `:1404-1406`.
- Root cause: four test calls pass plain strings at lines 231, 232, 247 and 248. Both lifecycle branches exercise the pre-reversal snapshots and post-reversal equality queries. Test fixture/API typing only; production behavior is correct.
- Exact correction: two evidence_set calls use `ObjectType.EVIDENCE_SET`; two dependency calls use `ObjectType.DEPENDENCY`. Import already exists. No query or storage behavior changes.
- Preservation: keep all four calls and all lifecycle history, exact related refs/order/revisions, restart/rebuild, replay/no extra World write, terminal-read boundary, ordinary source-admission rejection, stale/wrong-type negatives, foreign-account negatives and atomic no-reversal assertions. No assertion deleted or weakened.
- Exact five paths:
  1. `governance/baseline.json`
  2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
  3. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_MERGE_SPLIT_LIST_PAYLOADS_OBJECT_TYPE_ENUM_ALIGNMENT_001.md`
  4. `tests/integration/test_v3_dimension_merge_split_related_refs_restart.py`
  5. `.github/workflows/p11-m4-dimension-merge-split-related-refs-restart.yml`
- Workflow: add only this append path to pull_request and push; existing test path and command unchanged.
- Baseline: 134/108/92 → 135/109/93. Preserve `pinned_sha=defddddde9396b7291f50914e393641c8036edaf`, prior entries, allowed/protected paths and secret allowlist.
- No production/admission/owner-isolation changes. Synthetic local SQLite only; no credentials, personal data, cloud/device sharing, paid services, main/base writes, merge, force push, comments, reviewers or PR body changes.
- Acceptance: dedicated workflow and both parameterized cases terminal SUCCESS on final exact head, full exact-head CI terminal, and 二狗 independent verification. Otherwise NOT VERIFIED.
- Required trailer: `Authorized-Task: PM-M4-MERGE-SPLIT-LIST-PAYLOADS-OBJECT-TYPE-ENUM-ALIGNMENT-001`
