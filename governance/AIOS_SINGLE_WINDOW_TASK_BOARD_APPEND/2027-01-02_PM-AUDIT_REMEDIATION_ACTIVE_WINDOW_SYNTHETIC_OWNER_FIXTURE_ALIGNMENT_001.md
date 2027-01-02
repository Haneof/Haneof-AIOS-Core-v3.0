# PM-AUDIT-REMEDIATION-ACTIVE-WINDOW-SYNTHETIC-OWNER-FIXTURE-ALIGNMENT-001

- Date: 2027-01-02
- Workstream: ActiveRollingWindow durable overflow staging / restart recovery / extraction acknowledgement
- Status: REGISTERED / TEST-ONLY FIXTURE ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Exact-head evidence: PR #463 head `e9283a7b617135eb5bb70f0cc8a6b974edc53ba7`; `tests/audit/test_pm_audit_remediation.py` lines 33, 58, and 83 construct `ActiveRollingWindow` without an explicit `subject_id`. The production constructor `src/aios_core/context/active_window.py:66-74` accepts `subject_id: str | None = None` at line 72.
- Root cause: the synthetic DEF-003 audit-remediation fixture relies on the implicit default subject instead of explicitly assigning the same owner to initial staging, restart recovery, and the fresh post-ack reload.
- Exact change: add `subject_id="synthetic_pm_audit_owner"` to each of the three constructors at lines 33, 58, and 83. No other test code changes.
- Assertions preserved: five recorded turns; active-window bound; pending extraction count and order; restart recovery of turn payloads and references; acknowledgement count; and empty pending extraction state after a fresh reload.
- Preservation: no production code, source admission, runtime behavior, workflow, helper, or unrelated test changed.
- Scope: `governance/baseline.json`, `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, this append record, and `tests/audit/test_pm_audit_remediation.py` only.
- Baseline append: task_id 113→114, notes 87→88, task_scopes 71→72. Existing entries and protected policy values remain unchanged.
- Workflow: reuse active `.github/workflows/p16-convergence-gate.yml`; its PR path filter includes `tests/**` and its `full-core-regression` job runs `pytest -q`. No workflow modification or new workflow.
- Acceptance: target test execution and relevant exact-head CI terminal SUCCESS, followed by independent verification by 二狗. Until then NOT TESTED / NOT VERIFIED.
- Guardrails: synthetic local owner only; preserve account/device isolation and no source-admission expansion; no credentials, personal data, paid service, main/base write, merge, force push, PR metadata/body edit, public comment, reviewer request, or unrelated HOLD change.
- Required commit trailer: `Authorized-Task: PM-AUDIT-REMEDIATION-ACTIVE-WINDOW-SYNTHETIC-OWNER-FIXTURE-ALIGNMENT-001`.
