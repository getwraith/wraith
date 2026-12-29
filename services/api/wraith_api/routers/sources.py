"""Source, recipe sample and source-run routes."""
from __future__ import annotations

import datetime
import secrets
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.errors import public_error
from wraith_core.models import (
    OutboxEvent,
    SampleSnapshot,
    Source,
    SourceRevision,
    utcnow,
)
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_core.workspaces import scoped_get
from wraith_api.presenters import iso, next_revision, source_out
from wraith_api.schemas import SourceIn, SourcePatch
from wraith_api.validation import validate_recipe, validate_source_fields

SAMPLE_ITEMS_LIMIT = 50


def register_source_routes(app: FastAPI) -> None:
    @app.get("/api/v1/sources")
    def list_sources(session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        sources = session.scalars(select(Source).where(Source.workspace_id == actor["workspace_id"]).order_by(Source.name)).all()
        return {"sources": [source_out(source) for source in sources]}

    @app.post("/api/v1/sources", status_code=201)
    def create_source(
        payload: SourceIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("sources:write", csrf=True)),
    ):
        validate_recipe(payload.recipe)
        selector = (payload.proxy_selector or "").strip()
        validate_source_fields(payload.name, payload.base_url, payload.engine, payload.interval_minutes, payload.egress_mode, selector)
        if session.scalar(select(Source).where(Source.name == payload.name.strip(), Source.workspace_id == actor["workspace_id"])):
            raise HTTPException(status_code=409, detail="A source with that name already exists.")
        source = Source(
            workspace_id=actor["workspace_id"],
            name=payload.name.strip(),
            owner_id=actor.get("uid") if isinstance(actor.get("uid"), int) else None,
            base_url=payload.base_url.strip(),
            engine=payload.engine,
            egress_mode=payload.egress_mode,
            proxy_selector=selector,
            enabled=payload.enabled,
            interval_minutes=int(payload.interval_minutes),
            recipe_yaml=payload.recipe,
            next_run_at=utcnow() + datetime.timedelta(minutes=int(payload.interval_minutes))
            if payload.interval_minutes and payload.enabled
            else None,
        )
        session.add(source)
        session.flush()
        session.add(
            SourceRevision(
                workspace_id=actor["workspace_id"],
                source_id=source.id,
                revision=1,
                recipe_yaml=payload.recipe,
                note=payload.note or "Created",
                author=actor["user"],
            )
        )
        record_audit(session, actor, "source.create", "source", source.id, {"name": source.name, "egress_mode": source.egress_mode, "proxy_selector": source.proxy_selector})
        session.commit()
        session.refresh(source)
        return {"source": source_out(source)}

    @app.get("/api/v1/sources/{source_id}")
    def get_source(source_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        revisions = session.scalars(
            select(SourceRevision)
            .where(SourceRevision.source_id == source_id, SourceRevision.workspace_id == actor["workspace_id"])
            .order_by(SourceRevision.revision.desc())
        ).all()
        snapshot = session.scalars(
            select(SampleSnapshot)
            .where(SampleSnapshot.source_id == source_id, SampleSnapshot.workspace_id == actor["workspace_id"])
            .order_by(SampleSnapshot.id.desc())
            .limit(1)
        ).first()
        return {
            "source": source_out(source),
            "revisions": [
                {
                    "revision": rev.revision,
                    "created_at": iso(rev.created_at),
                    "note": rev.note,
                    "author": rev.author,
                    "recipe": rev.recipe_yaml,
                }
                for rev in revisions
            ],
            "sample": {
                "id": snapshot.id,
                "created_at": iso(snapshot.created_at),
                "count": len(snapshot.items or []),
                "items": (snapshot.items or [])[:SAMPLE_ITEMS_LIMIT],
                "route": snapshot.route,
                "warnings": snapshot.warnings,
            }
            if snapshot
            else None,
        }

    @app.patch("/api/v1/sources/{source_id}")
    def update_source(
        source_id: int,
        payload: SourcePatch,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("sources:write", csrf=True)),
    ):
        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        name = payload.name if payload.name is not None else source.name
        base_url = payload.base_url if payload.base_url is not None else source.base_url
        engine = payload.engine if payload.engine is not None else source.engine
        egress_mode = payload.egress_mode if payload.egress_mode is not None else getattr(source, "egress_mode", "tor")
        proxy_selector = (
            payload.proxy_selector
            if payload.proxy_selector is not None
            else getattr(source, "proxy_selector", "")
        )
        proxy_selector = str(proxy_selector or "").strip()
        interval = payload.interval_minutes if payload.interval_minutes is not None else source.interval_minutes
        recipe = payload.recipe if payload.recipe is not None else source.recipe_yaml
        validate_source_fields(name, base_url, engine, interval, egress_mode, proxy_selector)
        if payload.recipe is not None:
            validate_recipe(recipe)
        clash = session.scalar(select(Source).where(Source.name == name.strip(), Source.workspace_id == actor["workspace_id"], Source.id != source_id))
        if clash:
            raise HTTPException(status_code=409, detail="A source with that name already exists.")
        recipe_changed = recipe != source.recipe_yaml
        source.name = name.strip()
        source.base_url = base_url.strip()
        source.engine = engine
        source.egress_mode = egress_mode
        source.proxy_selector = proxy_selector
        source.interval_minutes = int(interval)
        source.enabled = payload.enabled if payload.enabled is not None else source.enabled
        source.recipe_yaml = recipe
        source.next_run_at = (
            utcnow() + datetime.timedelta(minutes=int(interval))
            if source.enabled and int(interval) > 0
            else None
        )
        if recipe_changed:
            revision = next_revision(session, SourceRevision, SourceRevision.source_id, source_id)
            session.add(
                SourceRevision(
                    workspace_id=actor["workspace_id"],
                    source_id=source_id,
                    revision=revision,
                    recipe_yaml=recipe,
                    note=payload.note or "Recipe updated",
                    author=actor["user"],
                )
            )
        record_audit(session, actor, "source.update", "source", source.id, {"name": source.name, "egress_mode": source.egress_mode, "proxy_selector": source.proxy_selector})
        session.commit()
        session.refresh(source)
        return {"source": source_out(source)}

    @app.delete("/api/v1/sources/{source_id}")
    def delete_source(source_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("sources:write", csrf=True))):
        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        record_audit(session, actor, "source.delete", "source", source.id, {"name": source.name})
        session.delete(source)
        session.commit()
        return {"ok": True}

    @app.post("/api/v1/sources/{source_id}/sample")
    def save_sample(
        source_id: int,
        payload: Dict[str, Any],
        session: Session = Depends(get_session),
        actor=Depends(require_permission("sources:write", csrf=True)),
    ):
        """Internal/operator helper to store a sample snapshot for previews."""
        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        items = payload.get("items") or []
        snapshot = SampleSnapshot(
            workspace_id=actor["workspace_id"],
            source_id=source_id,
            url=str(payload.get("url") or source.base_url),
            items=items,
            route=payload.get("route"),
            warnings=payload.get("warnings") or [],
        )
        session.add(snapshot)
        session.commit()
        session.refresh(snapshot)
        return {"sample": {"id": snapshot.id, "count": len(items), "created_at": iso(snapshot.created_at)}}

    @app.post("/api/v1/sources/{source_id}/sample/refresh")
    def refresh_source_sample(
        source_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("sources:write", csrf=True)),
        x_worker_token: Optional[str] = Header(default=None),
    ):
        from wraith_worker.executor import execute_source

        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        run = execute_source(session, source_id, sample=True)
        if run.status == "error":
            raise HTTPException(status_code=502, detail="The source sample could not be refreshed right now.")
        record_audit(session, actor, "source.sample_refresh", "source", source_id, {"run_id": run.id})
        snapshot = session.scalars(
            select(SampleSnapshot)
            .where(SampleSnapshot.source_id == source_id, SampleSnapshot.workspace_id == actor["workspace_id"])
            .order_by(SampleSnapshot.id.desc())
            .limit(1)
        ).first()
        return {
            "ok": True,
            "run_id": run.id,
            "route": run.route,
            "count": len(snapshot.items or []) if snapshot else 0,
            "items": (snapshot.items or [])[:SAMPLE_ITEMS_LIMIT] if snapshot else [],
            "warnings": run.warnings,
        }

    @app.post("/api/v1/sources/{source_id}/egress/check")
    def check_source_egress(source_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        from wraith_worker.egress_resolver import resolve_egress_mode

        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        mode = getattr(source, "egress_mode", None) or "tor"
        try:
            scope = f"source:{source.id}" if mode == "tor" else None
            client = resolve_egress_mode(
                session,
                mode,
                proxy_selector=getattr(source, "proxy_selector", "") or "",
                isolation_scope=scope,
            )
            route = client.select_route()
            return {
                "ok": True,
                "egress_mode": mode,
                "proxy_selector": getattr(source, "proxy_selector", "") or "",
                "route_kind": route.kind,
                "route": route.label if route.kind != "proxy" else "proxy",
            }
        except Exception as exc:
            return {"ok": False, "egress_mode": mode, "error": public_error(exc, default="The selected access mode is not available right now.")}

    @app.post("/api/v1/sources/{source_id}/run", status_code=202)
    def trigger_source(source_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("sources:write", csrf=True))):
        if scoped_get(session, Source, source_id, actor["workspace_id"]) is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        event = OutboxEvent(
            workspace_id=actor["workspace_id"],
            topic="run.source",
            payload={"source_id": source_id, "idempotency_key": f"source:{source_id}:{secrets.token_hex(8)}"},
        )
        session.add(event)
        record_audit(session, actor, "source.run", "source", source_id, {})
        session.commit()
        session.refresh(event)
        return {"ok": True, "outbox_id": event.id, "status": "queued"}
