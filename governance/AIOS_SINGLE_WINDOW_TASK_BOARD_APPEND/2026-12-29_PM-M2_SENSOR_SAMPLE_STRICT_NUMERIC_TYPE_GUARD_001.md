# PM-M2-SENSOR-SAMPLE-STRICT-NUMERIC-TYPE-GUARD-001

- **Status:** REGISTERED / M2 INPUT VALIDATION + M1 SENSOR INGEST / SYNTHETIC TEST-AND-IMPLEMENTATION.
- **Observed gap:** wearable IMU and PPG ingestion convert every sample value with float(raw_value). That admits booleans and numeric-looking strings as sensor measurements even though the public sample contract is numeric. Existing sensor tests cover NaN/infinity and timestamp ordering, but not bool/string coercion.
- **Required behavior:** reject bool and non-int/float sample values before compression, observation construction or World commit; continue accepting finite int/float values; continue rejecting non-finite values.
- **Required regression:** synthetic parameterized cases for IMU and PPG using bool and numeric-string values; assert a ValueError for invalid sample value, no new World revision, and no new Observation. Include positive integer/float cases or rely on the existing stream ingestion tests to prove valid numeric inputs still work.
- **Fixture policy:** synthetic timestamps, numeric samples, device IDs and temporary SQLite store only; no real sensor data, provider/network/model calls, credentials or paid services.
- **Exact scope:** this append-only registration file, src/aios_core/ingest/sensor_pipeline.py, and tests/ingest/test_sensor_pipeline.py only. No workflow, baseline, main/base or unrelated test/source changes.
- **Required trailer:** Authorized-Task: PM-M2-SENSOR-SAMPLE-STRICT-NUMERIC-TYPE-GUARD-001 on every implementation/test commit.
- **Guardrails:** no governance/baseline.json edits, existing baseline rows, pinned_sha or secret_allowlist changes; no main/base writes, force push, merge, PR metadata changes, public comments or reviewer requests.
- **Acceptance:** focused sensor-pipeline tests execute successfully and exact-head workflow coverage for the changed test/source paths reports SUCCESS. A committed test without execution, or queued/skipped/in-progress/no-run CI, remains NOT VERIFIED.
