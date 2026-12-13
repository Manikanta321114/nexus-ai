"""Conversation history, synchronous chat, SSE streaming chat, and cancellation routes."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, settings as default_settings
from app.database import get_db
from app.models import Conversation, GeneratedImage, Message, UploadedImage, User, UserSettings
from app.providers.base import ProviderCallError
from app.providers.registry import provider_registry
from app.security.auth import get_current_user
from app.security.rate_limit import SlidingWindowRateLimiter, client_rate_key
from app.security.sanitizer import redact_secrets
from app.services.intent_router import ModeOverride, classify_and_route
from app.services.job_registry import job_registry
from app.services.key_manager import execute_with_failover


router = APIRouter(prefix="/api", tags=["chat"])
chat_limiter = SlidingWindowRateLimiter(max_requests=45, window_seconds=60)


class CreateConversationRequest(BaseModel):
    title: str = Field(default="New Chat", min_length=1, max_length=200)
    active_provider: str | None = Field(default="gemini", max_length=64)
    active_model: str | None = Field(default="gemini-4-hydrogen", max_length=160)


class RenameConversationRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=64)
    message: str = Field(..., min_length=1, max_length=32000)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=160)
    mode: ModeOverride = "auto"
    attached_image_id: str | None = Field(default=None, max_length=64)
    confirm_paid: bool = False
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)


def _serialize_message(m: Message) -> dict[str, Any]:
    usage = None
    if m.token_usage_json:
        try:
            usage = json.loads(m.token_usage_json)
        except Exception:
            usage = None
    return {
        "id": m.id,
        "conversation_id": m.conversation_id,
        "role": m.role,
        "content": m.content,
        "intent": m.intent,
        "provider": m.provider,
        "model": m.model,
        "api_key_id": m.api_key_id,
        "attached_image_id": m.attached_image_id,
        "generated_image_id": m.generated_image_id,
        "status": m.status,
        "error_code": m.error_code,
        "error_message": m.error_message,
        "token_usage": usage,
        "created_at": m.created_at.isoformat(),
    }


@router.get("/conversations")
async def list_conversations(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
    )
    items = [
        {
            "id": c.id,
            "title": c.title,
            "active_provider": c.active_provider,
            "active_model": c.active_model,
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(),
        }
        for c in res.scalars().all()
    ]
    return {"conversations": items}


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: CreateConversationRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    conv = Conversation(
        user_id=user.id,
        title=body.title.strip(),
        active_provider=body.active_provider,
        active_model=body.active_model,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return {
        "conversation": {
            "id": conv.id,
            "title": conv.title,
            "active_provider": conv.active_provider,
            "active_model": conv.active_model,
            "created_at": conv.created_at.isoformat(),
            "updated_at": conv.updated_at.isoformat(),
        }
    }


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    conv = res.scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    msg_res = await db.execute(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at.asc())
    )
    return {
        "conversation": {
            "id": conv.id,
            "title": conv.title,
            "active_provider": conv.active_provider,
            "active_model": conv.active_model,
            "created_at": conv.created_at.isoformat(),
            "updated_at": conv.updated_at.isoformat(),
        },
        "messages": [_serialize_message(m) for m in msg_res.scalars().all()],
    }


@router.patch("/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str,
    body: RenameConversationRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    conv = res.scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    conv.title = body.title.strip()
    await db.commit()
    return {"id": conv.id, "title": conv.title}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    conv = res.scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    await db.delete(conv)
    await db.commit()
    return {"deleted": True, "id": conversation_id}


async def _prepare_chat_context(
    db: AsyncSession,
    user: User,
    body: ChatRequest,
) -> tuple[Conversation, UserSettings, list[dict[str, Any]], tuple[bytes, str] | None]:
    settings_res = await db.execute(select(UserSettings).where(UserSettings.user_id == user.id))
    user_settings = settings_res.scalar_one_or_none()
    if user_settings is None:
        user_settings = UserSettings(user_id=user.id)
        db.add(user_settings)
        await db.commit()
        await db.refresh(user_settings)

    if body.conversation_id:
        c_res = await db.execute(
            select(Conversation).where(Conversation.id == body.conversation_id, Conversation.user_id == user.id)
        )
        conv = c_res.scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
    else:
        title = body.message.strip()[:56] or "New Chat"
        conv = Conversation(
            user_id=user.id,
            title=title,
            active_provider=body.provider or user_settings.default_chat_provider,
            active_model=body.model or user_settings.default_chat_model,
        )
        db.add(conv)
        await db.commit()
        await db.refresh(conv)

    attached_data: tuple[bytes, str] | None = None
    if body.attached_image_id:
        img_res = await db.execute(
            select(UploadedImage).where(
                UploadedImage.id == body.attached_image_id,
                UploadedImage.user_id == user.id,
            )
        )
        up_img = img_res.scalar_one_or_none()
        if up_img is None:
            raise HTTPException(status_code=404, detail="Attached uploaded image not found.")
        p = Path(up_img.file_path)
        if not p.exists():
            raise HTTPException(status_code=404, detail="Uploaded image file is missing from storage.")
        attached_data = (p.read_bytes(), up_img.mime_type)

    hist_res = await db.execute(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.status == "completed")
        .order_by(Message.created_at.asc())
    )
    history: list[dict[str, Any]] = []
    for m in hist_res.scalars().all()[-20:]:
        history.append({"role": m.role, "content": m.content, "images": []})

    current_imgs = [{"bytes": attached_data[0], "mime_type": attached_data[1]}] if attached_data else []
    history.append({"role": "user", "content": body.message, "images": current_imgs})
    return conv, user_settings, history, attached_data


@router.post("/chat")
async def chat_sync(
    body: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await chat_limiter.check(client_rate_key(request, "chat"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    conv, user_settings, history, attached_data = await _prepare_chat_context(db, user, body)

    sel_provider = body.provider or conv.active_provider or user_settings.default_chat_provider
    sel_model = body.model or conv.active_model or user_settings.default_chat_model

    decision = classify_and_route(
        body.message,
        mode=body.mode,
        has_attached_image=attached_data is not None,
        selected_chat_provider=sel_provider,
        selected_chat_model=sel_model,
        default_image_provider=user_settings.default_image_provider,
        default_image_model=user_settings.default_image_model,
        smart_routing=user_settings.smart_routing,
    )

    if decision.intent in ("image_generation", "image_editing"):
        # Never escalate silently to paid image APIs without confirmation
        if decision.requires_paid_confirmation and user_settings.warn_before_paid_generation and not body.confirm_paid:
            return {
                "conversation_id": conv.id,
                "action_required": "CONFIRM_PAID_IMAGE_GENERATION",
                "routing": {
                    "intent": decision.intent,
                    "provider": decision.provider,
                    "model": decision.model,
                    "reason": decision.reason,
                },
                "message": (
                    f"This request was classified as {decision.intent.replace('_', ' ')} and routes to "
                    f"{decision.provider}/{decision.model} (Paid API required). Confirm to proceed or open Image Studio."
                ),
            }

    # Check model exists and supports vision if image attached for chat
    model_desc = provider_registry.find_model(decision.provider, decision.model)
    if attached_data and model_desc and not model_desc.supports_vision_input:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "VISION_UNSUPPORTED",
                "message": f"Selected model '{decision.model}' does not support image inputs. Choose a vision-capable model.",
            },
        )

    user_msg = Message(
        conversation_id=conv.id,
        role="user",
        content=body.message,
        intent=decision.intent,
        provider=decision.provider,
        model=decision.model,
        attached_image_id=body.attached_image_id,
        status="completed",
    )
    db.add(user_msg)
    await db.commit()

    adapter = provider_registry.get(decision.provider)

    async def _run(api_key: str, key_row):
        res = await adapter.chat_complete(
            api_key,
            decision.model,
            history,
            system_prompt=decision.system_prompt,
            temperature=body.temperature,
            base_url=key_row.base_url,
        )
        return res, {
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "usage_source": res.usage_source,
        }

    try:
        chat_res, used_key, meta = await execute_with_failover(
            db,
            user_id=user.id,
            provider=decision.provider,
            model_id=decision.model,
            operation="chat",
            runner=_run,
            app_settings=cfg,
        )
    except ProviderCallError as exc:
        err_msg = Message(
            conversation_id=conv.id,
            role="assistant",
            content="",
            intent=decision.intent,
            provider=decision.provider,
            model=decision.model,
            status="error",
            error_code=exc.error_code,
            error_message=redact_secrets(exc.message),
        )
        db.add(err_msg)
        await db.commit()
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "error_code": exc.error_code,
                "message": redact_secrets(exc.message),
                "action": "ADD_NEW_API_KEY" if exc.error_code in ("ALL_KEYS_EXHAUSTED", "NO_KEY_CONFIGURED") else None,
            },
        ) from exc

    asst_msg = Message(
        conversation_id=conv.id,
        role="assistant",
        content=chat_res.text,
        intent=decision.intent,
        provider=decision.provider,
        model=decision.model,
        api_key_id=used_key.id,
        status="completed",
        token_usage_json=json.dumps(meta),
    )
    db.add(asst_msg)
    conv.active_provider = decision.provider
    conv.active_model = decision.model
    await db.commit()
    await db.refresh(asst_msg)

    return {
        "conversation_id": conv.id,
        "routing": {
            "intent": decision.intent,
            "provider": decision.provider,
            "model": decision.model,
            "key_label": used_key.label,
            "reason": decision.reason,
        },
        "message": _serialize_message(asst_msg),
    }


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await chat_limiter.check(client_rate_key(request, "chat_stream"))
    cfg: Settings = getattr(request.app.state, "settings", default_settings)
    conv, user_settings, history, attached_data = await _prepare_chat_context(db, user, body)

    sel_provider = body.provider or conv.active_provider or user_settings.default_chat_provider
    sel_model = body.model or conv.active_model or user_settings.default_chat_model

    decision = classify_and_route(
        body.message,
        mode=body.mode,
        has_attached_image=attached_data is not None,
        selected_chat_provider=sel_provider,
        selected_chat_model=sel_model,
        default_image_provider=user_settings.default_image_provider,
        default_image_model=user_settings.default_image_model,
        smart_routing=user_settings.smart_routing,
    )

    job_id = str(uuid.uuid4())
    cancel_event = job_registry.register(job_id)

    def _sse(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data)}\n\n"

    async def event_generator():
        try:
            yield _sse("job", {"job_id": job_id, "conversation_id": conv.id})
            yield _sse(
                "routing",
                {
                    "intent": decision.intent,
                    "provider": decision.provider,
                    "model": decision.model,
                    "reason": decision.reason,
                },
            )

            # Handle image intents cleanly inside chat SSE
            if decision.intent in ("image_generation", "image_editing"):
                if decision.requires_paid_confirmation and user_settings.warn_before_paid_generation and not body.confirm_paid:
                    yield _sse(
                        "confirm_paid_image",
                        {
                            "intent": decision.intent,
                            "provider": decision.provider,
                            "model": decision.model,
                            "attached_image_id": body.attached_image_id,
                            "prompt": body.message,
                            "message": (
                                f"Image {decision.intent.replace('image_', '')} requires a Paid API model "
                                f"({decision.provider}/{decision.model}). Confirm to generate now or switch to Image Studio."
                            ),
                        },
                    )
                    yield _sse("done", {"conversation_id": conv.id, "awaiting_confirmation": True})
                    return

                # Execute real image generation/edit inside chat when confirmed
                from app.services.image_service import run_chat_image_action

                user_msg = Message(
                    conversation_id=conv.id,
                    role="user",
                    content=body.message,
                    intent=decision.intent,
                    provider=decision.provider,
                    model=decision.model,
                    attached_image_id=body.attached_image_id,
                    status="completed",
                )
                db.add(user_msg)
                await db.commit()

                gen_record = await run_chat_image_action(
                    db,
                    user=user,
                    conversation_id=conv.id,
                    prompt=body.message,
                    provider=decision.provider,
                    model_id=decision.model,
                    attached_image_id=body.attached_image_id,
                    intent=decision.intent,
                    app_settings=cfg,
                )
                asst_msg = Message(
                    conversation_id=conv.id,
                    role="assistant",
                    content=f"Generated image using `{decision.provider}/{decision.model}`.",
                    intent=decision.intent,
                    provider=decision.provider,
                    model=decision.model,
                    api_key_id=gen_record.api_key_id,
                    generated_image_id=gen_record.id,
                    status="completed",
                )
                db.add(asst_msg)
                await db.commit()
                await db.refresh(asst_msg)
                yield _sse(
                    "image",
                    {
                        "generated_image_id": gen_record.id,
                        "url": f"/api/images/file/generated/{gen_record.id}",
                        "thumb_url": f"/api/images/file/thumb_generated/{gen_record.id}",
                        "download_url": f"/api/images/download/{gen_record.id}",
                        "provider": gen_record.provider,
                        "model": gen_record.model,
                        "width": gen_record.width,
                        "height": gen_record.height,
                        "message_id": asst_msg.id,
                    },
                )
                yield _sse("done", {"conversation_id": conv.id, "message": _serialize_message(asst_msg)})
                return

            model_desc = provider_registry.find_model(decision.provider, decision.model)
            if attached_data and model_desc and not model_desc.supports_vision_input:
                yield _sse(
                    "error",
                    {
                        "error_code": "VISION_UNSUPPORTED",
                        "message": f"Model '{decision.model}' does not support image inputs. Choose a vision-capable model.",
                    },
                )
                return

            user_msg = Message(
                conversation_id=conv.id,
                role="user",
                content=body.message,
                intent=decision.intent,
                provider=decision.provider,
                model=decision.model,
                attached_image_id=body.attached_image_id,
                status="completed",
            )
            db.add(user_msg)
            await db.commit()

            adapter = provider_registry.get(decision.provider)
            chunks_collected: list[str] = []

            async def _stream_runner(api_key: str, key_row):
                nonlocal chunks_collected
                chunks_collected = []
                in_tok = 0
                out_tok = 0
                usage_source = "local_estimate"
                async for ch in adapter.chat_stream(
                    api_key,
                    decision.model,
                    history,
                    system_prompt=decision.system_prompt,
                    temperature=body.temperature,
                    base_url=key_row.base_url,
                    cancel_event=cancel_event,
                ):
                    if await request.is_disconnected():
                        cancel_event.set()
                        break
                    if ch.delta_text:
                        chunks_collected.append(ch.delta_text)
                    if ch.done:
                        in_tok = ch.input_tokens
                        out_tok = ch.output_tokens
                        usage_source = ch.usage_source
                return "".join(chunks_collected), {
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "usage_source": usage_source,
                }

            # Stream chunks progressively while still enforcing failover if pre-stream fails
            # To keep real-time UX and safe failover, try eligible keys cleanly:
            from app.services.key_manager import (
                _record_usage_event,
                _raise_pool_exhausted_error,
                get_eligible_keys,
                refresh_provider_summary,
                resolve_raw_key,
            )
            from datetime import timedelta, timezone, datetime
            import time

            eligible, stats = await get_eligible_keys(
                db, user_id=user.id, provider=decision.provider, model_id=decision.model
            )
            if not eligible:
                _raise_pool_exhausted_error(decision.provider, stats)

            full_text = ""
            used_key = None
            final_meta: dict[str, Any] = {}
            last_exc: ProviderCallError | None = None

            for idx, key_row in enumerate(eligible[:3]):
                raw_key = resolve_raw_key(key_row, cfg)
                if not raw_key:
                    continue
                t0 = time.monotonic()
                emitted_any = False
                local_buf: list[str] = []
                in_tok = 0
                out_tok = 0
                usage_src = "local_estimate"
                try:
                    async for ch in adapter.chat_stream(
                        raw_key,
                        decision.model,
                        history,
                        system_prompt=decision.system_prompt,
                        temperature=body.temperature,
                        base_url=key_row.base_url,
                        cancel_event=cancel_event,
                    ):
                        if await request.is_disconnected():
                            cancel_event.set()
                            break
                        if ch.delta_text:
                            emitted_any = True
                            local_buf.append(ch.delta_text)
                            yield _sse("token", {"delta": ch.delta_text})
                        if ch.done:
                            in_tok = ch.input_tokens
                            out_tok = ch.output_tokens
                            usage_src = ch.usage_source

                    full_text = "".join(local_buf)
                    used_key = key_row
                    final_meta = {
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "usage_source": usage_src,
                        "key_label": key_row.label,
                        "cancelled": cancel_event.is_set(),
                    }
                    await _record_usage_event(
                        db,
                        user_id=user.id,
                        provider=decision.provider,
                        model=decision.model,
                        key_row=key_row,
                        operation="chat_stream",
                        status="cancelled" if cancel_event.is_set() else "success",
                        usage_source=usage_src,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        latency_ms=int((time.monotonic() - t0) * 1000),
                        retries=idx,
                        cancelled=cancel_event.is_set(),
                    )
                    await refresh_provider_summary(db, decision.provider, user.id)
                    break
                except ProviderCallError as exc:
                    last_exc = exc
                    await _record_usage_event(
                        db,
                        user_id=user.id,
                        provider=decision.provider,
                        model=decision.model,
                        key_row=key_row,
                        operation="chat_stream",
                        status="error",
                        usage_source="local_estimate",
                        latency_ms=int((time.monotonic() - t0) * 1000),
                        retries=idx,
                        error_code=exc.error_code,
                    )
                    if exc.key_status_update:
                        key_row.status = exc.key_status_update
                        key_row.status_detail = redact_secrets(exc.message)
                        if exc.key_status_update == "rate_limited":
                            key_row.cooldown_until = datetime.now(timezone.utc) + timedelta(
                                seconds=exc.retry_after_seconds or 15
                            )
                        await db.commit()
                        await refresh_provider_summary(db, decision.provider, user.id)
                    if emitted_any or not exc.failover_eligible:
                        raise exc
                    continue

            if used_key is None:
                if last_exc is not None:
                    raise last_exc
                raise ProviderCallError("ALL_KEYS_EXHAUSTED", "Your available API quota has been exhausted.", http_status=429)

            asst_msg = Message(
                conversation_id=conv.id,
                role="assistant",
                content=full_text,
                intent=decision.intent,
                provider=decision.provider,
                model=decision.model,
                api_key_id=used_key.id,
                status="cancelled" if cancel_event.is_set() else "completed",
                token_usage_json=json.dumps(final_meta),
            )
            db.add(asst_msg)
            conv.active_provider = decision.provider
            conv.active_model = decision.model
            await db.commit()
            await db.refresh(asst_msg)
            yield _sse("usage", final_meta)
            yield _sse("done", {"conversation_id": conv.id, "message": _serialize_message(asst_msg)})

        except ProviderCallError as exc:
            yield _sse(
                "error",
                {
                    "error_code": exc.error_code,
                    "message": redact_secrets(exc.message),
                    "retry_after_seconds": exc.retry_after_seconds,
                    "action": "ADD_NEW_API_KEY" if exc.error_code in ("ALL_KEYS_EXHAUSTED", "NO_KEY_CONFIGURED") else None,
                },
            )
        finally:
            job_registry.unregister(job_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: str,
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cancelled = job_registry.cancel(job_id)
    return {"job_id": job_id, "cancelled": cancelled}
