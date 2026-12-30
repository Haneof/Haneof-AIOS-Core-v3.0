# P16: Local chat credential ingress and post-enrollment capability isolation

**Task:** `PM-P16-CHAT-CREDENTIAL-LOCAL-INGRESS-001`  
**Status:** design contract; implementation and independent acceptance are pending.  
**Baseline:** stacked on the P16 credential-vault candidate; this document does not change `pinned_sha`.

## Product behavior

A user can say in ordinary chat, for example, “Help me save the login for Example Service.” AIOS may discuss the request and collect non-secret details such as platform and account name. The password itself is captured by a trusted local control, not by the model.

The experience should feel integrated with chat, but the secret-entry control is a separate local security surface. If a user types or pastes a password into the ordinary composer, it must be intercepted locally before any network request. Pattern matching alone cannot guarantee detection of arbitrary passwords, so the primary supported path is an explicit local capture surface (or a locally recognized save intent that opens it).

## Required data flow

```text
ordinary chat: save request + non-secret platform/account
        |
        v
local client intent router
        |
        +---- ordinary non-secret conversation ----> model/provider
        |
        +---- trusted local capture control
                    |
                    | password bytes only
                    v
             per-user Windows vault broker
                    |
                    | DPAPI-protected ciphertext
                    v
             local CredentialVault
                    |
                    | receipt only (credential id + safe metadata)
                    v
             chat UI / model may receive receipt
```

The password must not cross the local trust boundary. In particular, it must not be sent to a hosted model for extraction, classification, summarization, or confirmation.

### Text and voice entry

- Text: open a masked local-only password field embedded in or launched from the chat client. Its value is excluded from chat composer state, analytics, crash reports, clipboard telemetry, and request serialization.
- Voice: use on-device speech recognition for the credential capture surface. Do not send the audio to a cloud transcription or model endpoint. If local speech recognition is unavailable, ask the user to use the secure text field.
- Natural-language chat can specify the intent and non-secret metadata. It cannot be relied on to carry the password itself safely through a cloud chat service.
- A local pre-send DLP scanner blocks high-confidence credential patterns accidentally entered into the ordinary composer. This is a secondary safeguard only; it is not proof that all secrets can be detected.

## Capability boundary after save

The model/runtime process must not receive a Vault instance, DPAPI unprotect handle, plaintext buffer, or any tool/API capable of returning a secret. The current process boundary must be made explicit:

1. A separate per-user Windows broker owns Vault enrollment and the protected-storage operations.
2. The broker exposes a narrow authenticated local IPC contract. Use a named pipe with an ACL restricted to the current user's SID; validate the peer identity and message schema.
3. The enrollment operation accepts a mutable secret buffer only inside the broker, protects it with Windows DPAPI, and wipes the buffer in a `finally` path.
4. The model-facing side receives only an opaque credential ID and non-secret receipt metadata. It cannot call `unprotect`, `display_to_user`, or obtain a reference to broker memory.
5. Authorized display is a separate broker/UI action requiring fresh user confirmation. Plaintext is displayed only in the trusted local UI and is never returned to the model process.
6. If later password autofill is implemented, it must be a separately authorized local action (for example, broker-to-browser secure handoff); it must not become a model-readable password API.

A Python class-level convention is insufficient if the model runtime shares the same process and can import or call the Vault. Process isolation and a narrow IPC protocol are part of the security requirement.

## Failure behavior

- Broker absent, unavailable, timed out, crashed, or unable to validate the caller: fail closed.
- Enrollment failure: do not send the password to the provider; do not store it in ordinary chat, World, memory, or logs; report that saving did not complete.
- Ordinary composer detects likely credential material: stop the outbound request locally and offer the trusted capture flow. Do not echo the matched text in the error.
- The chat UI must clear its transient secure field after completion, cancellation, and failure. The broker must wipe mutable buffers on all paths.

## Acceptance matrix

All tests use synthetic credentials only.

| Case | Required result |
|---|---|
| User asks in chat to save an account | Local intent router opens trusted capture; no secret is sent to provider |
| User types/pastes secret into secure field | Only broker receives secret bytes; provider payload, chat history, World, memory, summaries, traces, logs and telemetry contain none |
| User accidentally pastes a recognizable secret into ordinary composer | Local pre-send guard blocks network transmission |
| Arbitrary password does not match a DLP pattern | Explicit secure-capture UX remains the supported path; no claim of perfect regex detection |
| Vault enrollment succeeds | Only protected ciphertext is stored; mutable secret buffer is wiped |
| Enrollment fails or broker is unavailable | No provider fallback; no plaintext persistence; fail-closed UI response |
| Model attempts to read an enrolled password | No model capability, object reference, IPC method, or tool exists to return plaintext |
| Reveal without fresh user authorization | Denied and audited without exposing secret |
| User authorizes reveal | Secret is displayed only inside trusted local UI, then wiped |
| Broker/runtime process isolation | Tests prove model process cannot access broker memory or invoke DPAPI unprotect |
| Windows integration | Real DPAPI and current-user IPC ACL are exercised on Windows CI |

## Current implementation status

The P16 candidate currently has:
- a local CredentialVault that stores protected secret bytes and metadata separately from the World database;
- Windows DPAPI protection;
- a separate Windows console enrollment path using hidden password input;
- a local reveal path requiring fresh console confirmation;
- guards that reject credential-like material before ordinary chat persistence/provider dispatch.

It does **not** yet have:
- a chat-connected local capture control;
- a local pre-network capture/router contract implemented in a client;
- a separate broker process and authenticated IPC protocol;
- proof that the model process is technically unable to reach the Vault's decrypt/display capability.

Therefore, the existing console is a safe interim enrollment path, not completion of the requested chat-integrated experience. Do not relax the ordinary-chat credential guard to simulate support.


## Repository integration note
The inspected P16 candidate is a headless Python core (`src/aios_core/headless/`) and has no checked-in `apps/`, `frontend/`, `desktop/`, or chat-client package. Therefore, this repository alone cannot deliver the visible chat composer/modal UX. Implementation must either add/identify the actual local client repository and integrate the secure capture control there, or provide a documented local client adapter contract here and keep the feature marked incomplete until a real client is connected. Do not simulate a chat UI by allowing secrets through the headless model request.

## Non-goals

- Never send a password to a hosted model, even temporarily.
- Never put passwords in AIOS durable memory or use them as model context.
- Never persist plaintext in logs, crash dumps, telemetry, analytics, or test artifacts.
- Never add a secret allowlist exception.
- Never claim “saved” until the local broker confirms durable enrollment.
- This contract does not authorize merging the underlying P16 candidate, advancing `pinned_sha`, or bypassing independent review.
