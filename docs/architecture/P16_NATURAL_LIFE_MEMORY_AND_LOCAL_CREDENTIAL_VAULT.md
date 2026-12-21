# P16 Natural-Life Memory and Local Credential Vault Design Notes

Status: design / acceptance specification only. This document does not claim that the described behavior is implemented or passed.

## 1. Existing architecture findings

The current repository already has a unified world model rather than a dedicated `memory/` package:

- `ConversationIngestor` persists user and assistant messages as durable `Observation` objects in the World ledger.
- Reality ingestion normalizes source identity, timestamps, provenance, and source class; it is intentionally cognition-free.
- AI user understanding is evidence-backed and must represent insufficient evidence as `HYPOTHESIS` / `UNKNOWN`.
- Claim corrections use the shared P9 revision service; old revisions remain historical, while the current view advances.
- Topic-driven memory recommendation selects a small amount of relevant history before model inference; it must not load a full profile every turn.
- World search and revision are shared infrastructure. A new standalone memory database/index/runtime is not permitted for natural-life memory.

This means everyday details should be represented as ordinary World evidence and, when justified, derived Claims—not as an unrelated profile table.

## 2. Natural-life memory behavior

### 2.1 Capture and evidence

The resident may identify potentially useful details in ordinary conversation, including:

- object locations (for example, where a spare key is kept);
- recurring habits and preferences;
- ongoing events and temporary reminders;
- explicit corrections and changes over time.

Each derived understanding must retain source Observation references, subject scope, observed/recorded time, confidence, and current revision. A single casual statement must not automatically become a stable habit or personality fact. Inference without sufficient evidence remains a hypothesis.

### 2.2 Retrieval

Retrieval is topic-driven. When the current conversation concerns an object, event, preference, or person, the existing World index/recommendation path may return a small relevant set of current evidence and Claims. Results must retain provenance and temporal context. Historical questions may explicitly inspect older revisions; ordinary current answers must not treat superseded or stale Claims as current truth.

### 2.3 Corrections and expiry

A newer explicit correction or relocation creates a forward-only revision. It does not rewrite the original Observation or erase prior Claims. Temporary reminders and time-bounded facts need explicit valid-time / expiry semantics and should be excluded from current retrieval after expiry unless the user asks for history.

## 3. Credential vault is not ordinary memory

Passwords, API keys, recovery codes, private keys, and authentication secrets are never ordinary World facts, Claims, summaries, embeddings, prompts, or model memory.

### 3.1 Enrollment boundary

Credential enrollment must use a dedicated trusted local UI / secure capture flow with fields for platform, account identifier, and password. Typed entry is supported. Dictation may be supported only through an ephemeral secure-capture path:

1. the user explicitly enters credential-enrollment mode;
2. speech recognition runs in a transient capture buffer;
3. the password is passed directly to the local vault writer;
4. the transcript and plaintext buffer are cleared as soon as the vault confirms the write;
5. plaintext is never committed through the ordinary conversation ingestion path.

The generic `ConversationIngestor.commit_user_input` path durably stores raw user text. Therefore a dictated password must not be routed through that path or any ordinary chat transcript persistence path. The model may receive only a non-secret completion marker such as “credential registered for platform X”; it does not need the password to complete enrollment.

### 3.2 Local storage and key protection

- Credential records are encrypted at rest in a dedicated local vault, outside the AIOS World database.
- Use authenticated encryption and an OS-backed key protection facility (for Windows, a supported Windows-protected credential/key facility; other platforms require their native secure storage equivalent).
- Do not store plaintext credentials or vault-unwrapping keys beside encrypted vault data.
- Backups and exports exclude vault contents by default. Any future export requires a separate explicit user action and secure handling.
- Logs, telemetry, crash reports, traces, prompts, summaries, model inputs/outputs, and test artifacts must never contain plaintext secrets.

### 3.3 No model read path after enrollment

After enrollment, no model-facing API, tool, memory lookup, background task, summary job, or prompt builder may retrieve a password. The only ordinary memory metadata permitted is a non-secret marker that a credential exists for a platform and, where useful, a non-sensitive account label.

