# NEXUS AI — Backend REST & SSE API Reference

**Base URL (Local Dev):** `http://127.0.0.1:8000`  
**OpenAPI / Swagger UI:** `http://127.0.0.1:8000/api/docs`  
**Authentication:** Cookie session (`nexus_session`, `HttpOnly`, `SameSite=Lax`) or `Authorization: Bearer <token>` required on protected routes when `NEXUS_AUTH_MODE=password_auth`. Bypassed only on loopback when `NEXUS_AUTH_MODE=local_dev`.

---

## 1. Health & Deployment Status

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/api/health` | Public | Verifies SQLite WAL connectivity (`SELECT 1`), `auth_mode`, `master_key_protection` (`windows_dpapi` / `environment_variable` / `local_file_0600`), and `storage_ready`. |

---

## 2. Authentication (`app/routers/auth.py`)

| Method | Endpoint | Rate Limit | Request Body / Behavior |
|---|---|---|---|
| `GET` | `/api/auth/status` | — | Returns `{auth_required, authenticated, deployment_mode, password_configured, username}`. |
| `POST` | `/api/auth/setup` | 6/min per IP | `{username, password}` (min 8 chars). Sets initial `scrypt`-hashed admin password (`409 Conflict` if already configured) and issues `HttpOnly` session cookie. |
| `POST` | `/api/auth/login` | 10/min per IP | `{username, password}`. Verifies constant-time `scrypt` digest and issues `HttpOnly` session cookie (`Secure` automatically enabled over HTTPS or `X-Forwarded-Proto: https`). |
| `POST` | `/api/auth/logout` | — | Clears `nexus_session` cookie. |

---

## 3. Providers, Dynamic Models, Multi-Key Vault & Usage (`app/routers/providers.py`)

| Method | Endpoint | Purpose & Notes |
|---|---|---|
| `GET` | `/api/providers` | Returns all registered provider plugin descriptors (`ProviderDescriptor`), live key counts (`total_keys`, `valid_keys`), and connection status (`awaiting_configuration`, `connected`, `quota_exhausted`, `rate_limited`, `disabled`, etc.). |
| `GET` | `/api/models` | Query params: `?provider=&capability=chat|image_gen|image_edit`. Returns catalog & custom-discovered models with `billing_tier`, `parameter_schema`, `supported_methods`, `metadata_source`, `last_verified`, and live-key-verified `live_available` (`true`/`false`/`null`). |
| `GET` | `/api/keys` | Query params: `?provider=`. Returns **masked keys only** (`masked_key`, e.g. `AQ.A...XXXX`), priority, enablement, live status, cooldowns, model count, and local request counters. Raw secrets are never returned. |
| `POST` | `/api/keys/validate` | Rate limit: `25/min`. `{provider, api_key, base_url?}`. Runs format + live provider validation without saving to disk. |
| `POST` | `/api/keys` | Rate limit: `25/min`. `{provider, label, api_key, priority?, base_url?, validate_now?}`. Encrypts secret in Fernet `.secrets.vault`, saves HMAC-SHA256 fingerprint in SQLite, optionally validates live, and refreshes key pool immediately (zero restart needed). |
| `PATCH` | `/api/keys/{key_id}` | Updates `label`, `priority`, `is_enabled`, `base_url`, or replaces `api_key` (with duplicate fingerprint check + optional re-validation). |
| `POST` | `/api/keys/{key_id}/validate` | Rate limit: `25/min`. Decrypts key in memory and re-runs live provider API validation, updating `accessible_models`, `official_quota_info`, and `last_validated_at`. |
| `DELETE` | `/api/keys/{key_id}` | Deletes secret from `.secrets.vault`, deletes metadata row from SQLite, and returns official provider console revocation guidance. |
| `POST` | `/api/providers/test` | Rate limit: `25/min`. Tests a candidate key, `key_id`, or highest-priority enabled key for a provider. |
| `GET` | `/api/usage` | Returns `key_pool_summary` (including active `valid_keys` and `disabled_keys`), per-provider summaries, per-key telemetry, recent events (`limit 20`), and strictly separated `usage_breakdown` (`provider_reported` vs `local_estimate`). |

---

## 4. Chat, Intent Routing & SSE Streaming (`app/routers/chat.py`)

| Method | Endpoint | Purpose & Notes |
|---|---|---|
| `GET` | `/api/conversations` | Lists user conversations sorted by `updated_at DESC`. |
| `POST` | `/api/conversations` | `{title?, active_provider?, active_model?}`. Creates a persisted thread (`201 Created`). |
| `GET` | `/api/conversations/{conversation_id}` | Returns conversation metadata plus ordered `messages[]`. |
| `PATCH` | `/api/conversations/{conversation_id}` | `{title}`. Renames conversation cleanly. |
| `DELETE` | `/api/conversations/{conversation_id}` | Deletes conversation and cascades message deletion. |
| `POST` | `/api/chat` | Rate limit: `45/min`. Synchronous chat/routing endpoint. `{conversation_id?, message, provider?, model?, mode="auto", attached_image_id?, confirm_paid=false, temperature=0.7}`. If routed to a paid image model without `confirm_paid=true`, returns `action_required: "CONFIRM_PAID_IMAGE_GENERATION"`. |
| `POST` | `/api/chat/stream` | Rate limit: `45/min`. Server-Sent Events (`text/event-stream`) endpoint supporting live token streaming, automatic pre-first-byte failover (up to 3 keys + sibling `account_group` exhaustion propagation), and cancellation. |
| `POST` | `/api/jobs/{job_id}/cancel` | Signals in-flight SSE job cancellation via `job_registry` (`asyncio.Event`). |

### SSE Event Frame Contract (`/api/chat/stream`)
- `event: job` → `{"job_id": "...", "conversation_id": "..."}`
- `event: routing` → `{"intent": "coding", "provider": "...", "model": "...", "reason": "..."}`
- `event: confirm_paid_image` → Emitted instead of executing paid generation when `confirm_paid=false`.
- `event: token` → `{"delta": "..."}`
- `event: image` → `{"generated_image_id", "url", "thumb_url", "download_url", "provider", "model", "width", "height", "message_id"}`
- `event: usage` → `{"input_tokens", "output_tokens", "usage_source", "key_label", "cancelled"}`
- `event: error` → `{"error_code", "message", "retry_after_seconds", "action": "ADD_NEW_API_KEY" | null}`
- `event: done` → `{"conversation_id", "message" | "awaiting_confirmation"}`

---

## 5. Image Studio, Uploads, Gallery & Capability Test Lab (`app/routers/images.py`)

| Method | Endpoint | Purpose & Notes |
|---|---|---|
| `GET` | `/api/images/styles` | Returns built-in style preset descriptors (`cinematic_photography`, `superhero_portrait`, etc.). |
| `POST` | `/api/images/estimate-cost` | `{provider, model, resolution?, quality?, num_images}`. Computes pre-flight USD estimate strictly from documented model pricing maps. |
| `POST` | `/api/images/upload` | Rate limit: `25/min`. Multipart `file` + `consent_acknowledged=true`. Validates extension/magic bytes/Pillow integrity (40MP max), strips EXIF, generates `384px` WebP thumb, returns sanitized asset metadata. |
| `POST` | `/api/images/generate` | Rate limit: `25/min`. Schema-validated text-to-image generation (`400` on unsupported params, `402` if paid confirmation missing). Never retries uncertain generation timeouts (`uncertain_after_dispatch=True`). |
| `POST` | `/api/images/edit` | Rate limit: `25/min`. Schema-validated image-to-image/reference editing (`reference_upload_ids` min length 1). |
| `GET` | `/api/images/gallery` | `?kind=all|generated|uploaded&limit=24&offset=0`. Paginated via SQL `UNION ALL` for `kind=all`. |
| `GET` | `/api/images/file/{kind}/{image_id}` | `kind`: `generated | thumb_generated | uploaded | thumb_uploaded`. Enforces storage containment (`ensure_path_within_storage`), `nosniff`, and `Content-Security-Policy: default-src 'none'`. |
| `GET` | `/api/images/download/{image_id}` | Streams generated image as `Content-Disposition: attachment` after containment check. |
| `DELETE` | `/api/images/{kind}/{image_id}` | `kind`: `generated | uploaded`. Verifies storage boundary, removes image + thumbnail from disk, and deletes SQLite row. |
| `POST` | `/api/capability-test/run` | `{provider, model_id, test_type: "auth"|"text_chat"|"image_generate"|"image_edit", prompt?, source_upload_id?, confirm_paid}`. Executes live non-mocked provider capability probes. |

---

## 6. Settings & Storage Footprint (`app/routers/settings.py`)

| Method | Endpoint | Purpose & Notes |
|---|---|---|
| `GET` | `/api/settings` | Returns persisted theme, default chat/image models, `stream_responses`, `smart_routing`, and `warn_before_paid_generation`. |
| `PUT` | `/api/settings` | Partial update of user settings persisted to SQLite. |
| `GET` | `/api/storage` | Returns real counts and byte footprint across `uploads/`, `generated/`, `thumbs/`, and `nexus.db`. |
