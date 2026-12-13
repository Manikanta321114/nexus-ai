# NEXUS AI — Security Design & Threat Controls

Security in NEXUS AI follows defense-in-depth across credential storage, authentication, file handling, network egress, and logging. All controls below were audited and regression-tested in `backend/tests/test_security_and_auth.py`.

---

## 1. Secret Vault & Master-Key Protection (`app/security/vault.py`)

- **Strict Secret Separation:** Plaintext provider API keys (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `HF_TOKEN`, custom keys) are **never** stored in SQLite (`nexus.db`), `localStorage`, session cookies, logs, or API responses.
- **Encryption at Rest:** Keys entered through the UI are encrypted with **Fernet** (`AES-128-CBC + HMAC-SHA256`, via `cryptography`) and written atomically (`.secrets.vault.tmp -> .secrets.vault`) in JSON ciphertext keyed by database key UUID.
- **Master Key Protection Modes:**
  1. **Deployment Explicit Key (`NEXUS_MASTER_KEY`):** 32-byte URL-safe base64 Fernet key supplied via environment variables / secret manager (recommended for Linux, Docker, and cloud deployments).
  2. **Windows DPAPI (`windows_dpapi`):** When `NEXUS_MASTER_KEY` is omitted on Windows 11, NEXUS AI generates a random Fernet key and seals it via `CryptProtectData` (`crypt32.dll`) into `backend/storage/.master.dpapi` bound to the local Windows user account.
  3. **Non-Windows Fallback (`local_file_0600`):** Auto-generates `.master.key` with `0o600` POSIX permissions for local non-Windows testing.
- **Thread-Safe Singleton Cache:** `get_vault()` caches instances by `(resolved_storage_dir, master_key_hash)` under a lock so concurrent requests share one `RLock` and initialized cipher without vault file races or repeated DPAPI decryption calls.
- **Duplicate Fingerprinting:** Keys are deduplicated per `(user_id, provider)` via a keyed HMAC-SHA256 `key_fingerprint` in SQLite—preventing duplicate entries without exposing plaintext or unsalted SHA-256 hashes.
- **Display Masking:** Responses only return `masked_key` (e.g., `AQ.A...XXXX`), hiding interior characters (`mask_api_key`).

---

## 2. Deployment Authentication Guard & Session Security (`app/config.py`, `app/security/auth.py`, `app/routers/auth.py`)

- **Fail-Closed Startup Guard (`enforce_deployment_auth_guard`):**
  - If `NEXUS_HOST` binds beyond strict loopback (`127.0.0.1`, `localhost`, `::1`) while `NEXUS_AUTH_MODE=local_dev`, the server **refuses to start** (`RuntimeError`).
- **Password Hashing & Signed Sessions:**
  - Admin credentials configured via `POST /api/auth/setup` are salted with 16 random bytes (`secrets.token_bytes`) and hashed with `hashlib.scrypt(n=16384, r=8, p=1, dklen=32)`, verified in constant time via `hmac.compare_digest`.
  - Session tokens are HMAC-SHA256 signed JSON payloads stored in `HttpOnly`, `SameSite=Lax` cookies (`nexus_session`).
  - Cookie `Secure` attribute honors `NEXUS_COOKIE_SECURE` (`auto`/`true`/`false`), automatically detecting `https` directly or behind TLS reverse proxies (`X-Forwarded-Proto: https`).
- **Brute-Force Protection:** `POST /api/auth/login` (10 attempts / 60s per client IP) and `POST /api/auth/setup` (6 attempts / 60s) enforce sliding-window rate limits.
- **CORS Allowlist:** Explicit origin allowlist configured via `NEXUS_CORS_ORIGINS` (`http://localhost:5173,http://127.0.0.1:5173` by default)—never wildcard `*` alongside credentials.

---

## 3. Log, Exception & Network Sanitization (`app/security/sanitizer.py`)

