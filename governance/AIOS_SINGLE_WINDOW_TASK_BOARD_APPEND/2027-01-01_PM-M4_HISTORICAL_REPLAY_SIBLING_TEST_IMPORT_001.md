# PM-M4-HISTORICAL-REPLAY-SIBLING-TEST-IMPORT-001

- Date: 2027-01-01
- Workstream: M4 — historical dimension lifecycle replay regression import repair
- Status: APPEND REGISTERED / IMPLEMENTATION IN THIS AUTHORIZED BATCH / TESTS NOT YET VERIFIED
- Related PR: #463
- Preparation head: `f3a6b34867bc5c8d7b7dba03ed3dfab0345309ee`
- Parent feature: historical lifecycle replay after later advancement; this is a test-import-only correction and does not alter lifecycle semantics.

## Verified root cause

The following three standalone integration tests import a same-directory helper via
`tests.integration.test_v3_dimension_registry`:

1. `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py`
2. `tests/integration/test_v3_dimension_lifecycle_evidence_identity_after_advancement.py`
3. `tests/integration/test_v3_dimension_lifecycle_timestamp_identity_after_advancement.py`

At preparation head, each dedicated exact-head workflow fails during pytest collection
with `ModuleNotFoundError: No module named 'tests'`. No target test function executes.

The repository has no `tests/__init__.py` or `tests/integration/__init__.py`.
`pyproject.toml` sets `pythonpath = ["src"]` and leaves pytest's import mode at its
default. Under the existing standalone-file workflow invocations, the helper is
available as a same-directory top-level module; the absolute `tests.integration`
package prefix is not a valid import contract here.

## Minimal correction

In each of the three target files, replace only this import statement:

```python
from tests.integration.test_v3_dimension_registry import (
```

with:

```python
from test_v3_dimension_registry import (
```

Preserve every imported member, all other imports, fixtures, test bodies, assertions,
lifecycle behavior, and file contents. The helper file is not modified.

## Exact scope

- This append-only registration file.
- `tests/integration/test_v3_dimension_lifecycle_exact_replay_after_advancement.py`
- `tests/integration/test_v3_dimension_lifecycle_evidence_identity_after_advancement.py`
- `tests/integration/test_v3_dimension_lifecycle_timestamp_identity_after_advancement.py`

Each test file is to be committed separately with exactly its one import-line change.

## Existing CI coverage

Reuse the existing dedicated pull-request workflows:
- `p11-m4-dimension-lifecycle-exact-replay-after-advancement`
- `p11-m4-dimension-lifecycle-evidence-identity-after-advancement`
- `p11-m4-dimension-lifecycle-timestamp-identity-after-advancement`

No workflow, shared helper, `pyproject.toml`, `__init__.py`, production, or source-admission
change is authorized.

## Central registration reconciliation

This append is the detailed task registration. Whole-file Task Board and baseline
rewrites are intentionally not included in this batch. Central Task Board/baseline
index reconciliation remains `RECONCILE_REQUIRED`; do not backfill or alter existing
baseline rows, `pinned_sha`, `allowed_paths`, `protected_paths`, or
`secret_allowlist`.

## Acceptance

All three named target tests must pass collection and execute successfully on the
final exact PR head. Their three existing dedicated workflows must reach terminal
SUCCESS on that same final head. Queued, in-progress, skipped, cancelled, absent,
or failed checks remain NOT VERIFIED. The current repository-wide M1–M7 acceptance
matrix is not changed by this import correction.

## Guardrails

PR #463 remains Open/Draft and unmerged. No main/base writes, force push, PR metadata/body
changes, public comments, reviewer requests, paid services, credentials, real personal
data, source-admission expansion, C14 dimension execution, M5 HOLD changes, or any
cross-account/device/cloud sharing. Existing local-device and account-isolation
requirements remain unchanged.

Required trailer on every implementation commit:
`Authorized-Task: PM-M4-HISTORICAL-REPLAY-SIBLING-TEST-IMPORT-001`
