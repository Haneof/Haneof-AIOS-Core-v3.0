# PM-M2-SENSOR-STRICT-NUMERIC-VALIDATION-CI-WIRING-001

- Date: 2026-12-30
- Workstream: M2 — sensor ingestion validation; CI evidence for the already registered PM-M2-SENSOR-SAMPLE-STRICT-NUMERIC-TYPE-GUARD-001
- Status: REGISTERED / synthetic regression coverage and dedicated CI only
- Related PR: #463
- Parent task: `PM-M2-SENSOR-SAMPLE-STRICT-NUMERIC-TYPE-GUARD-001` (2026-12-29 registration; its exact scope remains unchanged)
- Constitutional basis: AIOS v3.0 Data Acquisition Constitution §§II–V requires typed source-adapter facts and canonical Observation ingestion; malformed values must not be converted into fictitious sensor facts.
- Observed coverage gap: the strict numeric guard is present in both IMU and PPG ingestion, but the registered parent task's required bool/numeric-string regression cases are not in `tests/ingest/test_sensor_pipeline.py`. Current exact-head workflows also do not directly execute that file when only its test path changes, so a separate CI contract is needed to produce evidence.
- Required regression: append synthetic parameterized tests to `tests/ingest/test_sensor_pipeline.py` for both IMU and PPG. Put an invalid bool or numeric-looking string in a later sample, prove each public ingestion method raises ValueError before calling its compressor, and prove World revision and Observation count remain unchanged. Existing finite numeric stream tests remain the positive-path coverage.
- Required CI: add a dedicated workflow that triggers for this registration, `tests/ingest/test_sensor_pipeline.py`, or the workflow itself, and runs only the new strict-numeric validation cases by pytest name selection. Python 3.12; no network/provider/model services.
- Fixture policy: synthetic sensor values and fixed UTC timestamps; temporary SQLite only; no real sensor data, credentials, provider/network/model calls, or paid services.
- Exact scope: this append-only registration, append-only additions to `tests/ingest/test_sensor_pipeline.py`, and new `.github/workflows/p11-m2-sensor-strict-numeric-validation.yml`. No production edits and no changes to the parent registration or its other files.
- Guardrails: no `governance/baseline.json`, existing baseline rows, `pinned_sha`, or `secret_allowlist` changes; no main/base writes, force push, PR metadata/body changes, comments, reviewer requests, merge, credentials, or paid services.
- Acceptance: the dedicated exact-head job must execute the new IMU and PPG invalid-type cases and report SUCCESS. Queued, skipped, in-progress, absent, or unobserved remains NOT VERIFIED.
- Required trailer: `Authorized-Task: PM-M2-SENSOR-STRICT-NUMERIC-VALIDATION-CI-WIRING-001` on every implementation/test/workflow commit.
