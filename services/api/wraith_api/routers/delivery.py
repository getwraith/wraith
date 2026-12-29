"""Delivery destination routes."""
from __future__ import annotations

import datetime
import json
from typing import Any, Dict, Optional

from fastapi import Body, Depends, FastAPI, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.channels import (
    generate_signing_secret,
    mask_channel_url,
    normalize_custom_headers,
    validate_channel_mode,
    validate_channel_type,
    validate_channel_url,
    validate_webhook_template,
)
from wraith_core.models import Channel, JobChannel, utcnow
from wraith_core.secrets import decrypt_secret, encrypt_secret
from wraith_core.workspaces import scoped_get
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_api.presenters import iso
from wraith_api.schemas import ChannelIn, ChannelPatch, SecretRotateIn
from wraith_worker.delivery import deliver_test


def _url_preview(channel: Channel, secret: str) -> str:
    try:
        url = decrypt_secret(channel.url_enc, secret)
        return mask_channel_url(url, channel.type)
    except Exception:
        return "••••"


def _decrypt_headers(channel: Channel, secret: str) -> Dict[str, str]:
    if not channel.headers_enc:
        return {}
    try:
        raw = decrypt_secret(channel.headers_enc, secret)
        parsed = json.loads(raw)
        return {str(key): str(value) for key, value in parsed.items()} if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _channel_public(channel: Channel, app_secret: str, job_count: int | None = None) -> Dict[str, Any]:
    now = utcnow()
    secret_expires = channel.secret_expires_at
    if secret_expires is not None and secret_expires.tzinfo is None:
        secret_expires = secret_expires.replace(tzinfo=datetime.timezone.utc)
    previous_expires = channel.previous_secret_expires_at
    if previous_expires is not None and previous_expires.tzinfo is None:
        previous_expires = previous_expires.replace(tzinfo=datetime.timezone.utc)
    data: Dict[str, Any] = {
        "id": channel.id,
        "workspace_id": channel.workspace_id,
        "name": channel.name,
        "owner_id": channel.owner_id,
        "type": channel.type,
        "mode": channel.mode,
        "enabled": bool(channel.enabled),
        "url_masked": _url_preview(channel, app_secret),
        "has_signing_secret": bool(channel.signing_secret_enc),
        "has_previous_signing_secret": bool(channel.previous_signing_secret_enc and (previous_expires is None or previous_expires > now)),
        "signing_secret_expires_at": iso(channel.secret_expires_at),
        "previous_secret_expires_at": iso(channel.previous_secret_expires_at),
        "secret_rotated_at": iso(channel.secret_rotated_at),
        "secret_reminder_at": iso(channel.secret_reminder_at),
        "secret_expiring_soon": bool(secret_expires is not None and now <= secret_expires <= now + datetime.timedelta(days=7)),
        "secret_expired": bool(secret_expires is not None and secret_expires <= now),
        "has_custom_headers": bool(channel.headers_enc),
        "header_names": sorted(_decrypt_headers(channel, app_secret).keys()),
        "template": channel.template or "",
        "digest_window_start": channel.digest_window_start,
        "digest_window_end": channel.digest_window_end,
        "batch_window_minutes": int(channel.batch_window_minutes or 0),
        "rate_limit_per_minute": int(channel.rate_limit_per_minute or 0),
        "last_status": channel.last_status,
        "last_error": channel.last_error,
        "last_delivery_at": iso(channel.last_delivery_at),
        "last_success_at": iso(channel.last_success_at),
        "last_failure_at": iso(channel.last_failure_at),
        "last_test_at": iso(channel.last_test_at),
        "last_test_ok": channel.last_test_ok,
        "created_at": iso(channel.created_at),
        "updated_at": iso(channel.updated_at),
    }
    if job_count is not None:
        data["job_count"] = int(job_count)
    return data


def _clean_name(value: str) -> str:
    name = str(value or "").strip()
    if not name or len(name) > 80:
        raise HTTPException(status_code=400, detail="Name is required and must be 80 characters or fewer.")
    return name


