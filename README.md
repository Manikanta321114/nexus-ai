# NEXUS AI — Multi-Model Chatbot & Image Generation Studio

NEXUS AI is a full-stack, security-hardened AI workspace that unifies multi-provider conversational AI, live SSE code streaming, smart intent routing, a schema-driven Image Studio, privacy-first reference-photo editing, a Fernet/DPAPI-encrypted multi-key vault with priority failover, and real capability verification—engineered to stay responsive on modest laptops (verified locally on Windows 11, AMD Ryzen 3 5300U, 8 GB RAM with zero local GPU or model weights loaded in memory).

---

## Problem Statement

Developers and learners working across modern AI providers face four recurring problems:
1. **Fragmented Provider SDKs & Capability Mismatches:** Text models do not support image editing, text-to-image diffusion models (`FLUX.1`) differ fundamentally from conversational image editors (`Nano Banana`, `GPT Image`), and blind UI forms send invalid parameters.
2. **Unsafe Secret Handling:** Prototype AI apps routinely save API keys in `localStorage`, plain SQLite columns, or uncensored terminal logs.
3. **Brittle Quota & Rate-Limit Behavior:** Single-key setups halt on the first `429`, while naive key rotators trigger duplicate billable image charges on uncertain timeouts or assume two keys from the same organization have separate quotas.
4. **Misleading Cost & Telemetry Labels:** Apps blur free-tier rate-limited endpoints together with pay-as-you-go endpoints and fabricate cost estimates.

NEXUS AI addresses all four in an inspectable, modular engineering design.

---

## System Architecture

```mermaid
flowchart LR
    UI["React 19 + Vite + TypeScript UI\n(Chat, Image Studio, Gallery, Explore, Lab, Settings)"]
    API["FastAPI Backend (Uvicorn ASGI)\nCORS Allowlist + Auth Guard + Sliding-Window Rate Limiter"]

    subgraph Core["Authentication & Domain Services"]
        AUTH["Auth Guard\n(local_dev | scrypt + HMAC Cookie)"]
        ROUTER["Intent Router\n(normal_chat | coding | image_gen | image_edit)"]
        KM["Key Manager & Failover\n(Priority Pool, Cooldowns, Account Group)"]
        IMG["Image Service & Schema Guard\n(Cost Estimate, Pillow EXIF Strip, WebP Thumbs)"]
        USAGE["Usage & Storage Telemetry\n(Provider-Reported vs Local Estimates)"]
    end

    subgraph Persist["Local Persistence & Encrypted Vault"]
        DB[("SQLite WAL Database\n(nexus.db — 9 Tables, 0 Raw Secrets)")]
        VAULT[("Encrypted Fernet Vault\n(.secrets.vault + Windows DPAPI .master.dpapi)")]
        STORAGE["Local Asset Storage\n(uploads/ | generated/ | thumbs/)"]
    end

    subgraph Adapters["Modular Provider Adapter Plugins"]
        GEM["GeminiProviderAdapter\n(google-genai + REST v1beta)"]
        OAI["OpenAIProviderAdapter\n(openai SDK + v1/models)"]
        HF["HuggingFaceProviderAdapter\n(AsyncInferenceClient + Hub API)"]
        CUST["CompatibleProviderAdapter\n(SSRF-Guarded OpenAI-Compatible)"]
    end

    subgraph Providers["External Cloud AI Providers"]
        EXT_G["Google Gemini API"]
        EXT_O["OpenAI API"]
        EXT_H["HF Inference Providers"]
        EXT_C["OpenRouter / Groq / Custom HTTPS"]
    end

    UI -->|"REST + SSE (/api/*)"| API
    API --> AUTH --> ROUTER
    AUTH --> KM
    AUTH --> IMG
    AUTH --> USAGE
    ROUTER --> KM
    IMG --> KM
    KM --> VAULT
    KM --> DB
    IMG --> STORAGE
    IMG --> DB
    USAGE --> DB
    KM --> Adapters
    GEM --> EXT_G
    OAI --> EXT_O
    HF --> EXT_H
    CUST --> EXT_C
```

