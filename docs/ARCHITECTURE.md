# NEXUS AI — System Architecture

NEXUS AI is structured as a modular full-stack architecture optimized for responsiveness, strict secret isolation, honest capability discovery, and low memory overhead on consumer hardware (tested on Windows 11 with 8 GB RAM and AMD Ryzen 3 5300U—zero local GPU or model weights loaded in RAM).

---

## High-Level Architecture Diagram

```mermaid
flowchart LR
    UI["React + Vite + TypeScript UI\n(Chat, Image Studio, Gallery, Explore, Lab, Settings)"]
    API["FastAPI Backend (Uvicorn ASGI)\nCORSMiddleware + Auth + Sliding-Window Rate Limiter"]

    subgraph Services["Authentication & Domain Services"]
        AUTH["Auth Guard\n(local_dev | scrypt + HMAC Cookie)"]
        ROUTER["Intent Router\n(normal_chat | coding | image_gen | image_edit)"]
        KM["Key Manager & Failover Engine\n(Priority Pool, Cooldowns, Account Group)"]
        IMG["Image Service & Schema Guard\n(Cost Estimate, Pillow EXIF Strip, 384px WebP)"]
        USAGE["Usage & Storage Telemetry\n(Provider-Reported vs Local Estimates)"]
    end

    subgraph Storage["Persistence & Secret Isolation"]
        DB[("SQLite WAL Database\n(nexus.db — 9 Tables, 0 Raw Secrets)")]
        VAULT[("Encrypted Fernet Vault\n(.secrets.vault + Windows DPAPI .master.dpapi)")]
        FILES["Local Image Storage\n(uploads/ | generated/ | thumbs/)"]
    end

    subgraph Adapters["Modular Provider Adapter Plugins (BaseProviderAdapter)"]
        GEM["GeminiProviderAdapter\n(google-genai SDK + REST v1beta)"]
        OAI["OpenAIProviderAdapter\n(openai SDK + v1/models)"]
        HF["HuggingFaceProviderAdapter\n(AsyncInferenceClient + Hub API)"]
        COMPAT["CompatibleProviderAdapter\n(SSRF-Guarded OpenAI-Compatible)"]
    end

    subgraph External["External Cloud AI Providers"]
        EXT_GEM["Google Gemini API"]
        EXT_OAI["OpenAI API"]
        EXT_HF["HF Inference Providers"]
        EXT_CUST["OpenRouter / Groq / Custom HTTPS"]
    end

    UI -->|"HTTPS/REST + SSE Stream\n(/api/*, cookies)"| API
    API --> AUTH
    AUTH --> ROUTER
    AUTH --> KM
    AUTH --> IMG
    AUTH --> USAGE

    ROUTER --> KM
    IMG --> KM
    KM --> VAULT
    KM --> DB
    IMG --> FILES
    IMG --> DB
    USAGE --> DB

    KM --> Adapters
    GEM --> EXT_GEM
    OAI --> EXT_OAI
    HF --> EXT_HF
    COMPAT --> EXT_CUST
```

---

## Layer Breakdown

### 1. Frontend Presentation Layer (`frontend/src/`)
- **Code-Split SPA (`App.tsx` + `vite.config.ts`):** `ChatPage` loads eagerly; secondary feature pages (`ImageStudioPage`, `GalleryPage`, `ExploreModelsPage`, `CapabilityTestPage`, `SettingsPage`) are `React.lazy`-loaded with dedicated vendor chunks (`react_vendor`, `markdown_vendor`, `icons_vendor`) to minimize initial bundle size and browser RAM.
- **Zero-Secret Design:** API keys are submitted over JSON once into the backend vault (`POST /api/keys`) and thereafter rendered strictly as masked identifiers (`masked_key`, e.g., `AQ.A...XXXX`). Never stored in `localStorage`, `sessionStorage`, or frontend bundle state.
- **Resilient Boot & SSE Client (`api/client.ts`):** Handles boot retries cleanly on backend unavailability, normalizes `\r\n` and multiline `data:` SSE frames, exposes request cancellation via `AbortController` + `POST /api/jobs/{job_id}/cancel`, and propagates structured `ADD_NEW_API_KEY` / `PAID_CONFIRMATION_REQUIRED` prompts cleanly across both streaming and sync chat modes.

### 2. Backend API Layer (`backend/app/routers/`)
- **`health.py`:** `GET /api/health` verifies database connectivity (`SELECT 1`), auth deployment mode, master-key protection mode, and active storage directory readiness.
- **`auth.py`:** `/api/auth/{status,setup,login,logout}` handles `local_dev` loopback sessions vs. `password_auth` deployments with brute-force sliding-window rate limiting and TLS reverse-proxy (`X-Forwarded-Proto`) cookie awareness.
- **`providers.py`:** Exposes provider descriptors (`GET /api/providers`), live-verified model catalogs (`GET /api/models`), candidate key validation (`POST /api/keys/validate`), key CRUD/revalidation (`GET/POST/PATCH/DELETE /api/keys*`), and usage telemetry (`GET /api/usage`).
- **`chat.py`:** Manages conversation threads (`/api/conversations*`), intelligent routing (`POST /api/chat`), progressive SSE token streaming (`POST /api/chat/stream`), and cancellation (`POST /api/jobs/{job_id}/cancel`).
- **`images.py`:** Manages style presets (`GET /api/images/styles`), cost estimates (`POST /api/images/estimate-cost`), sanitized uploads (`POST /api/images/upload`), generation (`POST /api/images/generate`), reference editing (`POST /api/images/edit`), lazy-paginated gallery queries (`GET /api/images/gallery` via SQL `UNION ALL`), path-contained file serving/downloads/deletion, and live capability verification (`POST /api/capability-test/run`).
- **`settings.py`:** Persists user preferences (`GET/PUT /api/settings`) and reports storage byte footprint (`GET /api/storage`).

