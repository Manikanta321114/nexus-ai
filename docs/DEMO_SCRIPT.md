# NEXUS AI — 4-Minute Live Technical Demo Script

Use this concise walkthrough script when demonstrating NEXUS AI live to an interviewer or engineering reviewer.

---

## Pre-Demo Verification Checklist (15 seconds)
1. Confirm backend is running on `http://127.0.0.1:8000` (`GET /api/health` returns `"status": "ok"` and `"master_key_protection": "windows_dpapi"`).
2. Confirm frontend is open at `http://127.0.0.1:5173`.
3. Ensure no unmasked secrets or private photos exist in any visible browser tab or workspace window.

---

## Act 1 — Security & API Key Manager (60 seconds)
1. Open **Settings & Keys → API Key Manager**.
   - Highlight the vault guarantee banner: *"Stored only in encrypted backend vault (never SQLite or localStorage)"*.
   - Point out the masked key row (e.g., `AQ.A...XXXX`, `Priority #1`, `valid`, live model count `70 models`).
   - Show the **VALIDATE** vs. **Validate & Save to Vault** buttons (key validation contacts the live official API, not just regex prefix matching).
2. Switch to **Usage Dashboard**.
   - Highlight the honest split between **Provider-Reported Usage (Official Response Telemetry)** (`input_tokens` / `output_tokens`) and **Locally Counted & Estimated Usage (NEXUS Tracker)**.
   - Explain the **Account Group** detection and per-key `cooldown_until` (`Retry-After`) tracking.

---

## Act 2 — Model Catalog Honesty & Capability Test Lab (45 seconds)
1. Open **Explore Models**.
   - Highlight the explicit separation of **Free Tier Available** models (`gemini-4-hydrogen`, `gemini-3.8-flash`) from **Paid Only** / **Credits Required** models (Nano Banana image models, OpenAI GPT-6 / GPT Image, Hugging Face Inference Providers).
   - Click the filter pills (`Free Tier Only`, `Image Gen`, `Image Editing`) and note that `Live Access` reflects genuine discovered model capabilities (`supportedGenerationMethods` / HF Hub warm status) alongside verification date metadata.
2. Open **Capability Test Lab**.
   - Run **1. Auth & Key Validation (No Gen Cost)** or **2. Live Text Chat Probe** (`gemini-4-hydrogen`) and show actual live latency (`ms`) and provider response—zero fabricated test results.

---

## Act 3 — Intelligent Intent Routing & SSE Streaming Chat (60 seconds)
1. Click **New Chat** cleanly (`Gemini 4 Hydrogen · Free Tier`, **Smart Auto-Route** active).
2. Ask a technical question (e.g., *"Write a FastAPI dependency that enforces sliding-window rate limits in Python"*).
   - Show progressive SSE token streaming (`event: job` -> `event: routing` -> `event: token` -> `event: usage` -> `event: done`), **Copy** buttons on fenced code blocks, and live **Stop** cancellation support.
3. Type an image-generation prompt (e.g., *"Generate a cyberpunk skyline at midnight"*) while still in Chat:
   - Show that **Smart Auto-Route** classifies the intent as `image_generation`, **pauses safely with a Paid API Confirmation card**, and refuses to silently spend money on paid image APIs.

---

## Act 4 — Schema-Driven Image Studio & EXIF Privacy (45 seconds)
1. Open **Image Studio**.
   - Switch between **Gemini Nano Banana 3** (shows `Aspect Ratio`, `Resolution`, `Background: transparent`, `Visual Thinking`, up to 14 references, NO `Negative Prompt`) and **FLUX.1 Dev / SDXL** (dynamically enables **Negative Prompt** and HF step-quality presets while hiding reference uploads when unsupported).
   - Show the explicit photo privacy consent checkbox: explain two-pass Pillow validation, 40MP limit, automatic EXIF/GPS stripping, `384×384` WebP thumbnail creation in **My Gallery**, and strict storage path containment on serving/deletion.
