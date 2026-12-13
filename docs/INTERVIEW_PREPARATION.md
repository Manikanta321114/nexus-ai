# NEXUS AI — Technical Interview Preparation Guide

This guide prepares you to present and defend NEXUS AI in senior/full-stack software engineering interviews. Every explanation, metric, file reference, and answer maps directly to the actual implemented codebase.

---

## 1. Pitch Summaries

### 60-Second Project Introduction
> "NEXUS AI is a full-stack multi-model AI workspace I built with React, TypeScript, Tailwind CSS, FastAPI, and SQLite. It unifies text chat, streaming responses, code assistance, and schema-driven image generation/editing across Google Gemini, OpenAI, Hugging Face Inference Providers, and OpenAI-compatible HTTPS endpoints through a modular plugin architecture. Because API keys represent real financial risk, raw keys never touch SQLite, `localStorage`, or frontend responses—they live exclusively in a Fernet-encrypted backend vault sealed with Windows DPAPI or an environment master key. On top of that, I built a priority-based multi-key failover manager that validates keys live against official endpoints, respects `Retry-After` cooldowns, detects shared account-level quota exhaustion, avoids duplicate paid image retries on uncertain timeouts, and separates provider-reported tokens from local cost estimates."

### 3-Minute Project Explanation
> "NEXUS AI solves three practical problems developers hit when building multi-provider AI tools: capability mismatch, secret leakage, and quota/failover brittleness.
>
> **Architecture:** A code-split React/Vite SPA talks to an async FastAPI backend backed by SQLite in WAL mode (9 normalized tables). Heavy secondary tabs lazy-load so the app runs comfortably on a Windows 11 laptop with 8 GB RAM and no local GPU.
>
> **Modular Provider Plugins:** Every provider (`GeminiProviderAdapter`, `OpenAIProviderAdapter`, `HuggingFaceProviderAdapter`, `CompatibleProviderAdapter`) implements a single `BaseProviderAdapter` contract registered in `ProviderRegistry`. Adding or removing a provider requires zero frontend UI changes—the UI dynamically renders provider descriptors, billing summaries, and each image model's `ImageParameterSchema` (so a Gemini Nano Banana model never shows an unsupported `negative_prompt` field, and FLUX.1 text-to-image never enables photo editing).
>
> **Security & Key Management:** Keys configured via the UI or `.env` are fingerprinted with HMAC-SHA256 for duplicate checks and stored encrypted via Fernet in `backend/storage/.secrets.vault`, while non-secret status/counters sit in SQLite (`provider_api_keys`). Master keys use Windows DPAPI (`CryptProtectData`) locally or `NEXUS_MASTER_KEY` on servers, and a deployment guard refuses to start on non-loopback hosts unless `NEXUS_AUTH_MODE=password_auth` (`scrypt` + signed `HttpOnly` cookie) is enabled. Uploads require explicit consent, validate magic bytes and 40MP pixel limits via Pillow, strip EXIF/GPS metadata, and enforce storage path containment on serving and deletion.
>
> **Failover & Transparency:** `execute_with_failover` tries enabled, validated keys in priority order. It honors `Retry-After` headers, propagates `account_level_exhaustion` across keys sharing an `account_group` (like OpenAI organizations), and refuses to retry `is_image_dispatch=True` requests after uncertain timeouts to avoid double-billing. Finally, it clearly separates official `provider_reported` token usage from local estimates and distinguishes rate-limited Free Tier models from paid/credits-only tiers."

---

## 2. Core System Explanations

