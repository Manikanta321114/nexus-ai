# NEXUS AI — Complete Engineering Audit

**Audit Scope:** Full backend (`backend/app`, `backend/tests`), frontend (`frontend/src`), database schema, provider adapters, security controls, failover engine, UI workflows, performance profile, and deployment readiness of **NEXUS AI** (`C:\Users\HP\.gemini\antigravity\scratch\nexus-ai`).  
**Baseline Verified Before Fixes:** `pytest` (`11/11` passing), live `gemini-4-hydrogen` sync + SSE streaming chat (`AQ.` key validated against 70 `/v1beta/models`), and all 15 Hugging Face catalog IDs checked against `huggingface.co/api/models`.

---

## Executive Summary

NEXUS AI already has a solid architectural foundation: a clean provider adapter abstraction (`BaseProviderAdapter` + `ProviderRegistry`), strong secret isolation (Fernet `.secrets.vault` + Windows DPAPI `.master.dpapi` + `SecretRedactingFilter`), an honest cost/quota confirmation gate, EXIF-stripping upload pipeline, and a lazy-loaded React/Vite frontend.

However, a line-by-line review revealed **16 concrete engineering issues** across concurrency, security hardening, provider metadata honesty, async resource cleanup, SSE reliability, error handling, accessibility, and test coverage—all documented below and scheduled for remediation before interview presentation.

---

## Findings by Severity

### CRITICAL
*(None identified that leak plaintext API keys to disk, SQLite, or frontend bundles in default loopback mode; highest immediate risks are rated HIGH below.)*

---

### HIGH

#### AUD-01 — Vault singleton bypassed when `app_settings` is passed (Concurrency Race & Repeated DPAPI Calls)
- **File path:** `backend/app/security/vault.py` (`get_vault`, lines 192–198)
- **Problem:** Calling `get_vault(app_settings)` constructs a brand-new `EncryptedKeyVault(app_settings)` instance every time `app_settings is not None`—which every FastAPI router passes via `request.app.state.settings`.
- **Why it matters:** Concurrent key writes/deletes create separate `threading.RLock()` instances and can race on `.secrets.vault.tmp -> .secrets.vault`. On Windows, it also repeatedly executes `CryptUnprotectData` per request.
- **Recommended correction:** Cache `EncryptedKeyVault` instances in a thread-safe dictionary keyed by resolved `(storage_dir, master_key_hash)` while keeping `reset_vault_cache()` for test isolation.
- **Verification method:** Unit test verifying two calls with equivalent `Settings` return the same cached instance (`is`), plus concurrent `store_key`/`delete_key` tests.

#### AUD-02 — Authentication endpoints lack brute-force rate limiting and reverse-proxy HTTPS awareness
- **File path:** `backend/app/routers/auth.py` (`auth_setup`, `auth_login`, lines 62–120), `backend/app/security/rate_limit.py`
- **Problem:** Neither `/api/auth/login` nor `/api/auth/setup` checks `SlidingWindowRateLimiter`. Additionally, `secure=request.url.scheme == "https"` misses TLS termination behind Nginx/Caddy/Cloudflare where `X-Forwarded-Proto: https` is set, and `SlidingWindowRateLimiter._buckets` never prunes expired client keys over long uptime.
- **Why it matters:** Public deployments (`NEXUS_AUTH_MODE=password_auth`) would allow unlimited password guessing on `/api/auth/login` and could drop the cookie `Secure` flag behind reverse proxies.
- **Recommended correction:** Apply strict sliding-window rate limiting to `/api/auth/login` (e.g., 10 attempts / 60s per IP) and `/api/auth/setup`, check `X-Forwarded-Proto == "https"` alongside `request.url.scheme`, and evict stale empty buckets in `SlidingWindowRateLimiter`.
- **Verification method:** Automated pytest asserting `429 Too Many Requests` after repeated failed logins and cookie `Secure` attribute under `X-Forwarded-Proto: https`.

