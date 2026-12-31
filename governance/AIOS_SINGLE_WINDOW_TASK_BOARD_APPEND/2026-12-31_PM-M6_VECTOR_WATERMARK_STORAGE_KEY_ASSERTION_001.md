# PM-M6-VECTOR-WATERMARK-STORAGE-KEY-ASSERTION-001

- Date: 2026-12-31
- Workstream: M6 — vector sidecar watermark / derived projection integrity
- Status: REGISTERED / TEST CORRECTION NOT VERIFIED
- Related PR: #463
- Source contract: `src/aios_core/query/vector_index.py` defines `_WATERMARK_KEY = "vector_watermark_world_revision"`; `watermark()` and catch-up use that canonical key. The source implementation is normative for this task. The failing assertion in `tests/unit/test_vector_index_embedding_failure_atomicity.py` queries obsolete `world_revision`.
- Required change: correct only the SQL assertion to query `vector_watermark_world_revision`; preserve row count, failure atomicity, retry, and watermark value assertions. Add/retain an explicit assertion that this canonical metadata key is present with the expected value.
- Pre-change blob SHAs: read-only source `src/aios_core/query/vector_index.py` `c9bd6d1ed9d266b2366040878a3a28b65024c279`; test `b4055d296c7fb9e8f52f1495762cdf79767a9f0e`.
- Exact scope: this append record, Task Board / baseline registration delta and the listed unit test only. Do not edit vector production code or other vector tests.
- Acceptance: focused vector atomicity test observes the canonical key and watermark; exact-head related CI terminal SUCCESS. Until then NOT VERIFIED.
- Guardrails: vector remains a rebuildable derived projection and never writes World; no network provider, paid service, credentials, main write, force push, PR metadata/body change, comment, reviewer request, merge or baseline existing-row / pinned_sha / secret_allowlist edit.
- Required trailer: `Authorized-Task: PM-M6-VECTOR-WATERMARK-STORAGE-KEY-ASSERTION-001`.
