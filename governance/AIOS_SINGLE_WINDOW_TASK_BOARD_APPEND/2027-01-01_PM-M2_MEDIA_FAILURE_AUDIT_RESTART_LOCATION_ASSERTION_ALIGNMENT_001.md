# PM-M2-MEDIA-FAILURE-AUDIT-RESTART-LOCATION-ASSERTION-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M2 — media failure audit location assertion alignment
- Status: REGISTERED / TEST-ONLY ASSERTION ALIGNMENT IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED
- Related PR: #463
- Preparation / implementation parent: `d446877d117144ff4e73679a70a9ddec0f567898`
- Failure evidence: exact-head workflow run `53082191885`, job `164374322874`, check `media-failure-audit-restart-replay`, terminal failure at `tests/integration/test_v3_media_failure_audit_restart_replay.py:61`.

## Root cause

The failed assertion required an error location beginning with `object_facts` and containing `[1]`. The production field validator `reject_empty_object_facts` validates the `object_facts` field as a whole; `_validation_failure_fields` joins Pydantic's error location parts. The resulting location is field-level `object_facts`, consistent with the existing regression in `tests/integration/test_v3_reality_ingest.py` that checks `item["location"] == "object_facts"`. This is a test expectation alignment, not a production defect.

## Exact implementation

In `tests/integration/test_v3_media_failure_audit_restart_replay.py`, replace only the four-line assertion block:

```python
assert any(
    item["location"].startswith("object_facts") and "[1]" in item["location"]
    for item in errors
)
```

with:

```python
assert any(item["location"] == "object_facts" for item in errors)
```

All remaining assertions and test setup remain byte-for-byte unchanged.

## Preserved regression coverage

- Descriptor/object_facts contents do not leak into the failure audit.
- Rejected media descriptor does not create the synthetic Observation.
- Original World revision and audit payload are captured.
- SQLite store closes and reopens; the same audit ID replays exactly.
- Replay causes no additional World write and preserves audit payload.
- A changed rejected mapping triggers identity conflict while preserving the original audit and World revision.

## Exact scope

- `governance/baseline.json` (one task ID, one note, one scope append only)
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` (one append-only registration)
- This append file
- `tests/integration/test_v3_media_failure_audit_restart_replay.py` (one assertion block only)

No production `reality.py` changes, no source-admission changes, no workflow changes, no other test changes.

## Workflow and acceptance

Reuse `.github/workflows/p11-m2-media-failure-audit-restart-replay.yml` (existing blob `577867753d4f3ad2dc6af88a060077f59fbadaf6`). Its path filter already covers the target test and append file. Acceptance requires the standalone test to execute and this dedicated workflow to reach terminal SUCCESS on the final exact PR head. Queued, skipped, in-progress, cancelled, absent, or failed checks remain NOT VERIFIED.

## Baseline and guardrails

Baseline counts append from 95/69/53 to 96/70/54. Every pre-existing task ID, note, scope, `pinned_sha`, `allowed_paths`, `protected_paths`, and the single `secret_allowlist` exception remain unchanged. The three pre-existing final entries are amended only with trailing commas to make JSON append syntax valid; no old value is deleted or rewritten.

Synthetic local SQLite only. Devices and accounts remain independent. No cloud/cross-account/device sharing, source-admission expansion, real credentials, personal data, raw media, paid services, main/base writes, force push, merge, PR body changes, comments, or reviewer requests. PR #463 remains Open/Draft/unmerged.

Required trailer: `Authorized-Task: PM-M2-MEDIA-FAILURE-AUDIT-RESTART-LOCATION-ASSERTION-ALIGNMENT-001`.