#### AUD-03 — `live_available` hardcoded `True` for Hugging Face and missing operation/source metadata on models
- **File path:** `backend/app/routers/providers.py` (`list_models`, lines 147–187), `backend/app/providers/gemini_adapter.py`, `backend/app/providers/hf_adapter.py`, `backend/app/providers/catalog.py`, `backend/app/providers/base.py`
- **Problem:**
  1. `list_models` sets `d["live_available"] = (m.id in p_live) if m.provider != "huggingface" else True`, unconditionally reporting every HF catalog model as live-available even when the Hub didn't report it warm.
  2. `GeminiProviderAdapter.validate_key` only extracts model IDs and discards `supportedGenerationMethods`, `inputTokenLimit`, and `outputTokenLimit` returned by `/v1beta/models`.
  3. `ModelDescriptor` has no `metadata_source` or `last_verified` fields, nor dynamic method verification per key.
- **Why it matters:** Advertising `live_available=True` without checking live API discovery violates truth-in-UI principles and hides broken/unavailable models in Explore Models.
- **Recommended correction:** Add `metadata_source`, `last_verified`, and `supported_methods` to `ModelDescriptor`; parse `supportedGenerationMethods` during Gemini key validation; validate HF warm inference models concurrently across Hub endpoints with safe cached fallback and reflect actual discovered IDs in `live_available`; verify `supportedGenerationMethods` for Gemini chat/image models before marking `live_available`.
- **Verification method:** Integration tests inspecting `/api/models` responses for verified vs. unverified HF/Gemini keys and metadata provenance fields.

#### AUD-04 — Unclosed async SDK HTTP clients and unmapped streaming HTTP errors in compatible adapter
- **File path:** `backend/app/providers/gemini_adapter.py` (lines 270, 320, 375), `backend/app/providers/hf_adapter.py` (lines 237, 269, 318, 361), `backend/app/providers/compat_adapter.py` (`_safe_url`, `chat_stream`, lines 56–70, 154–185), `backend/app/security/sanitizer.py`
- **Problem:**
  1. `GeminiProviderAdapter` creates `genai.Client` instances without closing `await client.aio.aclose()`. `HuggingFaceProviderAdapter` creates `AsyncInferenceClient` instances without calling `await client.close()`.
  2. `CompatibleProviderAdapter.chat_stream` catches generic `Exception` rather than mapping `openai.APIStatusError` (`401`/`402`/`403`/`429`), so streaming auth/quota/rate-limit errors never trigger `key_status_update` or failover.
  3. `CompatibleProviderAdapter._safe_url` ignores runtime `Settings` overrides, and `validate_external_base_url` does not reject URL credentials (`user:pass@host`) while external HTTP calls do not explicitly set `follow_redirects=False`.
- **Why it matters:** Unclosed async sessions leak sockets/RAM over long sessions (harmful on 8 GB RAM laptops), broken streaming error mapping leaves bad keys marked `valid`, and SSRF protections are weaker without rejecting URL userinfo and HTTP redirects.
- **Recommended correction:** Always close `client.aio.aclose()` / `client.close()` in `finally` blocks, reuse shared HTTP error mapping across sync and streaming in `compat_adapter.py`, disallow URL userinfo in `validate_external_base_url`, and pass `follow_redirects=False` on outbound validation/download `httpx` clients.
- **Verification method:** Unit tests covering `compat_adapter.chat_stream` 401/429 failover mapping, URL userinfo rejection in `validate_external_base_url`, and SDK client `.close()`/`.aclose()` invocation.

#### AUD-05 — Missing explicit storage containment check on file serving/deletion and unconfigured Pillow decompression ceiling
- **File path:** `backend/app/routers/images.py` (`serve_image_file`, `download_generated_image`, `delete_image_item`), `backend/app/services/image_service.py` (`_load_reference_uploads`), `backend/app/security/uploads.py`
- **Problem:** Image serving, download, deletion, and reference-loading read `Path(rec.file_path)` / `Path(rec.thumb_path)` directly from SQLite without verifying `resolved.is_relative_to(cfg.active_storage_dir.resolve())`. Separately, `uploads.py` leaves `Image.MAX_IMAGE_PIXELS` at Pillow's ~89MP default, risking >350 MB decoded pixel buffers on 8 GB RAM laptops.
- **Why it matters:** If a DB record or backup were tampered with, arbitrary filesystem reads/deletes could occur (`403`/`400` containment guard missing). A crafted high-pixel-count image could cause transient OOM pressure.
- **Recommended correction:** Add `ensure_path_within_storage(path, cfg.active_storage_dir)` enforced at every read, download, delete, and reference-load boundary, and set an explicit laptop-safe `Image.MAX_IMAGE_PIXELS = 40_000_000`.
- **Verification method:** Regression test seeding an out-of-bounds `file_path` row and asserting HTTP `403` / rejection without touching the outside file, plus decompression-limit check.

