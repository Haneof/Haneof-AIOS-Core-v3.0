# PM-M5-SUMMARY-BACKLOG-BUDGET-RESTART-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M5 — Summary backlog budget restart recovery
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- Related PR: #463; exact parent head: `79f5cf0e4b3756d0ce70a56d2f14bb91873af997`.
- Exact-head failure evidence: `p11-m5-summary-backlog-budget-restart`, run `53132009677`, job `164530458877`, failed at `tests/integration/test_v3_summary_backlog_budget_restart.py:147`. Exact-head dedicated workflow p11-m5-summary-backlog-budget-restart run 53132009677/job 164530458877 failed at tests/integration/test_v3_summary_backlog_budget_restart.py:147. The actual serialized SourceRef contains object_id=obs_summary_budget_backlog_2025, revision=1, and source_locator=None; the expected dictionary omitted only source_locator.
- Root cause: the serialized SourceRef has the nullable `source_locator` field set to `None`; only the expected dictionary omitted that field. This is an assertion-shape mismatch, not a production or admission defect.
- Exact test-only change: add only `"source_locator": None,` to the existing expected dictionary at lines 147–150. Preserve `object_id`, `revision`, exact list equality, all backlog-budget/restart behavior, and every other assertion.
- Exact scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_SUMMARY_BACKLOG_BUDGET_RESTART_SOURCE_LOCATOR_ASSERTION_ALIGNMENT_001.md`, and `tests/integration/test_v3_summary_backlog_budget_restart.py` only.
- Baseline append only: task_id 107→108, notes 81→82, task_scopes 65→66. Append one task ID, one note, and one scope entry; preserve every prior entry and `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception.
- Workflow reuse: existing `.github/workflows/p11-m5-summary-backlog-budget-restart.yml`; its pull-request workflow runs `pytest -q tests/integration/test_v3_summary_backlog_budget_restart.py`. No workflow edit.
- Acceptance: target test and dedicated workflow must execute and reach terminal SUCCESS on the final exact PR head; until then NOT TESTED / NOT VERIFIED. Independent verification by 二狗 remains outstanding.
- Architecture / guardrails: test-only and synthetic/local; account/device isolation and local-only architecture unchanged. No production or source-admission expansion, credentials, personal data, paid services, main/base write, merge, force push, public comment, reviewer request, PR-body edit, or unrelated HOLD work.
- Required trailer: `Authorized-Task: PM-M5-SUMMARY-BACKLOG-BUDGET-RESTART-SOURCE-LOCATOR-ASSERTION-ALIGNMENT-001`