- **Architecture:** Single-process async Uvicorn/FastAPI ASGI backend + code-split React/Vite SPA (`ChatPage` eager, secondary pages `React.lazy`). All AI inference runs over cloud HTTP APIs via closed async clients (`google-genai` `.aio.aclose()`, `AsyncOpenAI.close()`, `AsyncInferenceClient.close()`).
- **Database Design (`backend/app/models/entities.py`):** 9 tables (`users`, `conversations`, `messages`, `providers`, `provider_api_keys`, `uploaded_images`, `generated_images`, `user_settings`, `api_usage_events`) in SQLite WAL mode (`PRAGMA foreign_keys=ON`, `cache_size=-8000`). No raw secrets in any column.
- **Security Model:** Three orthogonal barriers for secrets (Fernet + DPAPI/.env master key, `masked_key` serialization only, `SecretRedactingFilter` on loggers/exceptions), fail-closed public bind guard, `scrypt` password hashing + HMAC-SHA256 `HttpOnly` cookies, rate-limited auth/chat/image routes, SSRF URL & redirect blocking on custom endpoints/downloads, and storage containment checks on file reads/deletes.
- **Provider Abstraction:** `BaseProviderAdapter` defines `descriptor()`, `catalog_models()`, `check_key_format()`, `validate_key()`, `chat_complete()`, `chat_stream()`, `generate_image()`, `edit_image()`. `ProviderRegistry` serves normalized capabilities so UI logic stays completely provider-agnostic.
- **API Key Failover (`backend/app/services/key_manager.py`):** Filters `is_enabled=True` & `status="valid"` (auto-resetting elapsed `cooldown_until`), orders by `(priority, local_error_count, created_at)`, caps retries (`MAX_FAILOVER_ATTEMPTS=3`), skips disabled keys, detects same-org quota exhaustion, and prompts `ADD_NEW_API_KEY` modal hot-reload without restarting.
- **Streaming Architecture (`POST /api/chat/stream` + `api/client.ts`):** Uses FastAPI `StreamingResponse` emitting structured SSE events (`job`, `routing`, `confirm_paid_image`, `token`, `image`, `usage`, `error`, `done`). Cancellation fires `POST /api/jobs/{job_id}/cancel` (setting an `asyncio.Event` in `job_registry`) plus `AbortController` on fetch.
- **Image Generation Workflow:** Explicit consent upload -> size/magic-byte check -> Pillow re-encode & EXIF strip -> `384×384` WebP thumbnail -> schema validation (`validate_image_request_against_schema`) -> pre-flight cost estimate -> paid confirmation check (`402` or UI modal) -> single non-duplicating provider dispatch -> disk persistence inside `storage/` -> SQL `UNION ALL` gallery pagination.

---

## 3. Key Engineering Trade-Offs

1. **SQLite WAL + `.secrets.vault` vs. PostgreSQL + External KMS:** Chose SQLite WAL + Fernet/DPAPI for zero-infrastructure installation and minimal RAM footprint on a single-user 8 GB Windows laptop, accepting single-writer concurrency and local storage coupling until multi-user SaaS scaling demands Postgres + AWS KMS / HashiCorp Vault.
2. **Modular Provider Adapters + Verified Schema Catalog vs. Unvalidated Passthrough:** Rather than letting users type arbitrary parameters per model and hitting opaque 400 errors, catalog descriptors + live model discovery verify supported methods and parameter schemas upfront, paired with explicit provenance metadata.
3. **In-Memory Job Registry & Sliding-Window Rate Limiter vs. Redis:** Zero external broker overhead locally on Windows, trading off cross-worker shared state (explicitly suited for single-worker Uvicorn; Redis or proxy-level limits recommended when scaling horizontally).
4. **Refusing Auto-Retry on Uncertain Image Timeouts (`uncertain_after_dispatch=True`):** Prioritizes financial safety over automatic recovery—never re-dispatches an image generation job to a backup key after a post-request network timeout because upstream billing may already have succeeded.
5. **Dual Telemetry Model (`provider_reported` vs. `local_estimate`):** Never guesses missing billing balances; splits official token counts from local USD estimates and points users directly to provider billing consoles.

---

## 4. 25 Technical Interview Questions & Grounded Answers

1. **Why did you store secrets in `.secrets.vault` instead of encrypting columns directly in SQLite?**
   Separating `.secrets.vault` isolates raw credentials from database backups, accidental SQL dumps, or analytics queries. Even if `nexus.db` is copied or inspected (`test_multi_key_lifecycle_and_zero_secret_leak` runs `conn.iterdump()`), zero plaintext or even encrypted ciphertext blobs sit in SQLite tables.

2. **How is the Fernet encryption master key protected?**
   On Windows 11 without `NEXUS_MASTER_KEY`, it generates a 32-byte URL-safe base64 Fernet key and seals it via `crypt32.dll` `CryptProtectData` (Windows DPAPI) bound to the current user (`backend/storage/.master.dpapi`). In containers/Linux or production deploys, `NEXUS_MASTER_KEY` supplies the key via environment secrets (with a `0600` file fallback on non-Windows local runs).

