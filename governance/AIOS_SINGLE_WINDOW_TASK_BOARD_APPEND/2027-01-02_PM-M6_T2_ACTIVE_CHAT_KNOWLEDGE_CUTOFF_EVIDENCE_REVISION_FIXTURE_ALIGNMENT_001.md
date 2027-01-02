# PM-M6-T2-ACTIVE-CHAT-KNOWLEDGE-CUTOFF-EVIDENCE-REVISION-FIXTURE-ALIGNMENT-001

Date: 2027-01-02

Register a test-only alignment for the M6 T2 active-chat knowledge-cutoff fixture. The focused test persists EvidenceSet revision 1, then commits counter/context Observations, but resubmits the stale in-memory EvidenceSet still marked revision 1. SQLite correctly requires revision 2. The corrected fixture reads persisted revision 1, constructs an independent revision 2, updates only KnowledgeWindow.world_revision to the current World revision, preserves knowledge_cutoff, then adds role refs and commits revision 2.

Keep the historical-time negative preview and current-time positive support, counter, context and excerpt assertions unchanged. No production code, storage code, admission policy or source-admission changes. No assertions removed or weakened.

Five-file scope:
- governance/baseline.json (append one task ID, note, scope)
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md (append registration)
- governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-02_PM-M6_T2_ACTIVE_CHAT_KNOWLEDGE_CUTOFF_EVIDENCE_REVISION_FIXTURE_ALIGNMENT_001.md (this record)
- tests/runtime/test_provider_memory_maintenance_runtime.py (single fixture correction)
- .github/workflows/p11-m6-t2-active-chat-knowledge-cutoff-evidence.yml (dedicated workflow)

The workflow runs Python 3.12, installs `.[dev]`, and executes only:
`pytest -q tests/runtime/test_provider_memory_maintenance_runtime.py::test_t2_evidence_preview_respects_active_chat_knowledge_cutoff`

Baseline counts: 127/101/85 → 128/102/86. Preserve all historic entries, pinned_sha, allowed_paths, protected_paths and secret_allowlist. Synthetic local SQLite only; maintain device/account isolation. No paid services, credentials, personal data, main writes, force push, merge, public comments or reviewers. Acceptance remains NOT VERIFIED until focused test and dedicated workflow succeed on the final exact head and 二狗 independently verifies.

Authorized-Task: PM-M6-T2-ACTIVE-CHAT-KNOWLEDGE-CUTOFF-EVIDENCE-REVISION-FIXTURE-ALIGNMENT-001