- **Secret Redaction Filter:** `SecretRedactingFilter` attaches to root, `uvicorn`, `uvicorn.error`, `uvicorn.access`, `httpx`, and `nexus` loggers, scrubbing patterns matching `AIza...`, `AQ....`, `sk-...`, `hf_...`, `Bearer ...`, and `x-goog-api-key` headers before logs or HTTP error strings are emitted.
- **URL Validation & SSRF Mitigation (`validate_external_base_url`):**
  - Custom OpenAI-compatible URLs and OpenAI image asset download URLs are validated strictly:
    - Enforces `https://` unless `NEXUS_ALLOW_PRIVATE_COMPAT_URLS=true` (local dev opt-in only).
    - Rejects URL-embedded credentials/userinfo (`user:pass@host`).
    - Resolves hostnames via `socket.getaddrinfo` and rejects private, loopback, link-local (`169.254.0.0/16` cloud metadata), multicast, reserved, unspecified, and IPv4-mapped IPv6 (`::ffff:127.0.0.1`) addresses.
  - Outbound `httpx.AsyncClient` validation and image-fetch clients set `follow_redirects=False` so 30x redirects cannot pivot to internal IPs.

---

## 4. Upload Validation, Privacy & Storage Path Containment (`app/security/uploads.py`, `app/routers/images.py`)

- **Streaming Size Limit:** Reads uploaded chunks cleanly and aborts immediately with HTTP `413` above `NEXUS_MAX_UPLOAD_MB` (default `10 MB`).
- **Two-Pass Content & Integrity Verification:**
  - Rejects disallowed extensions before inspection (`.png`, `.jpg`, `.jpeg`, `.webp` only).
  - First pass opens bytes in Pillow, checks container magic/format against `{PNG, JPEG, WEBP}`, and runs `img.verify()`.
  - Decompression bombs are mitigated with `Image.MAX_IMAGE_PIXELS = 40_000_000` and downscaling above `4096px`.
- **Mandatory Consent & EXIF/GPS Stripping:**
  - Photo uploads fail closed (`400 CONSENT_REQUIRED`) unless `consent_acknowledged=true`.
  - Second pass normalizes EXIF orientation (`ImageOps.exif_transpose`), converts cleanly, and re-encodes raw pixel buffers into freshly generated UUID filenames so camera serial numbers, GPS coordinates, and embedded EXIF blocks are stripped cleanly.
- **Storage Boundary Containment (`ensure_path_within_storage`):**
  - Every file read (`/api/images/file/...`), download (`/api/images/download/...`), delete (`DELETE /api/images/...`), and chat/edit reference load resolves target paths and verifies `target.is_relative_to(active_storage_dir.resolve())`, returning HTTP `403` if an out-of-bounds path is encountered.
- **Safe File Serving Headers:** Image responses include `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'`.

---

## 5. Security Limitations & Honest Operational Notes

1. **No Multi-Tenant RBAC Yet:** NEXUS AI currently models one workspace administrator (`DEFAULT_USER_ID`) for single-user local or private team use rather than multi-tenant isolated user accounts.
2. **SSRF DNS Time-of-Check-to-Time-of-Use (TOCTOU):** DNS is verified prior to issuing requests and redirects are disabled; ultra-short-TTL DNS rebinding by malicious resolvers is mitigated primarily by using trusted HTTPS endpoints (`OpenRouter`, `Groq`, etc.) rather than arbitrary untrusted third-party URLs.
3. **Sliding-Window Rate Limiter Scope:** Rate limiting runs in-memory inside the single Uvicorn worker (`SlidingWindowRateLimiter`); multi-worker reverse-proxy deployments should also enforce rate limiting at the proxy tier (Nginx/Caddy/Cloudflare).
4. **Secret Scanning Hygiene:** Automated `test_multi_key_lifecycle_and_zero_secret_leak` scans SQLite database dumps, HTTP payloads, and logs against raw test keys cleanly on every CI run.