3. **How did you fix vault concurrency when FastAPI serves multiple async requests?**
   Earlier, `get_vault(app_settings)` created a fresh `EncryptedKeyVault` whenever `app_settings` was passed, giving each request a separate `RLock` and re-running DPAPI decryption. Caching vault instances by `(resolved_storage_dir, master_key_hash)` inside `vault.py` guarantees one shared lock, atomic `.tmp -> .replace()` writes, and single DPAPI unwrap per process.

4. **How do you detect duplicate keys without storing plaintext in SQLite?**
   `EncryptedKeyVault.fingerprint()` computes a keyed `HMAC-SHA256` digest of the stripped key using `_master_key` as the HMAC key, stored in `key_fingerprint` and checked on both `POST /api/keys` and `PATCH /api/keys/{id}` (excluding `key_row.id != existing.id` on replacement).

5. **Why does NEXUS AI fail startup when `NEXUS_HOST=0.0.0.0` in `local_dev` mode?**
   `enforce_deployment_auth_guard` blocks binding beyond loopback (`127.0.0.1`, `localhost`, `::1`) unless `NEXUS_AUTH_MODE=password_auth` is enabled, preventing accidental unauthenticated LAN/internet exposure of user vaults and cloud spend.

6. **How is authentication implemented when deployed beyond localhost?**
   `POST /api/auth/setup` hashes passwords with random 16-byte salts via `hashlib.scrypt(n=16384, r=8, p=1, dklen=32)`, verified via `hmac.compare_digest`. Sessions use HMAC-SHA256 signed tokens stored in `HttpOnly`, `SameSite=Lax` cookies whose `Secure` flag honors `X-Forwarded-Proto: https` or `NEXUS_COOKIE_SECURE`, protected by brute-force rate limits (`/setup`: 6/min, `/login`: 10/min).

7. **How do you prevent secret leaks in logs or SDK error tracebacks?**
   `install_log_redaction()` attaches `SecretRedactingFilter` to root, `uvicorn`, `httpx`, and `nexus` loggers, replacing regex matches (`AIza...`, `AQ....`, `sk-...`, `hf_...`, `Bearer ...`, `x-goog-api-key`) with `[REDACTED_SECRET]`, and every provider error message passes through `redact_secrets()` before hitting DB or HTTP responses.

8. **How do you prevent SSRF on OpenAI-compatible custom providers?**
   `validate_external_base_url` requires HTTPS (unless `NEXUS_ALLOW_PRIVATE_COMPAT_URLS=true`), rejects URL userinfo (`user:pass@host`), resolves hostnames via `socket.getaddrinfo`, rejects private/loopback/link-local (`169.254.0.0/16` metadata)/multicast/reserved/IPv4-mapped IPv6 addresses, and outbound `httpx` clients disable HTTP redirects (`follow_redirects=False`).

9. **What happens if a database record has a tampered file path?**
   `serve_image_file`, `download_generated_image`, `delete_image_item`, `_load_reference_uploads`, and chat image loading all validate `ensure_path_within_storage(path, active_storage_dir)` using `Path.resolve().is_relative_to(...)`, returning HTTP `403` before opening or deleting anything outside the storage root.

10. **How do you validate uploaded reference photos for security and privacy?**
    `save_sanitized_upload` streams chunks up to `NEXUS_MAX_UPLOAD_MB` (`413` on overflow), checks extension allowlist, runs a Pillow `verify()` pass checking magic/format bytes (`PNG`/`JPEG`/`WEBP`) under a 40MP `MAX_IMAGE_PIXELS` cap, requires explicit `consent_acknowledged=true`, applies `exif_transpose()`, re-encodes fresh pixel buffers (stripping EXIF/GPS metadata), and creates a `384×384` WebP gallery thumbnail.

11. **Why keep SQLite in WAL mode instead of default rollback journal?**
    `PRAGMA journal_mode=WAL` lets readers (gallery thumbnails, `/api/usage`, conversation loading) proceed concurrently without blocking writers (streaming completion writes, key status updates), paired with `cache_size=-8000` (~8 MB) to stay friendly to 8 GB RAM laptops.