> Deep dive: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/SECURITY.md](docs/SECURITY.md) · [docs/API_REFERENCE.md](docs/API_REFERENCE.md)

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 19, Vite 6, TypeScript 5.7, Tailwind CSS 3, Lucide Icons, `react-markdown`, `remark-gfm`, `rehype-highlight` |
| **Backend** | Python 3.12, FastAPI, Uvicorn (ASGI), SQLAlchemy 2.1 (Async), aiosqlite (SQLite WAL), Pydantic v2 |
| **Provider SDKs** | `google-genai`, `openai`, `huggingface-hub`, `httpx` |
| **Security & Imaging** | `cryptography` (Fernet), Windows `crypt32` DPAPI, stdlib `scrypt` & HMAC-SHA256, `Pillow` 13 |
| **Testing & CI** | `pytest`, `pytest-asyncio`, `tsc -b`, `vite build`, GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) |

---

## Feature Overview

- **Modular Provider Plugins:** Unified `BaseProviderAdapter` contract across Google Gemini, OpenAI, Hugging Face Inference Providers (`router.huggingface.co`), and OpenAI-compatible HTTPS endpoints. Adding/removing providers requires no frontend component forks.
- **Honest Capability & Free-Tier Separation:** Live `/v1beta/models` pagination + `supportedGenerationMethods` checks and concurrent Hub inference probes distinguish rate-limited Free Tier models (`gemini-4-hydrogen`, `gemini-3.8-flash`) from Paid/Credits-required models (`Gemini Nano Banana`, `OpenAI GPT-6 / GPT Image`, `HF Inference Providers`) with metadata provenance (`metadata_source`, `last_verified`).
- **Schema-Driven Image Studio & Consent Privacy:** Renders only controls verified for the selected model (`negative_prompt`, `aspect_ratio`, `resolution`, `quality`, `thinking_level`, `background`, `num_images`), enforces upfront cost confirmation, requires photo consent, strips EXIF/GPS metadata, caps pixels (`40MP`), and serves `384×384` WebP thumbnails lazily.
- **Encrypted Multi-Key Vault & Failover:** Supports multiple prioritized keys per provider, live 6-step validation, `Retry-After` cooldowns, same-organization quota propagation (`account_group`), zero duplicate retries after uncertain image timeouts, and zero-restart hot recovery via the UI modal.
- **Resilient Conversational UX:** Streaming SSE with stop cancellation, Markdown + syntax-highlighted code copy buttons, Midnight / Light theme switching, keyboard-accessible sidebar with delete confirmations, and live Capability Test Lab probes.

---

## Screenshots

### 1. Main AI Chat Interface
Streaming multi-model chat with Markdown rendering, syntax-highlighted code blocks, intelligent intent routing, and persistent conversation history.

![Main AI Chat Interface](docs/screenshots/chat-interface.png)

### 2. Model Selection & Capabilities Matrix
Interactive capability filters (`Free Tier Only`, `Text Chat`, `Image Gen`, `Image Editing`) and live-verified model matrix with provenance dates.

![Model Selection](docs/screenshots/model-selection.png)

### 3. Image Generation Studio
Schema-driven Image Studio exposing only verified parameters supported by the chosen model, paired with upfront paid-tier cost estimates and reference-image editing support.

![Image Generation Studio](docs/screenshots/image-studio.png)

### 4. Image Gallery
Lazy-loaded WebP thumbnail gallery separating generated artwork and EXIF-stripped reference uploads with storage containment and deletion confirmation.

![Image Gallery](docs/screenshots/image-gallery.png)

### 5. Settings & API Key Manager
Encrypted multi-key vault supporting custom names, priority failover, live validation, replace/disable controls, and masked display without exposing secrets in SQLite or `localStorage`.

![Settings & API Key Manager](docs/screenshots/settings-key-manager.png)

### 6. API Provider & Usage Dashboard
Provider-aware key pool health summary distinguishing official provider-reported token telemetry from locally counted request and cost estimates.

![API Provider Dashboard](docs/screenshots/api-provider-dashboard.png)

