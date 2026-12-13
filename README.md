# NEXUS AI — Multi-Model Chatbot & Image Generation Studio

NEXUS AI is a full-stack, cloud-backed AI workspace featuring multi-provider chat, intelligent intent routing, a schema-driven Image Studio, reference-photo editing, an encrypted multi-key vault with provider-aware failover, a live Capability Test Lab, and usage/cost tracking—engineered to stay lightweight on Windows 11 laptops (tested with 8 GB RAM / Ryzen 3 5300U).

---

## Screenshots

### Main AI Chat Interface
Streaming multi-model chat with Markdown rendering, syntax-highlighted code blocks, intelligent intent routing, and persistent conversation history.

![Main AI Chat Interface](docs/screenshots/chat-interface.png)

### Image Generation Studio
Schema-driven Image Studio exposing only verified parameters supported by the chosen model, paired with upfront paid-tier cost estimates and reference-image editing mode.

![Image Generation Studio](docs/screenshots/image-studio.png)

### Image Gallery
Lazy-loaded WebP gallery separating generated artwork and EXIF-stripped reference uploads with user-controlled deletion.

![Image Gallery](docs/screenshots/image-gallery.png)

### Model Selection & Capabilities Matrix
Interactive capability filter bar and verified matrix separating rate-limited Free Tier chat models from Paid/Credits-only reasoning, image-generation, and editing models.

![Model Selection](docs/screenshots/model-selection.png)

### Settings & API Key Manager
Encrypted multi-key vault (Fernet + Windows DPAPI/Master-Key) supporting custom names, priority failover, live validation, and masked display without exposing secrets in SQLite or `localStorage`.

![Settings & API Key Manager](docs/screenshots/settings-key-manager.png)

### API Provider & Usage Dashboard
Provider-aware key pool health summary distinguishing official provider-reported token telemetry from locally counted request and cost estimates.

![API Provider Dashboard](docs/screenshots/api-provider-dashboard.png)

---

## Core Features

- **Multi-Provider Modular Architecture:** Google Gemini (`google-genai`), OpenAI (`openai`), Hugging Face Inference Providers (`huggingface_hub` via `router.huggingface.co`), and custom OpenAI-compatible endpoints (e.g., OpenRouter, Groq).
- **Advanced API Key Manager & Failover:**
  - Store multiple prioritized API keys per provider with custom names, enable/disable toggles, replace, delete, and revocation links.
  - Keys are encrypted on disk via **Fernet (`cryptography`)** inside `backend/storage/.secrets.vault` using a master key protected by **Windows DPAPI** (`CryptProtectData`) or `NEXUS_MASTER_KEY`—never stored as plaintext in SQLite, `localStorage`, frontend code, or logs.
  - 6-step live validation checks format, authenticates against official APIs, inspects accessible models, captures official rate-limit/org headers when exposed, and reports exact statuses (`Valid`, `Invalid`, `Quota exhausted`, `Rate limited`, `Permission denied`, `Provider unavailable`, `Awaiting validation`).
  - Automatic priority failover respects `Retry-After` cooldowns, detects shared account/organization quotas, avoids duplicate paid image requests on uncertain timeouts, and provides an inline **Add New API Key** recovery flow when all keys are exhausted (no restart required).
- **Free-Tier vs. Paid Transparency:**
  - **Free Tier Available (Rate-Limited):** Select Gemini text/vision chat models (`gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`).
  - **Paid / Credits Required:** All Gemini Nano Banana image models, flagship Gemini reasoning models (`gemini-4-carbon`, `gemini-4-neon`, `gemini-3.1-pro-preview`), all OpenAI chat & GPT Image models, and all Hugging Face Inference Providers (`402 Payment Required` without active credits or PRO).
  - Pre-flight cost & quota confirmation modal before paid generation.
- **Schema-Driven Image Studio & Lazy Gallery:**
  - Dynamically renders only parameters verified for the selected model (`negative_prompt` only on HF diffusion models, `n > 1` only on OpenAI GPT Image, resolution/aspect ratio/thinking/transparency per model).
  - Reference/face photo uploads require user consent, validate magic bytes + `Pillow` decode, strip EXIF/GPS metadata, and generate `384×384` WebP thumbnails for lazy gallery loading.