---

### MEDIUM

#### AUD-06 — Disabled API keys counted as `valid_keys` in Usage Dashboard & failover pool stats
- **File path:** `backend/app/services/usage_service.py` (line 52), `backend/app/services/key_manager.py` (line 414), `backend/app/routers/images.py` (line 446)
- **Problem:** `build_usage_dashboard` increments `valid_keys` when `k.status == "valid"` even if `k.is_enabled` is `False`, contradicting `/api/providers` (`valid_keys`). `get_eligible_keys` `stats["valid"]` similarly ignores `is_enabled`, and `CapabilityTestRunRequest(test_type="auth")` selects `rows[0]` without preferring enabled keys.
- **Why it matters:** Disabling a key still shows `Valid Keys: 1` on the Usage Dashboard while requests fail with `ALL_KEYS_DISABLED`, confusing users during troubleshooting.
- **Recommended correction:** Only count `k.is_enabled` keys in active `valid_keys`/`cooling_down_keys`/`quota_exhausted_keys` operational readiness (and expose `disabled_keys` explicitly), and prefer `is_enabled == True` first in `capability-test/run` (`auth`).
- **Verification method:** Unit test adding a valid key, disabling it, and verifying `/api/usage` reports `valid_keys == 0`.

#### AUD-07 — Key replacement does not reject duplicate key fingerprints; SSE failover skips sibling `account_group` propagation
- **File path:** `backend/app/services/key_manager.py` (`replace_or_update_key`, lines 310–325), `backend/app/routers/chat.py` (`chat_stream`, lines 551–696)
- **Problem:**
  1. `replace_or_update_key` stores a new secret without checking if another key entry for the same user & provider already has that `key_fingerprint`.
  2. `chat_stream` duplicates ~80 lines of failover logic from `key_manager.py` without propagating `account_level_exhaustion` across sibling keys in the same `account_group`, and leaves an unused local closure `_stream_runner` (lines 553–581) in place.
- **Why it matters:** Duplicate keys break priority/telemetry separation; unpropagated org exhaustion in SSE chat lets follow-up requests waste attempts against sibling org keys already known exhausted.
- **Recommended correction:** Add duplicate fingerprint guard to `replace_or_update_key`, extract shared `account_group` exhaustion helper used by both `execute_with_failover` and `chat_stream`, and remove dead `_stream_runner`.
- **Verification method:** Pytest cases for duplicate fingerprint rejection on `PATCH /api/keys/{id}` and SSE `QUOTA_EXHAUSTED` propagating across sibling keys.

#### AUD-08 — `get_gallery` (`kind="all"`) merges unbounded slices in Python memory; `execute_with_failover` cooldown vs DB commits
- **File path:** `backend/app/routers/images.py` (lines 290–322)
- **Problem:** Requesting `kind="all"` fetches `limit + offset` rows from both `GeneratedImage` and `UploadedImage` tables, sorts in Python, and slices `[offset:offset+limit]`.
- **Why it matters:** High pagination offsets unnecessarily load extra ORM rows into Python memory.
- **Recommended correction:** Use a SQL `union_all` of `(id, kind, created_at)` sorted and paginated cleanly in SQLite (`LIMIT`/`OFFSET`), hydrating only the exact page of IDs returned.
- **Verification method:** Existing gallery pagination test plus mixed generated+uploaded ordering/offset test.

#### AUD-09 — SSE parser trims whitespace and mishandles CRLF / multi-line `data:` frames
- **File path:** `frontend/src/api/client.ts` (`streamChat`, lines 278–309)
- **Problem:** `streamChat` splits solely on `\n\n`, strips whitespace around every `data:` payload via `line.slice(5).trim()`, fails to join multiple `data:` lines with `\n`, skips parsing if a trailing block lacks `\n\n`, and throws uncaught `JSON.parse` errors inside the read loop.
- **Why it matters:** While FastAPI sends JSON `{"delta": " ..."}`, non-standard CRLF proxies (`\r\n\r\n`) or incomplete/malformed tail chunks break streaming unexpectedly.
- **Recommended correction:** Normalize `\r\n` -> `\n` (or handle both `\n\n` and `\r\n\r\n`), follow SSE spec (`data:` optional single leading space only, joined by `\n`), flush trailing buffered event cleanly on stream end, and handle malformed frames gracefully.
- **Verification method:** TypeScript build + manual/automated SSE stream test including multiline markdown/code responses.

