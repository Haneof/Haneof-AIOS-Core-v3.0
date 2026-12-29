# PM-M6-VECTOR-CATCHUP-EMBED-FAILURE-ATOMICITY-001

- Date: 2026-12-30
- Workstream: M6 — semantic vector recall sidecar
- Status: REGISTERED; test-only scope
- Related PR: #463
- Capability boundary: a vector sidecar catch-up batch must publish atomically. If any embedding call in a multi-batch catch-up fails validation, no subset of that World snapshot may become visible and the sidecar watermark must remain at its pre-call value. The next successful retry must be able to ingest the full authoritative batch.
- Gap observed: existing isolated vector projection tests cover subject filtering, revision/tombstone replacement, model binding, projection loss/rebuild, and the separate legacy-subject backfill path. They do not test a provider failure after one complete embedding batch has succeeded but a later batch is malformed, and therefore do not directly lock the no-partial-publication invariant.
- Authorized change: add a new independent synthetic unit test module. Seed 33 synthetic rows (crossing the 32-document embedding batch boundary); have a deterministic provider return valid embeddings for the first batch and a wrong-dimension vector on the second batch. Assert catch_up raises, watermark remains unchanged, no vector rows or model-binding metadata are published; then repair the synthetic provider and assert a retry indexes all 33 rows and advances the watermark exactly to the snapshot cut.
- Out of scope: production changes unless a separately registered defect is demonstrated; changes to existing vector tests, source code, baseline entries, pinned_sha, secret_allowlist, PR metadata/body, comments, reviewers, external/paid embedding services, network downloads, or merging.
- Validation: a dedicated isolated workflow shall run only the new test with synthetic vectors. Queued/running CI is NOT VERIFIED; no PASS claim until the exact-head workflow completes successfully.
- Workflow wiring receives its own append-only registration before the workflow file is created.
