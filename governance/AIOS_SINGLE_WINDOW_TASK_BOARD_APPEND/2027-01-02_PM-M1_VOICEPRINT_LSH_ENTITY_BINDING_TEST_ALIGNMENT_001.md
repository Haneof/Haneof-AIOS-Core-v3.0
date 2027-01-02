# PM-M1-VOICEPRINT-LSH-ENTITY-BINDING-TEST-ALIGNMENT-001

## Purpose

Align two historical M1-001R voiceprint LSH test modules with the already-implemented entity-scoped candidate-search API. This is a test-only call-site correction; it does not relax candidate filtering, source admission, or local account/device isolation.

## Exact-head failure evidence

- Repository: `Haneof/Haneof-AIOS-Core-v3.0`, PR #463.
- Pre-change head: `a97e40d196b76b88dbabcbdaeaeb2f1755d38e27`.
- Workflow: `p16-convergence-gate`, run `53200485030`, job `164746254811` (`full-core-regression`, terminal failure).
- `tests/unit/test_m1_001r_adv_independent_redteam.py::TestLshRedTeam::test_24_speakers_720_stream_slices_100_percent_pure`: expected zero misassignments, observed 240.
- `...::test_same_person_reappearance_clusters_tightly`: expected `spk-05`, observed `spk-21`.
- `tests/unit/test_m1_001r_high_entropy_audio.py::TestGate2_24SpeakerLSH::test_480_stream_slices_cluster_with_100_percent_purity`: expected zero misassignments, observed 160.
- `...::test_core_partners_vs_background_are_precisely_separated`: held-out query expected `vp_00`, observed `vp_12`.

## Root cause and established API contract

The production implementation in `src/aios_core/ingest/multimodal_edge.py` accepts keyword-only `entity_id` on both `candidate_search` and `assign_slice`. Candidate enumeration requires exact equality between the stored entity binding and query binding. A query without `entity_id` intentionally searches only unbound voiceprints. The failing test fixtures already register entity bindings, but their four query call sites omit the binding. This is a stale test invocation contract; production filtering must remain intact.

## Implemented test-only correction

1. In the redteam module, pass `index.entity_id(vp_id)` to the 720-slice `assign_slice` call.
2. In the redteam module, pass `index.entity_id("spk-05")` to the same-person reappearance `candidate_search`.
3. Add `test_entity_scoped_search_never_crosses_binding`: entity A sees only A, entity B sees only B, unbound lookup sees only unbound entries, and a bound-only index queried without the binding returns no candidates and fails closed on assignment.
4. In the high-entropy module, pass `index.entity_id(vp_id)` to the 480-slice `assign_slice` call and held-out top-1 `candidate_search`.

## Assertion and scope preservation

All existing assertions remain unchanged, including 720/480 stream purity, same-person top-1 and distance threshold, 8 bound / 16 unbound population checks, intra/inter Hamming separation, and 128-bit signature width. The production implementation is not modified.

Exact five-file scope:

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M1_VOICEPRINT_LSH_ENTITY_BINDING_TEST_ALIGNMENT_001.md`
- `tests/unit/test_m1_001r_adv_independent_redteam.py`
- `tests/unit/test_m1_001r_high_entropy_audio.py`

Baseline append only: task_id 121→122, notes 95→96, task_scopes 79→80. Existing entries and `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist` are preserved. Reuse `.github/workflows/p16-convergence-gate.yml`; no workflow edit.

## Acceptance

Status at registration: NOT TESTED / NOT VERIFIED. Run both focused modules on the final exact head, verify the new regression is collected and passes, inspect exact-head CI and relevant job logs, and obtain 二狗 independent verification. Overall M1–M7 acceptance remains separate; unrelated failures do not become PASS.

## Guardrails

Synthetic data only. No production changes, source-admission widening, real voiceprints, personal data, credentials, paid services, cloud-shared memory, cross-account/device sharing, pinned SHA changes, historic baseline rewrites, main/base writes, force push, merge, public comments, or reviewer requests. All pre-existing HOLD / RECONCILE_REQUIRED scopes remain fail-closed.

Authorized task: `PM-M1-VOICEPRINT-LSH-ENTITY-BINDING-TEST-ALIGNMENT-001`.