def _validate_delivery_settings(
    *,
    digest_window_start: Optional[int],
    digest_window_end: Optional[int],
    batch_window_minutes: int,
    rate_limit_per_minute: int,
    channel_type: str,
) -> None:
    for label, value in (("Digest window start", digest_window_start), ("Digest window end", digest_window_end)):
        if value is not None and (int(value) < 0 or int(value) > 1439):
            raise HTTPException(status_code=400, detail=f"{label} must be between 0 and 1439 minutes (UTC).")
    if (digest_window_start is None) != (digest_window_end is None):
        raise HTTPException(status_code=400, detail="Set both digest window start and end, or leave both blank.")
    if digest_window_start is not None and digest_window_end is not None and int(digest_window_start) == int(digest_window_end):
        raise HTTPException(status_code=400, detail="Digest window start and end must differ.")
    if int(batch_window_minutes) < 0 or int(batch_window_minutes) > 1440:
        raise HTTPException(status_code=400, detail="Batch window must be between 0 and 1440 minutes.")
    if int(rate_limit_per_minute) < 0 or int(rate_limit_per_minute) > 10000:
        raise HTTPException(status_code=400, detail="Rate limit must be between 0 and 10000 deliveries per minute.")


def register_delivery_routes(app: FastAPI) -> None:
    app_secret = lambda: app.state.admin.secret  # noqa: E731 - reads current test/config secret

    @app.get("/api/v1/channels")
    def list_channels(session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        counts = dict(
            session.execute(
                select(JobChannel.channel_id, func.count())
                .where(JobChannel.workspace_id == actor["workspace_id"])
                .group_by(JobChannel.channel_id)
            ).all()
        )
        channels = session.scalars(select(Channel).where(Channel.workspace_id == actor["workspace_id"]).order_by(Channel.name)).all()
        return {
            "channels": [
                _channel_public(channel, app_secret(), int(counts.get(channel.id, 0)))
                for channel in channels
            ]
        }

    @app.post("/api/v1/channels", status_code=201)
    def create_channel(
        payload: ChannelIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        try:
            channel_type = validate_channel_type(payload.type)
            mode = validate_channel_mode(payload.mode)
            url = validate_channel_url(payload.url, channel_type)
            headers = normalize_custom_headers(payload.headers)
            template = validate_webhook_template(payload.template)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        _validate_delivery_settings(
            digest_window_start=payload.digest_window_start,
            digest_window_end=payload.digest_window_end,
            batch_window_minutes=payload.batch_window_minutes,
            rate_limit_per_minute=payload.rate_limit_per_minute,
            channel_type=channel_type,
        )
        name = _clean_name(payload.name)
        if session.scalar(select(Channel).where(Channel.name == name, Channel.workspace_id == actor["workspace_id"])):
            raise HTTPException(status_code=409, detail="A channel with that name already exists.")
        signing_secret = generate_signing_secret() if channel_type == "webhook" else None
        now = utcnow()
        secret_expires_at = None
        if signing_secret and payload.secret_expires_days:
            days = max(1, min(int(payload.secret_expires_days), 3650))
            secret_expires_at = now + datetime.timedelta(days=days)
        channel = Channel(
            workspace_id=actor["workspace_id"],
            name=name,
            owner_id=actor.get("uid") if isinstance(actor.get("uid"), int) else None,
            type=channel_type,
            url_enc=encrypt_secret(url, app_secret()),
            signing_secret_enc=encrypt_secret(signing_secret, app_secret()) if signing_secret else None,
            secret_expires_at=secret_expires_at,
            secret_rotated_at=now if signing_secret else None,
            headers_enc=encrypt_secret(json.dumps(headers, ensure_ascii=False), app_secret()) if headers else None,
            template=template,
            digest_window_start=payload.digest_window_start,
            digest_window_end=payload.digest_window_end,
            batch_window_minutes=int(payload.batch_window_minutes),
            rate_limit_per_minute=int(payload.rate_limit_per_minute),
            mode=mode,
            enabled=bool(payload.enabled),
        )
        session.add(channel)
        session.flush()
        record_audit(
            session,
            actor,
            "channel.create",
            "channel",
            channel.id,
            {"name": channel.name, "type": channel.type, "mode": channel.mode},
        )
        session.commit()
        session.refresh(channel)
        body: Dict[str, Any] = {"channel": _channel_public(channel, app_secret())}
        if signing_secret:
            body["signing_secret"] = signing_secret
        return body

    @app.patch("/api/v1/channels/{channel_id}")
    def update_channel(
        channel_id: int,
        payload: ChannelPatch,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = scoped_get(session, Channel, channel_id, actor["workspace_id"])
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        fields = payload.model_fields_set
        new_type = channel.type
        new_mode = channel.mode
        new_name = channel.name
        new_url = None
        new_secret: str | None = None
        new_headers: Optional[Dict[str, str]] = None
        headers_changed = "headers" in fields
        new_template = channel.template
        template_changed = "template" in fields
        new_digest_start = channel.digest_window_start
        new_digest_end = channel.digest_window_end
        new_batch = int(channel.batch_window_minutes or 0)
        new_rate = int(channel.rate_limit_per_minute or 0)
        try:
            if "type" in fields and payload.type is not None:
                new_type = validate_channel_type(payload.type)
            if "mode" in fields and payload.mode is not None:
                new_mode = validate_channel_mode(payload.mode)
            if "name" in fields and payload.name is not None:
                new_name = _clean_name(payload.name)
            if "url" in fields and payload.url is not None:
                new_url = validate_channel_url(payload.url, new_type)
            elif new_type != channel.type and channel.url_enc:
                try:
                    existing_url = decrypt_secret(channel.url_enc, app_secret())
                except Exception as exc:
                    raise ValueError("This channel's saved destination could not be read. Re-save its URL.") from exc
                validate_channel_url(existing_url, new_type)
            if headers_changed:
                new_headers = normalize_custom_headers(payload.headers)
            if template_changed:
                new_template = validate_webhook_template(payload.template)
            if "digest_window_start" in fields:
                new_digest_start = payload.digest_window_start
            if "digest_window_end" in fields:
                new_digest_end = payload.digest_window_end
            if "batch_window_minutes" in fields and payload.batch_window_minutes is not None:
                new_batch = int(payload.batch_window_minutes)
            if "rate_limit_per_minute" in fields and payload.rate_limit_per_minute is not None:
                new_rate = int(payload.rate_limit_per_minute)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        _validate_delivery_settings(
            digest_window_start=new_digest_start,
            digest_window_end=new_digest_end,
            batch_window_minutes=new_batch,
            rate_limit_per_minute=new_rate,
            channel_type=new_type,
        )
        if new_name != channel.name and session.scalar(
            select(Channel).where(Channel.name == new_name, Channel.workspace_id == actor["workspace_id"], Channel.id != channel.id)
        ):
            raise HTTPException(status_code=409, detail="A channel with that name already exists.")
        channel.name = new_name
        channel.type = new_type
        channel.mode = new_mode
        if new_url is not None:
            channel.url_enc = encrypt_secret(new_url, app_secret())
        if headers_changed:
            channel.headers_enc = encrypt_secret(json.dumps(new_headers or {}, ensure_ascii=False), app_secret()) if new_headers else None
        if template_changed:
            channel.template = new_template
        channel.digest_window_start = new_digest_start
        channel.digest_window_end = new_digest_end
        channel.batch_window_minutes = new_batch
        channel.rate_limit_per_minute = new_rate
        if "enabled" in fields and payload.enabled is not None:
            channel.enabled = bool(payload.enabled)
        if "secret_expires_days" in fields and payload.secret_expires_days is not None:
            days = max(1, min(int(payload.secret_expires_days), 3650))
            channel.secret_expires_at = utcnow() + datetime.timedelta(days=days)
            channel.secret_reminder_at = None
        if new_type == "webhook" and not channel.signing_secret_enc:
            new_secret = generate_signing_secret()
            channel.signing_secret_enc = encrypt_secret(new_secret, app_secret())
            channel.secret_rotated_at = utcnow()
        elif new_type != "webhook":
            channel.signing_secret_enc = None
            channel.previous_signing_secret_enc = None
            channel.previous_secret_expires_at = None
            channel.secret_expires_at = None
            channel.secret_reminder_at = None
        record_audit(
            session,
            actor,
            "channel.update",
            "channel",
            channel.id,
            {
                "name": channel.name,
                "type": channel.type,
                "mode": channel.mode,
                "enabled": channel.enabled,
                "url_changed": new_url is not None,
                "headers_changed": headers_changed,
                "template_changed": template_changed,
            },
        )
        session.commit()
        session.refresh(channel)
        body: Dict[str, Any] = {"channel": _channel_public(channel, app_secret())}
        if new_secret:
            body["signing_secret"] = new_secret
        return body

    @app.delete("/api/v1/channels/{channel_id}")
    def delete_channel(
        channel_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = scoped_get(session, Channel, channel_id, actor["workspace_id"])
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        record_audit(session, actor, "channel.delete", "channel", channel.id, {"name": channel.name})
        session.delete(channel)
        session.commit()
        return {"ok": True}

    @app.post("/api/v1/channels/{channel_id}/test")
    def test_channel(
        channel_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = scoped_get(session, Channel, channel_id, actor["workspace_id"])
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        try:
            result = deliver_test(session, channel_id, secret=app_secret())
        except ValueError as exc:
            message = str(exc)
            if "decrypt" in message.lower():
                message = "This channel's saved destination could not be read. Re-save its URL."
            raise HTTPException(status_code=400, detail=message)
        record_audit(
            session,
            actor,
            "channel.test",
            "channel",
            channel.id,
            {"ok": bool(result.get("ok")), "status": result.get("status")},
        )
        session.commit()
        return result

    @app.post("/api/v1/channels/{channel_id}/rotate-secret")
    def rotate_channel_secret(
        channel_id: int,
        payload: Optional[SecretRotateIn] = Body(default=None),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = scoped_get(session, Channel, channel_id, actor["workspace_id"])
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        if channel.type != "webhook":
            raise HTTPException(status_code=400, detail="Only generic webhook channels use a signing secret.")
        options = payload or SecretRotateIn()
        now = utcnow()
        previous_expires = channel.previous_secret_expires_at
        if previous_expires is not None and previous_expires.tzinfo is None:
            previous_expires = previous_expires.replace(tzinfo=datetime.timezone.utc)
        if channel.previous_signing_secret_enc and previous_expires is not None and previous_expires > now and not options.force:
            raise HTTPException(status_code=409, detail="A previous signing secret is still inside its overlap window. Wait for it to expire or rotate with force=true.")
        overlap_hours = max(0, min(int(options.overlap_hours), 24 * 30))
        if channel.signing_secret_enc and overlap_hours > 0:
            channel.previous_signing_secret_enc = channel.signing_secret_enc
            channel.previous_secret_expires_at = now + datetime.timedelta(hours=overlap_hours)
        else:
            channel.previous_signing_secret_enc = None
            channel.previous_secret_expires_at = None
        signing_secret = generate_signing_secret()
        channel.signing_secret_enc = encrypt_secret(signing_secret, app_secret())
        channel.secret_rotated_at = now
        channel.secret_reminder_at = None
        if options.expires_days is not None:
            days = max(1, min(int(options.expires_days), 3650))
            channel.secret_expires_at = now + datetime.timedelta(days=days)
        record_audit(
            session,
            actor,
            "channel.rotate_secret",
            "channel",
            channel.id,
            {"name": channel.name, "overlap_hours": overlap_hours, "previous_secret_expires_at": iso(channel.previous_secret_expires_at)},
        )
        session.commit()
        session.refresh(channel)
        return {
            "ok": True,
            "signing_secret": signing_secret,
            "previous_secret_expires_at": iso(channel.previous_secret_expires_at),
            "signing_secret_expires_at": iso(channel.secret_expires_at),
            "channel": _channel_public(channel, app_secret()),
        }