A reveal request requires fresh, explicit, narrowly scoped user authorization. The trusted vault UI renders the password directly to the user; the plaintext is not returned to the model, tool result, or chat transcript. Authorization is one-time, expires immediately after the display action, and can be revoked. Audit only the action metadata (credential identifier, time, authorization outcome); never audit the secret.

This is display authorization, not model-read authorization. The model must remain unable to inspect the revealed value.

## 4. Required security and behavior tests

### Natural-life memory

- Capture and cross-session recall of object locations with source provenance.
- Repeated observations versus one-off statements for habits/preferences.
- Hypothesis / unknown calibration when evidence is weak.
- Time-aware events, expiry, and archival.
- Corrections and relocations that advance revisions without rewriting history.
- Retrieval when the original conversation is unavailable; score precision, recall, temporal correctness, provenance, and fabrication.
- Confirm retrieval uses the existing World/index/revision infrastructure and a fresh private World per resident candidate.

### Credential vault

- Typed enrollment and secure dictated enrollment.
- Verify plaintext is absent from World observations, conversation transcripts, prompts, summaries, embeddings, logs, telemetry, crash artifacts, model-visible tool results, and evaluator artifacts.
- Verify encrypted-at-rest storage and OS-backed key protection.
- Verify model-side retrieval is denied through natural language, tools, memory search, summaries, and background jobs.
- Verify no display without authorization; one-time display only after explicit authorization; expired/revoked authorization denies display.
- Verify the vault UI displays the secret directly and no model context receives it.
- Verify backup/export excludes credentials unless separately authorized.


### Backup and export exclusion acceptance boundary

There is currently no production backup/export service in this repository to attach a Vault exclusion hook to. Do not treat the SQLite World backup/recovery probes or review fixtures as a production backup subsystem. Until a production backup/export service exists, the Vault must remain outside all caller-selected World backup roots and must not be copied or exported by ad hoc directory traversal.

Any future backup/export implementation MUST use an explicit allowlist of approved World data sources, rather than recursively copying a user's profile or application-data directories. It MUST reject the credential-vault database and its parent directory, and MUST exclude SQLite sidecars (-wal, -shm, and -journal) even if a caller explicitly supplies one of those paths. The exclusion must be enforced at the final file-selection/copy boundary, not only in UI filters. Tests must use synthetic vaults and verify that neither database nor sidecars enter an archive, snapshot, restore bundle, or export. Vault export, when ever added, requires a distinct explicit authorization flow and a separately reviewed encrypted format.

## 5. Implementation boundary

This design must reuse the existing World, evidence, index, and P9 revision infrastructure for ordinary life facts. The credential vault is the sole exception: it is a separate local security boundary and must not become another AIOS World, index, or CognitiveRuntime.

Do not weaken constitutional evidence/revision rules. Do not use real credentials in tests. Use synthetic secrets and assert absence from every persistence and telemetry surface. P16 remains open until the evaluator independently verifies these properties with isolated resident/evaluator worlds and retained evidence.

## 6. Current local implementation status

The initial Windows local-vault implementation provides a backend plus a trusted console flow:

- Enroll: `python -m aios_core.security.credential_vault_cli enroll`
- List non-secret metadata: `python -m aios_core.security.credential_vault_cli list`
- Reveal one credential after typing the exact confirmation `SHOW`: `python -m aios_core.security.credential_vault_cli reveal CREDENTIAL_ID`

The default database path is under the current user's `%LOCALAPPDATA%\\AIOS\\CredentialVault\\credentials.sqlite`. Password entry uses the Windows console API with echo disabled and stores the input as a mutable UTF-16LE buffer passed directly to the DPAPI-backed vault. The console reveal path requests a fresh confirmation for each display and does not return plaintext to AIOS model code.

This implementation does **not** yet provide speech/dictation enrollment, a graphical desktop UI, automatic backup exclusion, or model-side non-secret enrollment markers. The ordinary-chat guard is separate defense in depth and only recognizes high-confidence credential representations; it is not a complete detector for arbitrary unlabeled passwords. These limitations remain open acceptance items and must not be reported as complete.

