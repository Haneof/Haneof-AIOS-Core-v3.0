# PM-M2-MEDIA-FAILURE-AUDIT-STABLE-IDENTITY-SCOPE-EXTENSION-001

- Date: 2027-01-02
- Workstream: M2 — media failure audit stable identity
- Status: REGISTERED / narrow production and synthetic regression changes staged in this atomic commit / CI NOT VERIFIED
- Related PR: #463
- Parent registration (reference only): `PM-M2-MEDIA-FAILURE-AUDIT-RESTART-LOCATION-ASSERTION-ALIGNMENT-001`. Its append and prior scope remain unchanged.

## User identity decision (2027-01-02 15:49)

> external_record_id 缺失或非法时，fallback 稳定身份用 source_locator + adapter，不用 revision；内容差异靠 failure_digest 区分；source_locator 也不可用时拒绝入账，不生成 ID。

This is the controlling semantic decision for this scope extension.

## Root cause and implementation

- The media typed-ingest failure path previously fabricated an external ID from the raw-content digest when `external_record_id` was missing or invalid. The digest then flowed into normalized field errors and therefore into `audit_id`; changing rejected content silently created another audit identity rather than detecting a same-identity conflict.
- Keep raw media content out of persisted audit values and field-error details. Pass only a one-way content digest into `failure_digest`.
- When a valid `external_record_id` exists, preserve its existing owner-local adapter / external-ID / revision / locator identity behavior; do not widen any source admission.
- When `external_record_id` is missing or invalid, derive `audit_id` from the local subject owner, adapter identity, and reliable `source_locator` only. Do not include `external_revision` in that identity or the fallback-mode content digest.
- If fallback is needed and `source_locator` is missing, blank, or not valid UTF-8 text, reject the input before writing an audit Observation. Do not fabricate an ID.
- A repeated fallback identity with the same failure digest replays idempotently. Different rejected content under that same identity fails closed with an identity-conflict error; it does not create a second audit record.
- Account owner remains part of the local identity. Same-device accounts remain isolated; no cross-account or cross-device sharing is introduced.

## Tests

- Preserve the existing first-valid-object-fact / second-blank-object-fact rejection fixture and every redaction, no-fact-Observation, replay, and World-revision assertion.
- Update the production/test fixture expectation together: changed rejected content under the same audit identity must conflict and must not write another audit.
- Add `tests/integration/test_sensor_pipeline.py` coverage for missing / blank / non-text external IDs, revision-independent fallback replay, content-digest conflict, same-device cross-account negative visibility, and missing/unreliable locator rejection with no audit or World write.
- All test data is synthetic. No raw media or real personal data is used.

## Exact seven-path scope

1. `governance/baseline.json` — append one task ID, one note, and one task scope only.
2. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md` — append this registration.
3. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M2_MEDIA_FAILURE_AUDIT_STABLE_IDENTITY_SCOPE_EXTENSION_001.md` — this new scope-extension record.
4. `src/aios_core/ingest/reality.py` — media failure audit identity / digest separation only.
5. `tests/integration/test_v3_reality_ingest.py` — align the existing synthetic media failure fixture with identity-conflict semantics; do not remove redaction or no-write assertions.
6. `tests/integration/test_sensor_pipeline.py` — new synthetic owner-local sensor failure audit tests.
7. `.github/workflows/p11-m2-media-failure-audit-stable-identity-restart.yml` — dedicated exact-path test trigger and focused test command.

No parent append, older workflow, source admission, ordinary ingest identity, unrelated media pipeline, or other HOLD is changed.

## Baseline / CI / acceptance

Baseline is append-only: `task_id` 131→132, `notes` 105→106, `task_scopes` 89→90. Existing `pinned_sha`, all previous IDs/notes/scopes, `allowed_paths`, `protected_paths`, and the complete `secret_allowlist` remain unchanged.

The dedicated workflow runs the changed existing media audit regression and the new sensor pipeline tests. Registration and implementation in this commit are not acceptance. The dedicated check and full exact-head CI must reach terminal results; 二狗 independently verifies all targeted assertions before any PASS claim. Until then this task remains NOT VERIFIED.

## Guardrails

Open / Draft / unmerged only. Local SQLite and synthetic data only. No cloud sharing, no account/device sharing, no source-admission expansion, no real credentials, no paid services, no main/base writes, no force push, no baseline pin change, no PR metadata/body update, no public comments, and no unfamiliar reviewers.

Required trailer: `Authorized-Task: PM-M2-MEDIA-FAILURE-AUDIT-STABLE-IDENTITY-SCOPE-EXTENSION-001`.
