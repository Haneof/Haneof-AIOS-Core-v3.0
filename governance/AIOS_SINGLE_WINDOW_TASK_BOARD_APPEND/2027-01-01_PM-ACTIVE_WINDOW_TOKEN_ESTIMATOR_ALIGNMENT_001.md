# PM-ACTIVE-WINDOW-TOKEN-ESTIMATOR-ALIGNMENT-001 — ActiveWindow raw-text token estimator alignment

- Date: 2027-01-01
- Workstream: local ActiveRollingWindow active-window budget estimation
- Status: REGISTERED / IMPLEMENTATION AND TARGETED REGRESSIONS AUTHORIZED / NOT TESTED / NOT VERIFIED.
- Parent / successor relationship: this is a narrow successor to PM-ACTIVE-WINDOW-STAGING-OWNER-ISOLATION-001. It supersedes only that task's statement that `_estimate_tokens` must remain unchanged; it does not reopen any other excluded scope from the predecessor.
- Architecture ruling: each device is local and independent; each account on a device is fully isolated. No cloud, cross-account, or cross-device sharing of experience or calibration.

## Verified baseline

At base head `4723b4c306828f4db65fdfb122b6fc6889d151e1`, `ActiveRollingWindow._estimate_tokens` uses `max(1, (len(text) + 3) // 4)`, which applies the ASCII 0.25-token/character rate to Chinese text. The existing `aios_core.context.tokenization.count_text_tokens` is the canonical plain-text estimator: CJK-like characters are estimated at 0.7 token/character, other characters at 0.25, and the aggregate is rounded up. The JSON-oriented `estimate_tokens` serializes objects first and is explicitly not appropriate for this raw user/assistant text boundary.

## Exact scope

- `governance/baseline.json`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md`
- `governance/AIOS_SINGLE_WINDOW_TASK_BOARD_APPEND/2027-01-01_PM-ACTIVE_WINDOW_TOKEN_ESTIMATOR_ALIGNMENT_001.md`
- `src/aios_core/context/active_window.py`
- `tests/context/test_active_window.py`

## Authorized implementation

- Make `_estimate_tokens(text)` delegate to `count_text_tokens(text)`.
- Keep user text and assistant text separately estimated, then summed exactly as before. Do not JSON-serialize the pair or include refs, timestamps, or metadata in this task.
- Keep the existing six-turn limit, 1500-token budget, oldest-first eviction, pending-extraction behavior, staging persistence, owner/session keys, Observation records, and source-admission behavior unchanged.
- Do not modify `tokenization.py`, `continuity.py`, ContextController, provider token budgets, `turn_runtime.py`, or the P14 workflow.

## Targeted regressions

- CJK threshold: six turns with 250 CJK characters in each side estimate 350 tokens/turn; only the oldest turns are evicted until the active text estimate is within 1500.
- ASCII boundary: six turns with 500 ASCII characters on each side total exactly 1500 tokens and are not evicted.
- Mixed text: each side contains 100 CJK and 400 ASCII characters; verify the canonical mixed rate and oldest-first eviction.
- Single oversized newest turn: preserve the entire sole turn without truncation or eviction even when its estimate exceeds 1500.
- Same-owner different-session isolation: retain and execute the existing `test_same_owner_different_sessions_restore_only_the_matching_session` regression; do not duplicate it.
- Separate local databases: add a synthetic regression proving two accounts with separate local SQLite stores can use the same session ID without sharing staged turns. Retain the existing shared-World owner-isolation regression too.

## Fail-closed semantic holds

- `RECONCILE_REQUIRED`: a single newest turn over 1500 remains complete and is not truncated. Preserve current behavior; do not decide whether an individual turn must obey a hard cap.
- `RECONCILE_REQUIRED`: the budget currently counts raw user/assistant text only, not serialized refs, timestamps, or metadata. Preserve text-only accounting; do not claim it equals the total model prompt token count.
- These two holds do not block this bounded estimator substitution because this task does not change either policy.

## Overlap exclusions

- Do not touch C14 guard/dimension contracts, M5 Summary holds, direct-inspect, old sibling repair, M6 tuple/CurvePoint, the two old M7 cross-user append records, built-in Candidate migration policy, P14 Summary stage/session lifecycle, P14 time-window semantics, P14 token-pressure work in `continuity.py`/`tokenization.py`/ContextController/provider budgets, or the three pending-extraction semantic holds. Do not execute or reuse any share package or old shared append. Do not expand source admission. The six pre-existing P14 integration failures are separately tracked and are not repaired or mixed into this batch.

## Workflow and acceptance

The existing `.github/workflows/p14-long-context.yml` already includes `tests/context/test_active_window.py` in its pull-request and push filters and pytest command; do not edit the workflow. The named ActiveWindow module must execute on the final exact PR head and its tests must pass. P14 may still report the six separately tracked pre-existing integration failures; that overall workflow failure is not to be relabeled as PASS. This task remains NOT VERIFIED until exact-head CI evidence and the user's independent verification are available.

- Baseline delta: append one Task ID, one note, and one exact task scope only. Expected `task_id` 91→92, `notes` 65→66, `task_scopes` 49→50. Preserve all existing entries and values, including `pinned_sha`, `allowed_paths`, `protected_paths`, and `secret_allowlist`.
- Required commit trailer: `Authorized-Task: PM-ACTIVE-WINDOW-TOKEN-ESTIMATOR-ALIGNMENT-001`.
- Guardrails: #463 remains Open·Draft·unmerged; no main/base writes, force push, merge, PR metadata/body changes, comments, reviewer requests, paid services, credentials, personal data, or whole-file `update_file` writes.