12. **How does live key validation differ from regex validation?**
    `check_key_format` only rejects blatantly malformed/whitespace strings; `validate_key` contacts official provider endpoints (`generativelanguage.googleapis.com/v1beta/models`, `api.openai.com/v1/models`, `huggingface.co/api/whoami-v2`, `{base_url}/models`), inspects accessible models/scopes (`inference.serverless.write` for HF fine-grained tokens), and stores exact statuses (`valid`, `invalid`, `quota_exhausted`, `rate_limited`, `permission_denied`, `provider_unavailable`).

13. **Why did you paginate Gemini's `/v1beta/models` endpoint during key validation?**
    Unpaginated requests or default small page limits truncate Google's ~70-model catalog, hiding newer Gemini 4 and Nano Banana models from `accessible_models`. Paginating with `pageSize=100` + `nextPageToken` discovers all models and captures `supportedGenerationMethods` per model.

14. **How do you ensure `live_available` is honest on the Explore Models page?**
    After discovering `live_available` bug `AUD-03` where Hugging Face previously defaulted to `True`, validation now probes Hub warm inference endpoints concurrently (`asyncio.gather` with cached fallback) and `/api/models` sets `live_available = m.id in p_live` (plus `"generateContent" in methods` for Gemini models)—never assuming availability without live evidence.

15. **How does priority-based failover work inside `execute_with_failover`?**
    It expires elapsed `cooldown_until` windows, filters enabled `valid` keys eligible for the target `model_id`, sorts by `(priority, local_error_count, created_at)`, executes up to `MAX_FAILOVER_ATTEMPTS=3`, records latency and errors, honors `Retry-After` cooldowns, fails over on eligible errors (`401`, `402`, `429`), and returns HTTP `429` with `action: "ADD_NEW_API_KEY"` when all keys fail.

16. **How does NEXUS AI handle multiple keys belonging to the same organization/account?**
    Adapters extract shared identity hints into `account_group` (`openai-organization` header on OpenAI, Hub username `hf_user:<name>` on Hugging Face). When a request fails with `account_level_exhaustion=True` and `quota_exhausted`, `propagate_account_level_exhaustion` marks sibling keys in that `account_group` exhausted immediately—both in sync and SSE streaming paths—and discloses that adding keys from the same account does not add quota.

17. **Why won't `execute_with_failover` retry an image generation timeout on Key 2?**
    Once `adapter.generate_image` or `edit_image` dispatches over HTTP, an upstream provider may still process and bill that image before the client times out. Setting `uncertain_after_dispatch=True` and checking `if is_image_dispatch and exc.uncertain_after_dispatch: raise exc` prevents double-billing a second key.

18. **How does smart intent routing decide between chat, coding, and image modes without overspending?**
    In `auto` mode, regex rules detect image-editing instructions (with attached image), image-generation prompts, or coding prompts. Crucially, whenever routing lands on a non-free image model and `warn_before_paid_generation` is enabled without `confirm_paid=true`, `/api/chat` and `/api/chat/stream` halt and return a confirmation prompt rather than silently calling a paid image API.

19. **How does SSE cancellation work across frontend and backend?**
    `chat_stream` registers an `asyncio.Event` under `job_id` in `job_registry` and emits `event: job`. Clicking Stop sends `POST /api/jobs/{job_id}/cancel` and aborts the browser `fetch` via `AbortController`. The generator checks both `cancel_event.is_set()` and `await request.is_disconnected()`, saving partial output with `status="cancelled"` instead of discarding work silently.

20. **How did you fix the SSE parser edge case in `frontend/src/api/client.ts`?**
    Replaced `line.slice(5).trim()` + single-line `dataStr` concatenation with proper `\r\n` normalization, optional single-space stripping after `data:`, `\n`-joined multi-line `data:` buffers, tail flushing at stream EOF, and `try/catch` around `JSON.parse` so malformed tail chunks surface a clean `STREAM_PARSE_ERROR`.

