# PM-M6-INSPECT-AI-SELF-OWNER-RAPPORT-READONLY-TEST-HARNESS-ALIGNMENT-001

- Date: 2027-01-01
- Workstream: M6 — AI-Self owner-scoped Rapport direct inspection
- Package ID: `PM-M6-INSPECT-AI-SELF-OWNER-RAPPORT-READONLY-TEST-HARNESS-ALIGNMENT-001`
- Status: APPEND-ONLY TASK RECORD WRITTEN / CENTRAL BASELINE + TASK BOARD REGISTRATION RECONCILE_REQUIRED / TEST IMPLEMENTED IN THIS COMMIT / NOT TESTED / NOT VERIFIED.
- Related PR: #463
- Pre-change head: `d82e17189952969a254df03f568ad04e87267b9f`
- Successor context: the predecessor append `2026-12-30_PM-M6_INSPECT_AI_SELF_OWNER_SCOPED_RAPPORT_READ_001.md` exists, but its task ID was not recorded in the central Task Board or baseline. Its scope explicitly prohibited modifying existing tests. This successor is a separate append-only record and grants only the narrow wrapper change below; it does not rewrite or backfill the predecessor.
- Root cause: in `tests/integration/test_v3_inspect_ai_self_owner_scoped_rapport_read.py`, wrapper `assert_direct_inspection_is_read_only` called `original_inspect` before the post-call World revision assertion and `guarded_reads.append`. A foreign-owner denial raises from `original_inspect`, skipping both the read-only check and call recording. Thus the four-read sequence assertion saw only the two successful reads; the foreign-denial helper assertions themselves still ran.
- Authorized test-only change: wrap `original_inspect(self, object_id, revision=revision)` in `try/finally`. In `finally`, call `current_world_revision()`, assert it equals the captured pre-call revision, and append `(object_id, revision, before, after)`. The original return value and denial exception continue to propagate. No production code or source-admission behavior changes.
- Assertions preserved without weakening: the exact four-call read order (A-own, A-foreign-denied, B-own, B-foreign-denied); every before/after World revision equality check; owner-local successful reads; foreign-owner denial; absent/null payload behavior; sentinel non-disclosure; original payload/revision immutability checks; all other test assertions.
- Exact changed paths in this fallback commit:
  1. `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-M6_INSPECT_AI_SELF_OWNER_RAPPORT_READONLY_TEST_HARNESS_ALIGNMENT_001.md`
  2. `tests/integration/test_v3_inspect_ai_self_owner_scoped_rapport_read.py`
- Workflow: reuse `.github/workflows/p11-m6-inspect-ai-self-owner-scoped-rapport-read.yml` unchanged. Its pull_request and push filters already watch the target test path and its command runs the target pytest file. The test modification is sufficient to trigger it; no workflow edit is included.
- Central registration exception: the earlier four-file confirmation card included full replacements for `governance/baseline.json` and `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`, but did not expose their per-file append diffs for independent inspection. Under the user's hard boundary, those central files are intentionally NOT changed in this fallback. Their registration is recorded as `RECONCILE_REQUIRED / NOT APPLIED`; do not infer central registration from this append file. Baseline remains at 94 task IDs / 68 notes / 52 task scopes.
- Baseline policy unchanged because baseline was not touched: `pinned_sha=defddddde9396b7291f50914e393641c8036edaf`; `allowed_paths`, `protected_paths`, and the single existing `secret_allowlist` exception remain unchanged.
- Required trailer: `Authorized-Task: PM-M6-INSPECT-AI-SELF-OWNER-RAPPORT-READONLY-TEST-HARNESS-ALIGNMENT-001`.
- Acceptance: this task remains NOT TESTED / NOT VERIFIED until the target pytest and the existing dedicated workflow both reach terminal SUCCESS on the final exact PR head. A successful wrapper alignment alone does not close M6 or M1–M7.
- M6-B foreign-owner audit-counter coverage: `RECONCILE_REQUIRED`; excluded from this package and not modified.
- Next queue: `PM-M4-SAME-KEY-OWNER-SOURCE-REF-NULL-LOCATOR-ASSERTION-ALIGNMENT-001`; not included or pushed in this batch.
- Other exclusions remain fail-closed: pending extraction; cross-user share package and old shared append; unresolved provider/Connector/Skill promotion/Specialist sharing/Promise→Rapport recovery semantics; C14 dimension; M5 holds; source-admission expansion; external commit ratification, rollback or trailer repair, including the P16 five-commit chain.
- Overall acceptance snapshot unchanged: M1–M7 all PARTIAL; 24 items NOT VERIFIED; 0 PASS.
- Guardrails: keep PR #463 Open·Draft and unmerged; no main/base write, force push, merge, PR body/metadata changes, public comments, reviewer requests, credentials, paid services, or modifications to baseline/Task Board existing content.