### 3. Domain Services Layer (`backend/app/services/`)
- **Intent Router (`intent_router.py`):** Respects explicit mode overrides (`chat`, `code`, `image_generate`, `image_edit`) and uses regex heuristics under `auto` mode. Image generation/editing intents require explicit paid confirmation when targeting non-free models rather than calling paid endpoints silently.
- **Key Manager & Failover Engine (`key_manager.py`):**
  - Orders keys deterministically by `(priority ASC, local_error_count ASC, created_at ASC)`.
  - Enforces bounded attempts (`MAX_FAILOVER_ATTEMPTS = 3`), cooldown windows from `Retry-After` headers, and shared organization/account quota propagation (`account_group`).
  - Never duplicates `is_image_dispatch=True` calls when an upstream timeout leaves billing/execution uncertain (`uncertain_after_dispatch=True`).
- **Image Service (`image_service.py`):** Validates every generation/editing parameter against the selected model's `ImageParameterSchema` before calling external APIs, verifies upload paths stay inside `active_storage_dir`, computes documented cost estimates, and generates `384×384` WebP gallery thumbnails.
- **Usage Service (`usage_service.py`):** Aggregates `ApiUsageEvent` telemetry separated by `usage_source` (`provider_reported` vs `local_estimate`) and counts only enabled keys in active `valid_keys` readiness totals.

### 4. Database Schema (`backend/app/models/entities.py` & `database.py`)
SQLite runs in **WAL mode** (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA cache_size=-8000;`) across 9 normalized ORM tables:
1. `users` — workspace or authenticated admin identity (`scrypt` password hashes only).
2. `conversations` — thread metadata and last active provider/model.
3. `messages` — message history, intent classification, attached/generated image links, errors, and token metadata.
4. `providers` — cached connection summaries and capability metadata per provider plugin.
5. `provider_api_keys` — non-secret key metadata (`masked_key`, HMAC-SHA256 `key_fingerprint`, `account_group`, `priority`, `status`, `cooldown_until`, `accessible_models_json`, `official_quota_info_json`, local counters). **Zero raw keys.**
6. `uploaded_images` — upload dimensions, SHA-256 hash, EXIF-strip verification, and consent record.
7. `generated_images` — prompt, negative prompt, schema settings, paths, mime type, dimensions, cost estimate, and metadata.
8. `user_settings` — theme, default chat/image models, streaming toggle, smart routing toggle, paid confirmation flag.
9. `api_usage_events` — immutable request audit log recording latency, retries, cancellation, status, and `usage_source`.

### 5. SSE Streaming Lifecycle (`POST /api/chat/stream`)
1. FastAPI authenticates the caller, checks sliding-window rate limit, loads recent history (up to 20 completed messages + any storage-verified reference image), and resolves intent.
2. Backend registers a cancellation `asyncio.Event` (`job_registry`) and emits `event: job` (`{job_id, conversation_id}`) followed by `event: routing`.
3. If smart routing triggers a paid image action without `confirm_paid=true`, the stream emits `event: confirm_paid_image` + `event: done` without incurring spend.
4. Otherwise, `chat_stream` iterates up to 3 eligible validated keys; if an error occurs *before* emitting tokens and `failover_eligible=True`, it records key status/cooldown (plus `account_group` propagation if account-wide quota depleted) and fails over transparently.
5. Tokens stream live via `event: token`; client aborts (`request.is_disconnected()` or `POST /api/jobs/{job_id}/cancel`) stop generation gracefully, save partial/cancelled output cleanly, and emit `event: usage` and `event: done`.

### 6. Image Generation & Editing Data Flow
1. *(Edit/Reference mode)* User checks explicit privacy consent and uploads an image (`POST /api/images/upload`). Magic bytes, extension, Pillow `verify()`, 40MP ceiling, EXIF/GPS stripping, re-encoding, and `384×384` thumbnail creation execute before saving.
2. Frontend calls `POST /api/images/estimate-cost` as parameters change and opens `PaidWarningModal` if `warn_before_paid_generation` is enabled.
3. After explicit `confirm_paid: true`, backend validates inputs against `ImageParameterSchema` (blocking unsupported flags like `negative_prompt` on Gemini Nano Banana or `edit_image` on text-to-image FLUX.1), runs `execute_with_failover(..., is_image_dispatch=True)`, saves outputs + thumbnails inside `backend/storage/`, records `ApiUsageEvent`, and returns gallery URLs.