21. **How does NEXUS AI prevent rendering unsupported parameters in Image Studio?**
    Each `ModelDescriptor` carries an `ImageParameterSchema` (`supports_negative_prompt`, `aspect_ratios`, `resolutions`, `sizes`, `qualities`, `thinking_levels`, `backgrounds`, `max_num_images`, `max_reference_images`, `supports_image_edit`). `ImageStudioPage` renders controls strictly from this schema—and backend `validate_image_request_against_schema` enforces the exact same contract cleanly on API requests.

22. **How do you keep gallery queries lightweight as images grow?**
    Every uploaded and generated image gets a `384×384` WebP thumbnail loaded via `loading="lazy"`, and `GET /api/images/gallery?kind=all` uses a SQL `UNION ALL` across `(id, kind, created_at)` sorted and paginated in SQLite before hydrating only the exact page of rows.

23. **Why did you add `aclose()` / `close()` to Gemini and Hugging Face adapters?**
    Creating `genai.Client` or `AsyncInferenceClient` per request without closing their underlying `aio`/HTTP pools leaks sockets and file descriptors under load. Wrapping SDK calls in `finally: await client.aio.aclose()` / `await client.close()` prevents resource leaks on long-running sessions.

24. **How are free-tier vs. paid models distinguished honestly across providers?**
    `BillingTier` distinguishes `free_tier_available` (select Gemini Flash/Hydrogen chat models), `paid_only` (OpenAI chat/image, Gemini Pro/Carbon/Neon/Nano Banana), `credits_required` (Hugging Face Inference Providers—always HTTP 402 on unfunded free accounts), and `custom` (endpoint-dependent, never assumed free).

25. **Why is `pytest` fast and deterministic without burning live API credits?**
    `tests/conftest.py` builds an isolated temporary SQLite DB, temporary vault directory, fresh random Fernet key, and `create_app(isolated_settings)` per test, mocking adapter inference boundaries (`patch.object`) for failover/SSE scenarios while still testing live HTTP invalid-key rejection (`test_format_and_live_invalid_key_detection`) against Google's real endpoint.

---

## 5. 10 Difficult Follow-Up Questions

1. **Q: Couldn't a multi-worker Gunicorn/Uvicorn deployment break your in-memory `SlidingWindowRateLimiter` and `job_registry`?**
   *A:* Yes. With `--workers > 1`, each worker has its own memory space, so rate-limit buckets, `_HF_WARM_CACHE`, and `job_registry` would split per worker (and SSE cancellation could hit a different worker than the stream). On a local 8 GB laptop, single-worker async FastAPI avoids RAM duplication. To scale horizontally, I would replace `SlidingWindowRateLimiter` and `job_registry` with Redis (`INCR` + `PEXPIRE` Lua script, Redis Pub/Sub for job cancellation) and switch SQLite to PostgreSQL.

2. **Q: How does `validate_external_base_url` defend against DNS rebinding?**
   *A:* `validate_external_base_url` resolves DNS at validation/request time and disables redirects (`follow_redirects=False`), blocking static internal targets and redirect pivots. However, a malicious DNS server with TTL=0 could return a public IP during check and `127.0.0.1` microseconds later during TCP connect (classic TOCTOU). Complete mitigation requires pinning the validated IP inside a custom `httpx.AsyncHTTPTransport` resolver / SNI override or running outbound egress through a restricted egress proxy.

3. **Q: What happens if a Gemini project has multiple `AQ.` keys from the same Google Cloud billing project?**
   *A:* Currently OpenAI exposes `openai-organization` headers and Hugging Face exposes username in `/api/whoami-v2`, allowing automatic `account_group` linking. Google's `/v1beta/models` endpoint does **not** return a project ID or quota tier header, so two separate keys from one Google Cloud project cannot be deterministically grouped by header inspection—which is why the UI explicitly warns users in `AddKeyModal` and Usage Dashboard that keys from the same project/account may share quotas.

4. **Q: If a client disconnects or cancels `POST /api/chat/stream` mid-request, can you cancel the upstream cloud inference token billing?**
   *A:* Closing the SDK async iterator or socket stops reading tokens immediately and aborts SSE delivery in Python (`cancel_event.is_set()`), which stops further client streaming and typically aborts upstream streaming on HTTP/2 connection close, though exact billing cutoff behavior varies by upstream provider once inference begins.

