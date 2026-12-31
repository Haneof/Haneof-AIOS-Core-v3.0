# PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001

- Date: 2026-12-31
- Workstream: M7 / account-local AI Self calibration isolation
- Status: REGISTERED / IMPLEMENTATION NOT VERIFIED
- Related PR: #463

## Contract

Each account has its own local SQLite World and its own AI Self calibration. AI-self-subject cognition Claims written by the typed AI-world service carry the exact `ai_self_owner_id=user_id` marker. The typed current/core-context/snapshot views and revise/retract authorization fail closed unless the persisted owner exactly matches the requesting account.

Historical shared AI-self Claims with no owner marker, and records marked for another account, remain persisted for audit only. They are excluded from model-facing views and cannot be revised or retracted through the typed owner API. Do not migrate, copy, backfill, re-admit or reinterpret these historical records.

This task does not change source-admission rules, allowed source subjects, trust classes, or admission inputs. It creates no cloud storage and no cross-account or cross-device shared experience. Synthetic tests use two independent local SQLite databases, one account per database, and include no-owner and foreign-owner negative controls.

## Exact scope (nine paths)

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2026-12-31_PM-M7_ACCOUNT_LOCAL_AI_SELF_CALIBRATION_ISOLATION_001.md`
- `src/aios_core/ai_world/cognition.py`
- `src/aios_core/curves/provenance.py`
- `tests/integration/test_v3_ai_world_cross_user_context_isolation_after_restart.py`
- `tests/integration/test_v3_ai_world_core_context_cross_user_runtime_restart.py`
- `.github/workflows/p11-m7-ai-world-cross-user-context-isolation-after-restart.yml`
- `.github/workflows/p11-m7-ai-world-core-context-runtime-cross-user-restart.yml`

## Pre-change anchors

- Baseline: `51d5deb6f950bc2c77888a46b8359dd5e8dbf8e5` (64 task IDs / 22 task scopes / 38 notes)
- Task Board: `411d6e992795fac47ecac1a9c8c5d6d80d7b6fa9`
- cognition.py: `a6b80020b52401bbbe06e54b2b5a7b10c205bd53`
- provenance.py: `83909d343af68b7aab027691e1548d8acda04349`
- test_v3_ai_world_cross_user_context_isolation_after_restart.py: `c4170f3a64f82947bd1f37238a50167c9a629610`
- test_v3_ai_world_core_context_cross_user_runtime_restart.py: `8b907b7d7db380e52d517bc66812a518bb1e51b5`
- p11-m7-ai-world-cross-user-context-isolation-after-restart.yml: `4d2f98fd6c154390c792f4e1c22ff4403d5b2656`
- p11-m7-ai-world-core-context-runtime-cross-user-restart.yml: `b196c97b00ea1f1243d5de2396bb866f67302297`
- This append path is absent at the pre-change head and will be created by this registration commit.

## Acceptance

Both M7 workflow jobs must execute their targeted synthetic test files against the exact PR head and reach terminal SUCCESS. Any failure, skipped, queued, in-progress or missing exact-head evidence remains NOT VERIFIED. Landing this task is not acceptance.

## Guardrails

#463 stays Open·Draft·unmerged. No main writes, merge, force push, PR body/metadata update, public comments, reviewer requests, paid services, real credentials/personal data, source-admission expansion, baseline existing-row edits, pinned_sha change or secret_allowlist change.

Authorized-Task: PM-M7-ACCOUNT-LOCAL-AI-SELF-CALIBRATION-ISOLATION-001
