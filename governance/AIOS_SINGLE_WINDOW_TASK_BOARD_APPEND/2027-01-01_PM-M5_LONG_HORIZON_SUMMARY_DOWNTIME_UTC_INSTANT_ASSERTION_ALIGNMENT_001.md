# PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-UTC-INSTANT-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M5 — long-horizon Summary downtime rebuild; exact UTC-instant identity
- Status: TEST-ONLY IMPLEMENTED / EXACT-HEAD CI PENDING / NOT VERIFIED
- Related PR: #463
- Exact-head root-cause evidence: head `69d443a7d471c7806540b182856dcdb5ce28bf78`, workflow `p11-m5-long-horizon-summary-downtime-rebuild`, run `53136592591`, job `164544724323`. The dedicated regression failed because persisted Summary window bounds use the UTC `Z` spelling while expected aware datetimes use `+00:00`; these strings differ but denote the same instant.
- Authorized correction: only the four exact Summary time comparisons in `tests/integration/test_v3_long_horizon_summary_downtime_rebuild.py` are changed. A test-local parser accepts both `Z` and `+00:00`, requires an aware zero-offset UTC timestamp, normalizes it to UTC, and compares the exact datetime instant including microseconds. The four comparisons cover annual YEAR start/end and MULTI_YEAR_3Y start/end.
- Preserved assertions: exact year set, Summary status/currentness, subject, dimension, source refs, annual-to-3Y source linkage, leaf provenance, restart behavior, unchanged retry count, and all other existing assertions remain unchanged.
- Explicit non-scope: no production code, serialization, temporal model, scheduler, source admission, owner/account isolation, workflow, or unrelated test changes. No source-admission expansion and no use of the older `PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-REBUILD-001` source-locator authorization as authority for this distinct UTC fix.
- Exact four-file scope: `governance/baseline.json` (append one task_id, one note, one task_scopes entry only); `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` (append this task section only); `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M5_LONG_HORIZON_SUMMARY_DOWNTIME_UTC_INSTANT_ASSERTION_ALIGNMENT_001.md` (this registration); `tests/integration/test_v3_long_horizon_summary_downtime_rebuild.py` (four assertion changes plus the parsing helper).
- Workflow reuse: existing `.github/workflows/p11-m5-long-horizon-summary-downtime-rebuild.yml` includes the target test path and focused pytest command. No workflow modification is authorized or required. Acceptance requires the dedicated job to execute on the resulting exact head and reach terminal SUCCESS.
- Fixture policy: existing synthetic observations, synthetic owner/dimension, fixed UTC dates, and temporary SQLite only. No real user data, credentials, provider/network calls, or paid services.
- Baseline constraints: starting counts 108/82/66; append-only result 109/83/67. Preserve all existing task IDs, notes, scopes, `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist` values.
- Acceptance: code presence is not test evidence. Until target test and dedicated workflow report exact-head terminal SUCCESS and 二狗 independently verifies, this task remains NOT VERIFIED.
- Guardrails: #463 remains Open·Draft·unmerged; no main/base writes, force push, PR metadata/body change, public comment, reviewer request, merge, real credentials, paid services, or unrelated files.
- Required trailer: `Authorized-Task: PM-M5-LONG-HORIZON-SUMMARY-DOWNTIME-UTC-INSTANT-ASSERTION-ALIGNMENT-001`.
