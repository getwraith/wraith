"""Delivery destination routes."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.models import Channel
from wraith_core.secrets import encrypt_secret
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_api.schemas import ChannelIn


def register_delivery_routes(app: FastAPI) -> None:
    @app.get("/api/v1/channels")
    def list_channels(session: Session = Depends(get_session), _=Depends(require_permission("workspace:read"))):
        return {
            "channels": [
                {
                    "id": channel.id,
                    "name": channel.name,
                    "type": channel.type,
                    "mode": channel.mode,
                    "enabled": channel.enabled,
                    "url_masked": "••••",
                }
                for channel in session.scalars(select(Channel).order_by(Channel.name))
            ]
        }

    @app.post("/api/v1/channels", status_code=201)
    def create_channel(payload: ChannelIn, session: Session = Depends(get_session), actor=Depends(require_permission("channels:write", csrf=True))):
        from wraith_core.secrets import encrypt_secret

        if payload.type not in ("webhook", "slack", "discord"):
            raise HTTPException(status_code=400, detail="Type must be webhook, slack or discord.")
        if payload.mode not in ("digest", "per_item"):
            raise HTTPException(status_code=400, detail="Mode must be digest or per_item.")
        if not payload.name.strip() or len(payload.name) > 80:
            raise HTTPException(status_code=400, detail="Name is required and must be 80 characters or fewer.")
        if session.scalar(select(Channel).where(Channel.name == payload.name.strip())):
            raise HTTPException(status_code=409, detail="A channel with that name already exists.")
        channel = Channel(
            name=payload.name.strip(),
            type=payload.type,
            url_enc=encrypt_secret(payload.url.strip(), app.state.admin.secret),
            mode=payload.mode,
            enabled=payload.enabled,
        )
        session.add(channel)
        session.flush()
        record_audit(session, actor, "channel.create", "channel", channel.id, {"name": channel.name, "type": channel.type})
        session.commit()
        session.refresh(channel)
        return {"channel": {"id": channel.id, "name": channel.name, "type": channel.type, "mode": channel.mode, "enabled": channel.enabled}}