---

## Prerequisites (Windows 11)

- **Python 3.11+** (verified on Python `3.12.7`)
- **Node.js 20+** and **npm** (verified on Node `v22.18.0`, npm `10.9.3`)

---

## Windows 11 Installation Instructions

1. **Clone or open the project folder:**
   ```powershell
   cd C:\Users\HP\.gemini\antigravity\scratch\nexus-ai
   ```

2. **Configure environment variables (optional if adding keys via Settings UI):**
   ```powershell
   Copy-Item backend\.env.example backend\.env
   ```
   Edit `backend\.env` if you want to seed environment keys (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `HF_TOKEN`) or configure deployment settings.

3. **Backend setup (`backend/`):**
   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

4. **Frontend setup (`frontend/`):**
   ```powershell
   cd ..\frontend
   npm install
   ```

---

## Running Frontend & Backend Locally

### Terminal 1 — Start Backend (Single-Worker Lightweight Mode)
```powershell
cd C:\Users\HP\.gemini\antigravity\scratch\nexus-ai\backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```
- Backend health check: `http://127.0.0.1:8000/api/health`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/api/docs`

### Terminal 2 — Start Frontend (Vite Dev Server)
```powershell
cd C:\Users\HP\.gemini\antigravity\scratch\nexus-ai\frontend
npm run dev
```
- Open the app at: `http://127.0.0.1:5173` (or `http://localhost:5173`)

*(Or run `powershell -ExecutionPolicy Bypass -File .\start_nexus.ps1` from the project root to launch both in separate windows.)*

---

## How to Configure API Keys

You can configure keys in two secure ways:
1. **Recommended — Settings → API Key Manager (UI):**
   - Select provider (`Google Gemini`, `OpenAI`, `Hugging Face Inference Providers`, or `OpenAI-Compatible Provider`).
   - Give the key a custom name (e.g. `Gemini Key 1`), priority (`1` = highest), and click **VALIDATE** or **Validate & Save to Vault**.
   - Add multiple keys per provider for failover across separate authorized accounts.
2. **Backend Environment (`backend/.env`):**
   - Set `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `HF_TOKEN` in `backend/.env` and restart the backend; they are imported into the key pool as `awaiting_validation` without copying raw secrets into SQLite.
   - **Important Hugging Face Note:** Create a fine-grained token at `https://huggingface.co/settings/tokens` with **`Make calls to Inference Providers`** permission enabled, and ensure active credits or PRO subscription.
   - **Important OpenAI Note:** GPT Image models require funded API credits and may require completing **API Organization Verification** in `https://platform.openai.com/settings/organization/general`.

---

## Running Automated Tests

```powershell
cd C:\Users\HP\.gemini\antigravity\scratch\nexus-ai\backend
.\.venv\Scripts\pytest.exe -v
```

---

## Deploying Publicly / Beyond Localhost

NEXUS AI includes a built-in startup security guard (`enforce_deployment_auth_guard`):
- **Binding `NEXUS_HOST` beyond loopback (`0.0.0.0` or LAN/public IP) with `NEXUS_AUTH_MODE=local_dev` is blocked at startup.**
- Before public or LAN deployment:
  1. Set `NEXUS_AUTH_MODE=password_auth` in `backend/.env`.
  2. Set a strong explicit `NEXUS_MASTER_KEY` (32-byte URL-safe base64 Fernet key) and `NEXUS_SESSION_SECRET` if deploying in containers/Linux outside Windows DPAPI.
  3. Restrict `NEXUS_CORS_ORIGINS` strictly to your deployed HTTPS origin(s).
  4. Build the frontend bundle (`cd frontend; npm run build`) and serve `frontend/dist/` behind a TLS-terminating reverse proxy (Nginx, Caddy, or Cloudflare Tunnel) forwarding `/api/*` to Uvicorn.
  5. On first visit, complete the admin setup prompt (`POST /api/auth/setup`) to create your `scrypt`-hashed credentials.
