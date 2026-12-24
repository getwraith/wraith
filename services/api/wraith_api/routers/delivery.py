"""Delivery destination routes."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.channels import (
    generate_signing_secret,
    validate_channel_mode,
    validate_channel_type,
    validate_channel_url,
)
from wraith_core.models import Channel, JobChannel
from wraith_core.secrets import decrypt_secret, encrypt_secret, mask_webhook
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_api.presenters import iso
from wraith_api.schemas import ChannelIn, ChannelPatch
from wraith_worker.delivery import deliver_test


def _url_preview(channel: Channel, secret: str) -> str:
    try:
        return mask_webhook(decrypt_secret(channel.url_enc, secret))
    except Exception:
        return "••••"


def _channel_public(channel: Channel, app_secret: str, job_count: int | None = None) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": channel.id,
        "name": channel.name,
        "owner_id": channel.owner_id,
        "type": channel.type,
        "mode": channel.mode,
        "enabled": bool(channel.enabled),
        "url_masked": _url_preview(channel, app_secret),
        "has_signing_secret": bool(channel.signing_secret_enc),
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


def register_delivery_routes(app: FastAPI) -> None:
    app_secret = lambda: app.state.admin.secret  # noqa: E731 - reads current test/config secret

    @app.get("/api/v1/channels")
    def list_channels(session: Session = Depends(get_session), _=Depends(require_permission("workspace:read"))):
        counts = dict(
            session.execute(
                select(JobChannel.channel_id, func.count()).group_by(JobChannel.channel_id)
            ).all()
        )
        channels = session.scalars(select(Channel).order_by(Channel.name)).all()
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
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        name = _clean_name(payload.name)
        if session.scalar(select(Channel).where(Channel.name == name)):
            raise HTTPException(status_code=409, detail="A channel with that name already exists.")
        signing_secret = generate_signing_secret() if channel_type == "webhook" else None
        channel = Channel(
            name=name,
            owner_id=actor.get("uid") if isinstance(actor.get("uid"), int) else None,
            type=channel_type,
            url_enc=encrypt_secret(url, app_secret()),
            signing_secret_enc=encrypt_secret(signing_secret, app_secret()) if signing_secret else None,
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
        channel = session.get(Channel, channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        fields = payload.model_fields_set
        new_type = channel.type
        new_mode = channel.mode
        new_name = channel.name
        new_url = None
        new_secret: str | None = None
        try:
            if "type" in fields and payload.type is not None:
                new_type = validate_channel_type(payload.type)
            if "mode" in fields and payload.mode is not None:
                new_mode = validate_channel_mode(payload.mode)
            if "name" in fields and payload.name is not None:
                new_name = _clean_name(payload.name)
            if "url" in fields and payload.url is not None:
                new_url = validate_channel_url(payload.url, new_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if new_name != channel.name and session.scalar(
            select(Channel).where(Channel.name == new_name, Channel.id != channel.id)
        ):
            raise HTTPException(status_code=409, detail="A channel with that name already exists.")
        channel.name = new_name
        channel.type = new_type
        channel.mode = new_mode
        if new_url is not None:
            channel.url_enc = encrypt_secret(new_url, app_secret())
        if "enabled" in fields and payload.enabled is not None:
            channel.enabled = bool(payload.enabled)
        if new_type == "webhook" and not channel.signing_secret_enc:
            new_secret = generate_signing_secret()
            channel.signing_secret_enc = encrypt_secret(new_secret, app_secret())
        elif new_type != "webhook":
            channel.signing_secret_enc = None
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
        channel = session.get(Channel, channel_id)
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
        channel = session.get(Channel, channel_id)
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
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = session.get(Channel, channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        if channel.type != "webhook":
            raise HTTPException(status_code=400, detail="Only generic webhook channels use a signing secret.")
        signing_secret = generate_signing_secret()
        channel.signing_secret_enc = encrypt_secret(signing_secret, app_secret())
        record_audit(session, actor, "channel.rotate_secret", "channel", channel.id, {"name": channel.name})
        session.commit()
        session.refresh(channel)
        return {"ok": True, "signing_secret": signing_secret, "channel": _channel_public(channel, app_secret())}
