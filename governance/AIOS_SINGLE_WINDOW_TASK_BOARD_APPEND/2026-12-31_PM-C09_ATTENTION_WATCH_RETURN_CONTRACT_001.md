# PM-C09-ATTENTION-WATCH-RETURN-CONTRACT-001

- Date: 2026-12-31
- Workstream: C09 / AttentionWatch runtime contract
- Status: REGISTERED / TEST CORRECTION NOT VERIFIED
- Related PR: #463
- Verified implementation contract: `FusedTurnRuntime._list_attention_watches()` returns a list, whose empty value is `[]`. `AttentionWatchService.current()` returns `tuple[Task, ...]`, whose empty value is `()`. Preserve this distinction.
- Verified predicate: `AttentionWatchService._matches()` evaluates `metadata_equals` against `Observation.metadata`, not `Observation.value`.
- Required changes: change only the failing _list assertion to `[]`, retain current() == `()`; place the synthetic `state_changed=True` key in the matching Observation's metadata; add a negative check proving that the same key present only in value does not match.
- Pre-change blob SHAs: test `tests/integration/test_v3_attention_watch.py` `d76e9c82d2dcf4ceb057d55fc8f1c779fbfb2eac`; read-only implementation confirmation `src/aios_core/wake/attention.py` `0265f8b12bf651066d6de6a6598d6bb145048ef6`; read-only runtime return confirmation `src/aios_core/runtime/turn_runtime.py` `141d983d95346e01612f7a08dfa670fcf8d020f7`.
- Exact scope: this append record, Task Board / baseline registration delta and the listed AttentionWatch integration test only. No production change is authorized here.
- Acceptance: focused tests establish both empty return types, metadata-only matching and future-watch idempotency; exact-head C09 job terminal SUCCESS.
- Guardrails: synthetic local tests only; do not alter matching semantics, source admission, scheduling or Wake dispatch; no real data, credentials, paid service, main write, force push, PR metadata/body changes, comment, reviewer request, merge, pinned_sha or baseline existing-row / secret_allowlist edits.
- Required trailer: `Authorized-Task: PM-C09-ATTENTION-WATCH-RETURN-CONTRACT-001`.