#### AUD-10 — Silent backend-boot spinner lockup & missing non-stream error/confirmation parity
- **File path:** `frontend/src/App.tsx` (lines 75–85), `frontend/src/pages/ChatPage.tsx` (lines 80, 178–184, 272–292)
- **Problem:**
  1. `App.tsx`: `checkAuthAndBoot` swallows connection errors silently (`catch {}`), leaving `auth === null` and trapping users on an infinite `"Connecting to NEXUS AI backend..."` spinner if the backend is down.
  2. `ChatPage.tsx`: when `streamEnabled` is `false`, `chatSync` ignores `action_required === "CONFIRM_PAID_IMAGE_GENERATION"` and drops `err.action === "ADD_NEW_API_KEY"`. Also `consentChecked` defaults to `true` silently instead of requiring explicit user consent like `ImageStudioPage`, and clicking Stop aborts before reloading any cancelled partial assistant message saved by the backend.
- **Why it matters:** Breaks first-run UX if only Vite started, silently breaks chat-triggered paid image confirmations in non-stream mode, and undermines explicit biometric/photo consent consistency.
- **Recommended correction:** Add backend connection error state + `"Retry Connection"` UI in `App.tsx`, wire `CONFIRM_PAID_IMAGE_GENERATION` and `ADD_NEW_API_KEY` in `chatSync`, default `consentChecked` to `false` in `ChatPage` (syncing UI prompt cleanly), and preserve/sync cancelled partial stream messages on Stop.
- **Verification method:** Browser QA with streaming off, Stop mid-generation, and backend retry flow.

#### AUD-11 — Unhandled promise rejections on Settings mutations & missing destructive action confirmations
- **File path:** `frontend/src/pages/SettingsPage.tsx` (lines 175–241), `frontend/src/pages/GalleryPage.tsx` (line 36), `frontend/src/pages/ImageStudioPage.tsx` (line 763), `frontend/src/components/layout/Sidebar.tsx` (lines 190–254)
- **Problem:**
  1. `SettingsPage` key actions (`handleValidateSaved`, `handleToggleEnabled`, `handlePriorityChange`, `handleDeleteKey`, `handleReplaceSubmit`, `handlePreferenceUpdate`) have `try { ... } finally { ... }` with no `catch` block, swallowing errors with zero UI feedback.
  2. Deleting API keys, gallery/studio images, or conversations happens immediately on single click without confirmation.
  3. `Sidebar.tsx` conversation items render `<div onClick>` with nested hover-only (`opacity-0 group-hover`) Rename/Delete buttons, breaking keyboard Tab access and touch-device discoverability.
- **Why it matters:** Single accidental click deletes conversations, uploaded assets, or saved vault keys permanently; keyboard-only users cannot access history items or action buttons cleanly.
- **Recommended correction:** Add `catch` handlers surfacing `formBanner` errors on every Settings mutation; add non-intrusive inline confirmation controls (`Confirm Delete?` / two-click or accessible confirm state) for keys, images, and conversations; convert `Sidebar` items to semantic focusable controls with `focus-within:opacity-100`.
- **Verification method:** Browser QA verifying keyboard navigation, delete confirmation flow, and Settings error feedback.

---

### LOW

#### AUD-12 — Test suite coverage gaps & missing GitHub Actions CI pipeline
- **File path:** `backend/tests/`, repository root `.github/` (missing)
- **Problem:** No `.github/workflows/ci.yml` runs `pytest` and `tsc -b && vite build` automatically on pushes/PRs. Existing tests cover core flows well (`11` tests), but omit SSE streaming failover + cancellation, storage containment enforcement, SSRF userinfo rejection, duplicate fingerprint on `PATCH`, auth route rate limiting, disabled-key `valid_keys` count, and HF fine-grained scope rejection.
- **Why it matters:** Regressions can slip in unnoticed across commits without CI and targeted regression tests.
- **Recommended correction:** Add `.github/workflows/ci.yml` running backend `pytest` + frontend `npm ci && npm run build` on `push`/`pull_request`, plus unit/integration regression tests for all fixed issues.
- **Verification method:** Local `pytest -v` + `npm run build` + GitHub Actions workflow validation.