### 7. Provider Capability Test Lab
Live non-mocked verification lab confirming real authentication, chat latency, and capability status directly against provider endpoints.

![Provider Capability Test Lab](docs/screenshots/capability-test-lab.png)

---

## How NEXUS AI Works

### Provider Integration Design
Adapters in `backend/app/providers/` implement `BaseProviderAdapter` (`descriptor`, `catalog_models`, `check_key_format`, `validate_key`, `chat_complete`, `chat_stream`, `generate_image`, `edit_image`) and register in `ProviderRegistry`. Adapters manage per-request async clients cleanly inside `finally:` cleanup handlers (`aclose()` / `close()`) and map HTTP/SDK status errors into structured non-leaking `ProviderCallError` objects.

### Security Design
- **Vault Isolation:** Raw secrets are encrypted with Fernet in `backend/storage/.secrets.vault` using a key sealed via Windows DPAPI (`.master.dpapi`) locally or `NEXUS_MASTER_KEY` on servers. SQLite stores only `masked_key` and HMAC-SHA256 `key_fingerprint`.
- **Log & Error Redaction:** `SecretRedactingFilter` scrubs `AIza...`, `AQ....`, `sk-...`, `hf_...`, `Bearer`, and `x-goog-api-key` patterns across Python/Uvicorn/HTTPX loggers and error messages.
- **Deployment Auth & SSRF Controls:** Startup blocks non-loopback binds unless `NEXUS_AUTH_MODE=password_auth` (`scrypt` + signed `HttpOnly` cookies, rate-limited `/login` & `/setup`, TLS-proxy `X-Forwarded-Proto` aware). Custom base URLs and downloads enforce HTTPS, block userinfo/private/link-local/IPv4-mapped IPs, and disable HTTP redirects (`follow_redirects=False`). Local file routes enforce `ensure_path_within_storage`.

### API Key Failover Engine
1. Refresh active pool (`is_enabled=True`, `status="valid"`, auto-clearing expired `cooldown_until`).
2. Filter eligible keys for `model_id` ordered by `(priority ASC, local_error_count ASC, created_at ASC)`.
3. Attempt up to `MAX_FAILOVER_ATTEMPTS = 3`:
   - `429` Rate Limit → updates `cooldown_until` from `Retry-After` and fails over if another authorized key exists.
   - `Quota Exhausted` (`account_level_exhaustion=True`) → marks sibling keys sharing `account_group` exhausted cleanly rather than pretending separate keys bypass org quotas.
   - `Image Timeout After Dispatch` (`is_image_dispatch=True`) → aborts without failover (`uncertain_after_dispatch`) to avoid double-billing.
4. When no eligible key remains, returns `ALL_KEYS_EXHAUSTED` with `action: "ADD_NEW_API_KEY"`, letting users add a valid key in the modal without restarting.

### Database Overview (`backend/storage/nexus.db`)
SQLite WAL (`PRAGMA foreign_keys=ON`, ~8 MB page cache) manages 9 tables: `users`, `conversations`, `messages`, `providers`, `provider_api_keys` (metadata/counters only), `uploaded_images`, `generated_images`, `user_settings`, and `api_usage_events`.

---

## Local Installation (Windows 11)

**Prerequisites:** Python 3.11+ (verified on `3.12.7`), Node.js 20+ and npm (verified on Node `v22.18.0`, npm `10.9.3`).

```powershell
# 1. Clone repository
git clone https://github.com/Manikanta321114/nexus-ai.git
cd nexus-ai

# 2. Backend setup
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Frontend setup
cd ..\frontend
npm install
```

### Environment Configuration
Copy `.env.example` or `backend/.env.example` to `backend/.env` only if you want to seed environment keys or switch deployment modes (or manage keys directly in the Settings UI):

```powershell
Copy-Item backend\.env.example backend\.env
```

