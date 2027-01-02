# PM-M4-DIMENSION-KEY-SEARCH-PROJECTION-001

## Registration and purpose

- Date: 2027-01-02
- Workstream: M4 — revised dimension lifecycle search projection after restart.
- Status: REGISTERED / IMPLEMENTED IN THIS ATOMIC COMMIT / NOT TESTED / NOT VERIFIED.
- Related PR: Haneof/Haneof-AIOS-Core-v3.0#463.

## Exact-head failure evidence

- Pre-change PR head: `b3270f0e3c361796334b6190367a819027776a80`; PR remains Open·Draft and unmerged.
- Exact-head check `revised-lifecycle-restart-evidence` fails in `tests/integration/test_v3_dimension_revised_lifecycle_restart_evidence.py:163`: the expected current DimensionDefinition revision is absent from `index.recall_candidates(KEY, object_types=[dimension_definition])` after restart.
- The existing index whitelist in `src/aios_core/query/search.py::_TEXT_FIELDS` contains only the DimensionDefinition's top-level `name`, `description`, and `expected_value`. `index_texts_for()` does not project `metadata.dimension_key`; `_index_row()` only writes returned text into the rebuildable posting/document projection. The key is therefore not searchable even though the durable DimensionDefinition retains it.
- Classification: production search-projection gap, not lifecycle-state-machine failure and not a stale lifecycle assertion.

## Authorized implementation

In `src/aios_core/query/search.py::index_texts_for` only, add an explicit `object_type == "dimension_definition"` projection branch:

1. Read metadata only when it is a dict.
2. Read `metadata.dimension_key` only when it is a string with non-whitespace content.
3. Append the stripped key to the searchable text list.
4. Do not project full metadata, infer a dimension, alter `derive_dimension()`, or change projection behavior for any other object type.

The change is a rebuildable search projection only. It does not write to World, alter lifecycle state, or affect source admission.

## Regression test and preserved assertions

In `tests/integration/test_v3_dimension_revised_lifecycle_restart_evidence.py`:

- Keep the existing five-revision Candidate→Trial→Active→Revised→Trial lifecycle and restart sequence.
- Keep all existing assertions for backward-edge rejection, unchanged World revision and EvidenceSet/Dependency counts, lifecycle history, exact EvidenceSet references, timestamps, no related-dimension refs, owner scope, dependency closure, and final revision 5.
- Keep the existing positive recall assertion for exact `(dimension_id, 5)`, constrain it to `subject=OWNER`, and assert every returned hit has that owner.
- Add a negative foreign-owner query and assert no hits.
- Add a synthetic `metadata.dimension_key` sentinel to the Observation fixture and assert an Observation-only query does not return it. This proves the new projection is restricted to DimensionDefinition.
- No assertion is removed or weakened. Synthetic local SQLite fixture only.

## Exact six-file scope

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M4_DIMENSION_KEY_SEARCH_PROJECTION_001.md`
- `src/aios_core/query/search.py`
- `tests/integration/test_v3_dimension_revised_lifecycle_restart_evidence.py`
- `.github/workflows/p11-m4-dimension-revised-lifecycle-restart-evidence.yml`

## Baseline and workflow

- Append one task ID, one note, and one task_scope: `124/98/82 → 125/99/83`.
- Preserve all previous baseline rows and values, including `pinned_sha`, `allowed_paths`, `protected_paths`, and the existing `secret_allowlist` exception.
- Reuse `.github/workflows/p11-m4-dimension-revised-lifecycle-restart-evidence.yml`. Add only `src/aios_core/query/search.py` to existing `pull_request.paths` and `push.paths`; keep branches, job, setup, timeout, commands, permissions, and concurrency unchanged.
- The focused workflow and exact-head checks must reach terminal SUCCESS on final head, followed by 二狗 independent verification. Until then NOT TESTED / NOT VERIFIED.

## Isolation and hard boundaries

Synthetic local data only. Accounts and devices remain fully independent. No cloud/cross-account/device sharing, source-admission expansion, lifecycle semantic change, or change to existing HOLD / RECONCILE_REQUIRED items. No real credentials, personal data, paid services, base/main write, force push, PR body/metadata update, public comment, reviewer request, or merge.

Required trailer: `Authorized-Task: PM-M4-DIMENSION-KEY-SEARCH-PROJECTION-001`.