#### AUD-13 — `database.py` creates an eager module-level engine even when tests/apps pass custom `Settings`
- **File path:** `backend/app/database.py` (line 48), `backend/app/main.py` (lines 81–105)
- **Problem:** Importing `app.database` eagerly instantiates a default `engine, AsyncSessionLocal = create_engine_and_session()`, even though `create_app(custom_settings)` creates its own engine and overrides `get_db`.
- **Why it matters:** Minor unused connection object in test runs (and ties `get_db` fallback to import-time default storage path).
- **Recommended correction:** Keep lazy initialization / cleanly dispose only as needed, or bind `app.state.engine` cleanly without breaking any direct imports.
- **Verification method:** Full pytest suite + Uvicorn boot check.

#### AUD-14 — Prompt-level voice button availability feedback and Capability Test consent clarity
- **File path:** `frontend/src/pages/CapabilityTestPage.tsx` (lines 53, 175)
- **Problem:** `CapabilityTestPage` uploads a test reference image with `consent_acknowledged: true` without an explicit confirmation checkbox alongside the upload control.
- **Why it matters:** Consistency across every image upload path ensures users explicitly confirm photo processing rights before any upload executes.
- **Recommended correction:** Add explicit photo consent checkbox beside test photo upload in `CapabilityTestPage.tsx`.
- **Verification method:** Browser QA checking photo upload guard in Capability Test Lab.

#### AUD-15 — No explicit `LICENSE` file in repository (requires owner selection)
- **File path:** Repository root
- **Problem:** Repository does not yet specify an open-source license (`MIT`, `Apache-2.0`, etc.).
- **Why it matters:** Interviewers and contributors look for clear licensing terms, though per Rule 10, an AI agent must not unilaterally choose legal licensing terms.
- **Recommended correction:** Confirm preferred license (e.g., MIT vs. Apache-2.0) with the repository owner before adding `LICENSE`.
- **Verification method:** User confirmation + presence check.

#### AUD-16 — Architecture, security, API reference, demo, and interview docs missing
- **File path:** `docs/`
- **Problem:** Only `docs/screenshots/` exists; dedicated engineering documentation (`ARCHITECTURE.md`, `SECURITY.md`, `API_REFERENCE.md`, `DEMO_SCRIPT.md`, `INTERVIEW_PREPARATION.md`, `FINAL_ENGINEERING_REPORT.md`) is not yet present.
- **Why it matters:** Technical interviewers evaluate clarity of system design, security threat modeling, and operational documentation directly in the repo.
- **Recommended correction:** Create accurate, code-verified docs plus Mermaid diagrams grounded strictly in verified implementation details.
- **Verification method:** Cross-check every endpoint, table, file path, and metric in docs against actual repository files.

---

## Audit Verification Checklist Summary

| Category | Status Before Fixes | Action Phase |
|---|---|---|
| Vault Encryption & Redaction | Solid core; concurrency cache gap (`AUD-01`) | Phase 3 |
| Auth & Public Deployment Guard | Guard works; missing login rate limit & proxy HTTPS check (`AUD-02`) | Phase 3 |
| Provider Discovery & Honesty | Gemini paginated live; HF hardcoded `live_available=True` (`AUD-03`) | Phase 2 |
| SDK Cleanup & SSRF / Path Containment | Client close gaps & storage containment needed (`AUD-04`, `AUD-05`) | Phase 2 / 3 |
| Multi-Key Failover & Usage Metrics | Disabled count bug & SSE sibling propagation gap (`AUD-06`, `AUD-07`) | Phase 4 |
| Frontend Error Handling & A11y | Needs SSE fix, retry state, confirmations, keyboard focus (`AUD-09`–`AUD-11`) | Phase 5 |
| Tests & CI | 11 passing; add regression suite + GitHub Actions CI (`AUD-12`) | Phase 6 |