Key environment variables:
- `NEXUS_HOST` (`127.0.0.1`), `NEXUS_PORT` (`8000`), `NEXUS_AUTH_MODE` (`local_dev` | `password_auth`)
- `NEXUS_MASTER_KEY` (required outside Windows DPAPI for stable container deployments), `NEXUS_SESSION_SECRET`, `NEXUS_COOKIE_SECURE` (`auto` | `true` | `false`)
- `NEXUS_CORS_ORIGINS`, `NEXUS_MAX_UPLOAD_MB` (`10`), `NEXUS_RATE_LIMIT_PER_MINUTE` (`60`)
- Optional seeded keys: `GEMINI_API_KEY`, `OPENAI_API_KEY`, `HF_TOKEN`, `CUSTOM_COMPAT_API_KEY`, `CUSTOM_COMPAT_BASE_URL`

### Running Locally
Start backend and frontend in separate terminals (or run `powershell -ExecutionPolicy Bypass -File .\start_nexus.ps1`):

```powershell
# Terminal 1 — Backend
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — Frontend
cd frontend
npm run dev
```

Open **`http://127.0.0.1:5173`** (API docs at `http://127.0.0.1:8000/api/docs`).

---

## Running Tests & Production Build

```powershell
# Backend security, failover, SSE, upload, and schema tests
cd backend
.\.venv\Scripts\pytest.exe -v

# Frontend TypeScript typecheck & production bundle build
cd ..\frontend
npm run build
```

---

## Deployment Instructions (Public / Self-Hosted)

1. Set `NEXUS_AUTH_MODE=password_auth` in `backend/.env` (startup guard blocks non-loopback `local_dev`).
2. Supply an explicit 32-byte URL-safe base64 Fernet `NEXUS_MASTER_KEY` and `NEXUS_SESSION_SECRET`.
3. Set `NEXUS_CORS_ORIGINS` strictly to your deployed HTTPS origin.
4. Build static assets (`cd frontend; npm run build`) and serve `frontend/dist/` behind a TLS reverse proxy (Nginx, Caddy, or Cloudflare Tunnel) forwarding `/api/*` with `X-Forwarded-Proto: https` to single-worker Uvicorn (`--workers 1`).
5. Open your deployed site and complete `/api/auth/setup` immediately to configure your `scrypt`-protected admin password.

---

## Documentation Index

- [docs/ENGINEERING_AUDIT.md](docs/ENGINEERING_AUDIT.md) — Line-by-line engineering audit & severity triage
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — System architecture, data flows, database & SSE lifecycle
- [docs/SECURITY.md](docs/SECURITY.md) — Threat controls, DPAPI/Fernet vault, SSRF & upload containment
- [docs/API_REFERENCE.md](docs/API_REFERENCE.md) — Complete REST & SSE API contract (32 endpoints)
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) — 4-minute live technical demo script
- [docs/INTERVIEW_PREPARATION.md](docs/INTERVIEW_PREPARATION.md) — Technical pitches, trade-offs, 25 Q&As & 10 hard follow-ups
- [docs/FINAL_ENGINEERING_REPORT.md](docs/FINAL_ENGINEERING_REPORT.md) — Post-upgrade verification report

---

## Known Limitations & Roadmap

### Known Limitations
- **Single-Workspace User Model:** Current auth protects one workspace admin (`DEFAULT_USER_ID`) rather than multi-tenant RBAC accounts.
- **Single-Worker Rate Limiter & Job Registry:** In-memory rate buckets and `asyncio.Event` cancellation assume single-worker Uvicorn (use Redis + Postgres for horizontal scaling).
- **Provider Billing Opacity:** Google Gemini and OpenAI REST endpoints do not expose remaining dollar balances via headers; users must confirm Paid Tier generation explicitly and verify exact spend in provider consoles.
- **Voice Input Availability:** Depends on browser Web Speech API support (gracefully displays `Voice N/A` where unsupported).

### Roadmap
- [ ] Alembic schema migration pipeline for zero-downtime SQLite/PostgreSQL upgrades
- [ ] Optional Redis adapter for multi-worker rate limiting and distributed SSE cancellation
- [ ] Multi-user authentication & per-user quota budgets
- [ ] Socket-level DNS pinning inside custom HTTPX transport for zero-TTL DNS rebinding immunity