5. **Q: Is Pillow EXIF stripping (`img.save(...)`) sufficient to remove all hidden payloads from uploaded images?**
   *A:* Because NEXUS AI re-decodes raw pixel rasters in pass 2 (`img.convert("RGBA"|"RGB")` + saving into a clean new byte buffer), trailing bytes, polyglot scripts appended after JPEG `EOI`, and EXIF/APP markers are discarded cleanly. One caveat is **ICC color profiles** / PNG text chunks (`pnginfo` is not forwarded—safe) and visual privacy (blurring faces/text isn't automatic unless implemented; UI clearly informs users before upload).

6. **Q: Why does `ChatPage` attach reference images via an upload ID instead of base64 in JSON?**
   *A:* Uploading once via `POST /api/images/upload` streams multipart bytes up to `NEXUS_MAX_UPLOAD_MB`, sanitizes/strips EXIF once, generates a lightweight `384×384` thumbnail for UI display, and keeps SQLite message records small (just a 36-char UUID rather than megabytes of base64 in every `messages` row).

7. **Q: How do you guarantee `UsageDashboard` never conflates local guesses with actual provider bills?**
   *A:* Every `ApiUsageEvent` stores a literal `usage_source` column (`"provider_reported"` vs `"local_estimate"`). `build_usage_dashboard` runs a `GROUP BY usage_source` aggregation returning separate `provider_reported` and `local_estimate` objects, plus `official_quota_info` verbatim from headers/whoami checks, with a clear UI disclaimer that official billing consoles remain authoritative.

8. **Q: Why doesn't SQLite `create_app` use Alembic migrations yet?**
   *A:* Currently `Base.metadata.create_all` runs during lifespan startup (`main.py`), which is ideal for clean first-run greenfield installs. For production schema upgrades without losing user history/image records, introducing Alembic (`alembic revision --autogenerate`) would be the next step before shipping breaking column changes.

9. **Q: Why does `password_auth` use `SameSite=Lax` cookies instead of `localStorage` JWTs?**
   *A:* Storing session JWTs in `localStorage` exposes them cleanly to any XSS script. An `HttpOnly`, `SameSite=Lax` cookie keeps session credentials unreachable from JavaScript while `SameSite=Lax` + strict CORS allowlisting blocks cross-origin state-mutating POSTs without breaking standard link navigation.

10. **Q: Why use `React.lazy` on Image Studio and Settings when Vite bundles everything quickly anyway?**
    *A:* `ChatPage` is the primary workspace, whereas syntax-highlighting libraries (`highlight.js`) and all settings/studio/test-lab UI components add bundle weight and DOM parsing overhead on startup. Code-splitting lets initial chat boot faster and stay lighter on low-power laptops.

---

## 6. Five Real Limitations & Honest Explanations

1. **Single-Workspace Identity (`DEFAULT_USER_ID`):** Even with `NEXUS_AUTH_MODE=password_auth`, NEXUS AI authenticates one workspace admin rather than isolated multi-tenant teams/users. *(Honest answer: "Scoped as a single-owner studio; multi-tenancy simply requires scoping `users` registration + per-user RBAC since all domain tables already carry a `user_id` foreign key.")*
2. **In-Memory Rate Limiter & Job Cancellation Registry:** Requires single-worker Uvicorn (`--workers 1`) locally; horizontal multi-process scaling needs Redis.
3. **DNS Rebinding TOCTOU Window on Custom Base URLs:** DNS is validated right before creating the client and redirects are disabled, which blocks standard SSRF and redirects, though zero-TTL DNS rebinding requires socket-level IP pinning in production proxies.
4. **Provider Billing Balances & Free-Tier Detection:** Neither Google Gemini's REST API nor OpenAI's `/v1/models` exposes remaining dollar credit balance programmatically, and Gemini's `/v1beta/models` lists both Free-eligible and Paid-only IDs together—so NEXUS AI combines documented catalog billing tiers with explicit pre-flight confirmation rather than pretending to know exact account balances.
5. **Client-Side Local-Only Voice Input:** The Chat composer's microphone button relies on the browser's Web Speech API (`SpeechRecognition`/`webkitSpeechRecognition`) cleanly marked `"Voice N/A"` when unsupported (e.g., Electron/Chromium environments without speech service entitlements), rather than hosting a heavy local Whisper model on an 8 GB RAM CPU laptop.
