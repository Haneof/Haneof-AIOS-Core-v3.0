# PM-M7-PROMISE-TERMINAL-REPLAY-AFTER-RESTART-001

- Date: 2026-12-30
- Workstream: M7 — AI Self model, Promise ledger, and continuing Rapport maintenance
- Status: REGISTERED; synthetic test-only scope
- Related PR: #463
- Constitution basis: `AIOS_v3.0_AI_Self_Model_Constitution.md`, Sections II–IV: commitments belong in the unified WorldStore as evidence-linked Claims; Promise revisions and corrections remain durable and auditable.
- Gap observed: existing AI-Self tests cover Promise creation identity, same-process rejection/retry, CAS failure recovery, terminal-history reads after restart, and fulfilled/cancelled lineage admission after restart. No dedicated regression was found that completes a Promise transition, restarts the SQLite-backed tracker, then repeats the exact terminal request and proves recovery returns the original receipt without another Claim revision or Rapport curve point.
- Authorized change: add a new independent synthetic integration test parameterized for both `fulfill` and `cancel`. It must create a Promise, record one terminal transition with explicit fixed timestamp and exact transition text, close all first-process objects, reopen SQLite and instantiate a fresh `AISelfMindTracker`, then repeat the exact same terminal request. Assert (1) the same Promise ID and terminal revision/status, (2) replay receipt retains the original terminal operation's World revision, (3) World revision does not advance during exact replay after restart, (4) latest Promise Claim remains revision 2, (5) terminal metadata is unchanged, and (6) the owner-local Rapport curve point signature does not gain a duplicate.
- Negative boundary: a changed terminal reason/note or timestamp remains rejected and cannot create another Promise revision or Rapport point. Only include negative variants if they are deterministic without relying on wall-clock defaults.
- Out of scope: production `ai_self.py` changes, new Promise state semantics, changes to Rapport scoring or curve identity, admission changes, baseline/pinned_sha/secret_allowlist changes, real user data, credentials, external/paid services, PR metadata/comments/reviewers, and merging.
- Validation: isolated synthetic workflow must run only the new test file; queued/running is NOT VERIFIED. A successful exact-head run and independent review are required before this regression is closed.
- If the test exposes a production defect, stop before changing production code and register a separate production-fix task first.
