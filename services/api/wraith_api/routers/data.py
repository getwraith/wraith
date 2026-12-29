"""Run history, item views, delivery log and queue status routes."""
from __future__ import annotations

import csv
import datetime
import io
import json
import os
import secrets
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.errors import DEFAULT_RUN_ERROR, public_error
from wraith_core.items import Item
from wraith_core.models import (
    Channel,
    Delivery,
    ItemModel,
    Job,
    OutboxEvent,
    Run,
    Source,
    utcnow,
)
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_core.workspaces import scoped_get
from wraith_api.presenters import iso, run_out


def register_data_routes(app: FastAPI) -> None:
    @app.get("/api/v1/runs")
    def list_runs(
        job_id: Optional[int] = None,
        source_id: Optional[int] = None,
        idempotency_key: Optional[str] = None,
        limit: int = 50,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        query = select(Run).where(Run.workspace_id == actor["workspace_id"]).order_by(Run.id.desc()).limit(max(1, min(limit, 200)))
        if job_id is not None:
            query = query.where(Run.job_id == job_id)
        if source_id is not None:
            query = query.where(Run.source_id == source_id)
        if idempotency_key:
            query = query.where(Run.idempotency_key == idempotency_key)
        return {"runs": [run_out(run, session) for run in session.scalars(query)]}

    def _export_response(rows: list, columns: list, fmt: str, filename_base: str, payload: Dict[str, Any]) -> Response:
        if fmt not in ("csv", "json"):
            raise HTTPException(status_code=400, detail="format must be csv or json.")
        if fmt == "json":
            body = json.dumps({**payload, "count": len(rows)}, ensure_ascii=False, default=str)
            return Response(
                body,
                media_type="application/json; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{filename_base}.json"'},
            )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(["" if row.get(col) is None else row.get(col) for col in columns])
        return Response(
            buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename_base}.csv"'},
        )

    @app.get("/api/v1/runs/export")
    def export_runs(
        format: str = "csv",
        job_id: Optional[int] = None,
        source_id: Optional[int] = None,
        limit: int = 1000,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        limit = max(1, min(limit, 10000))
        query = select(Run).where(Run.workspace_id == actor["workspace_id"]).order_by(Run.id.desc()).limit(limit)
        if job_id is not None:
            query = query.where(Run.job_id == job_id)
        if source_id is not None:
            query = query.where(Run.source_id == source_id)
        rows = [
            {
                "id": run.id,
                "kind": run.kind,
                "job_id": run.job_id,
                "source_id": run.source_id,
                "status": run.status,
                "items_found": run.items_found,
                "items_new": run.items_new,
                "items_selected": run.items_selected,
                "items_delivered": run.items_delivered,
                "warnings": json.dumps(
                    [public_error(w, default="A step could not be completed.") for w in (run.warnings or [])],
                    ensure_ascii=False,
                ),
                "error": public_error(run.error, default=DEFAULT_RUN_ERROR) if run.error else None,
                "started_at": iso(run.started_at),
                "finished_at": iso(run.finished_at),
            }
            for run in session.scalars(query)
        ]
        columns = ["id", "kind", "job_id", "source_id", "status", "items_found", "items_new", "items_selected", "items_delivered", "warnings", "error", "started_at", "finished_at"]
        return _export_response(rows, columns, format, "wraith-runs", {"exported_at": iso(utcnow()), "runs": rows})

    @app.get("/api/v1/items/export")
    def export_items(
        format: str = "csv",
        job_id: Optional[int] = None,
        source_id: Optional[int] = None,
        q: Optional[str] = None,
        limit: int = 5000,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        limit = max(1, min(limit, 10000))
        query = (
            select(ItemModel, Source, Run, Job)
            .join(Source, ItemModel.source_id == Source.id, isouter=True)
            .join(Run, ItemModel.run_id == Run.id, isouter=True)
            .join(Job, Run.job_id == Job.id, isouter=True)
            .where(ItemModel.workspace_id == actor["workspace_id"])
            .order_by(ItemModel.id.desc())
            .limit(limit)
        )
        if q and q.strip():
            needle = f"%{q.strip()[:120]}%"
            query = query.where(
                (ItemModel.title.ilike(needle))
                | (ItemModel.content.ilike(needle))
                | (ItemModel.url.ilike(needle))
            )
        if source_id is not None:
            query = query.where(ItemModel.source_id == source_id)
        if job_id is not None:
            query = query.where(Run.job_id == job_id)
        rows = [
            {
                "id": item.id,
                "source_id": item.source_id,
                "source_name": source.name if source else "",
                "run_id": item.run_id,
                "job_id": job.id if job else "",
                "job_name": job.name if job else "",
                "url": item.url,
                "title": item.title,
                "content": item.content or "",
                "published": item.published or "",
                "fields": json.dumps(item.fields or {}, ensure_ascii=False),
                "fetched_at": iso(item.fetched_at) or "",
            }
            for item, source, run, job in session.execute(query).all()
        ]
        columns = ["id", "source_id", "source_name", "run_id", "job_id", "job_name", "url", "title", "content", "published", "fields", "fetched_at"]
        return _export_response(rows, columns, format, "wraith-items", {"exported_at": iso(utcnow()), "items": rows})

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        run = scoped_get(session, Run, run_id, actor["workspace_id"])
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        return {"run": run_out(run, session, include_results=True)}

    @app.post("/api/v1/runs/{run_id}/cancel")
    def cancel_run(run_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("jobs:write", csrf=True))):
        run = scoped_get(session, Run, run_id, actor["workspace_id"])
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        if run.status not in ("running", "queued"):
            raise HTTPException(status_code=409, detail="Only a running or queued run can be cancelled.")
        run.status = "cancelled"
        run.finished_at = utcnow()
        run.warnings = [*(run.warnings or []), f"Cancelled by {actor.get('user') or 'operator'}."]
        record_audit(session, actor, "run.cancel", "run", run.id, {})
        session.commit()
        session.refresh(run)
        return {"ok": True, "run": run_out(run, session)}

    @app.post("/api/v1/runs/{run_id}/retry", status_code=202)
    def retry_run(run_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("jobs:write", csrf=True))):
        run = scoped_get(session, Run, run_id, actor["workspace_id"])
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        if run.job_id:
            topic = "run.job"
            payload = {
                "job_id": run.job_id,
                "idempotency_key": f"job:{run.job_id}:{secrets.token_hex(8)}",
                "reprocess_existing": True,
            }
        elif run.source_id:
            topic = "run.source"
            payload = {"source_id": run.source_id, "idempotency_key": f"source:{run.source_id}:{secrets.token_hex(8)}"}
        else:
            raise HTTPException(status_code=400, detail="This run has no job or source to retry.")
        event = OutboxEvent(workspace_id=actor["workspace_id"], topic=topic, payload=payload)
        session.add(event)
        record_audit(session, actor, "run.retry", "run", run.id, {})
        session.commit()
        session.refresh(event)
        return {"ok": True, "outbox_id": event.id, "status": "queued"}

    @app.get("/api/v1/runs/{run_id}/results/export")
    def export_run_results(
        run_id: int,
        format: str = "csv",
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        run = scoped_get(session, Run, run_id, actor["workspace_id"])
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        items = run.selected_items or []
        field_names = sorted({key for item in items for key in (item.get("fields") or {})})
        columns = ["title", "url", "published", "content", *field_names]
        rows = []
        for item in items:
            fields = item.get("fields") or {}
            row = {"title": item.get("title", ""), "url": item.get("url", ""), "published": item.get("published", ""), "content": item.get("content", "")}
            for key in field_names:
                value = fields.get(key, "")
                row[key] = value if isinstance(value, (str, int, float)) or value is None else json.dumps(value, ensure_ascii=False)
            rows.append(row)
        return _export_response(rows, columns, format, f"run-{run.id}-results", {"run_id": run.id, "items": rows})

    @app.get("/api/v1/items")
    def list_items(
        job_id: Optional[int] = None,
        source_id: Optional[int] = None,
        q: Optional[str] = None,
        limit: int = 100,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        limit = max(1, min(limit, 500))
        query = select(ItemModel).where(ItemModel.workspace_id == actor["workspace_id"])
        if job_id is not None:
            job = scoped_get(session, Job, job_id, actor["workspace_id"])
            if job is None:
                raise HTTPException(status_code=404, detail="Job not found.")
            query = query.join(Run, ItemModel.run_id == Run.id).where(Run.job_id == job_id)
        query = query.order_by(ItemModel.id.desc())
        if q and q.strip():
            needle = f"%{q.strip()[:120]}%"
            query = query.where(
                (ItemModel.title.ilike(needle))
                | (ItemModel.content.ilike(needle))
                | (ItemModel.url.ilike(needle))
            )
        if source_id is not None:
            query = query.where(ItemModel.source_id == source_id)
        rows = session.scalars(query.limit(limit)).all()
        return {
            "items": [
                {
                    "id": row.id,
                    "workspace_id": row.workspace_id,
                    "source_id": row.source_id,
                    "title": row.title,
                    "url": row.url,
                    "content": (row.content or "")[:2000],
                    "published": row.published,
                    "fields": row.fields,
                    "fetched_at": iso(row.fetched_at),
                }
                for row in rows
            ]
        }

    @app.get("/api/v1/items/grouped")
    def list_items_grouped(
        job_id: Optional[int] = None,
        source_id: Optional[int] = None,
        q: Optional[str] = None,
        limit: int = 500,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        limit = max(1, min(limit, 1000))
        query = (
            select(ItemModel, Source, Run, Job)
            .join(Source, ItemModel.source_id == Source.id, isouter=True)
            .join(Run, ItemModel.run_id == Run.id, isouter=True)
            .join(Job, Run.job_id == Job.id, isouter=True)
            .where(ItemModel.workspace_id == actor["workspace_id"])
            .order_by(ItemModel.id.desc())
            .limit(limit)
        )
        if q and q.strip():
            needle = f"%{q.strip()[:120]}%"
            query = query.where(
                (ItemModel.title.ilike(needle))
                | (ItemModel.content.ilike(needle))
                | (ItemModel.url.ilike(needle))
            )
        if source_id is not None:
            query = query.where(ItemModel.source_id == source_id)
        if job_id is not None:
            query = query.where(Run.job_id == job_id)
        rows = session.execute(query).all()

        def item_out(item: ItemModel, source: Optional[Source]) -> Dict[str, Any]:
            return {
                "id": item.id,
                "workspace_id": item.workspace_id,
                "source_id": item.source_id,
                "source_name": source.name if source else f"Source {item.source_id}",
                "run_id": item.run_id,
                "title": item.title,
                "url": item.url,
                "content": (item.content or "")[:1000],
                "published": item.published,
                "fields": item.fields,
                "fetched_at": iso(item.fetched_at),
            }

        groups: Dict[Optional[int], Dict[str, Any]] = {}
        for item, source, run, job in rows:
            job_key = job.id if job else None
            group = groups.setdefault(
                job_key,
                {
                    "job": {
                        "id": job.id,
                        "name": job.name,
                        "description": job.description,
                        "enabled": job.enabled,
                        "interval_minutes": job.interval_minutes,
                    }
                    if job
                    else None,
                    "count": 0,
                    "items": [],
                    "source_map": {},
                    "latest_fetched_at": None,
                },
            )
            group["count"] += 1
            source_entry = group["source_map"].setdefault(
                item.source_id,
                {
                    "id": source.id if source else item.source_id,
                    "name": source.name if source else f"Source {item.source_id}",
                    "count": 0,
                },
            )
            source_entry["count"] += 1
            group["items"].append(item_out(item, source))
            fetched = iso(item.fetched_at)
            if fetched and (not group["latest_fetched_at"] or fetched > group["latest_fetched_at"]):
                group["latest_fetched_at"] = fetched

        result_groups = []
        for group in groups.values():
            sources = sorted(group.pop("source_map").values(), key=lambda entry: (-entry["count"], entry["name"]))
            result_groups.append({**group, "sources": sources})
        # Jobs first, then most recent activity, then item count.
        result_groups.sort(key=lambda entry: entry["count"], reverse=True)
        result_groups.sort(key=lambda entry: entry["latest_fetched_at"] or "", reverse=True)
        result_groups.sort(key=lambda entry: entry["job"] is None)
        return {"total": len(rows), "groups": result_groups, "truncated": len(rows) >= limit}

    def _parse_day(value: Optional[str], *, end: bool = False) -> Optional[datetime.datetime]:
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            if len(raw) == 10:
                parsed = datetime.datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc)
                if end:
                    parsed += datetime.timedelta(days=1)
                return parsed
            parsed = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=datetime.timezone.utc)
            return parsed
        except ValueError:
            raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD or ISO 8601 format.")

    def _delivery_rows(
        session: Session,
        workspace_id: int,
        *,
        job_id: Optional[int] = None,
        channel_id: Optional[int] = None,
        status: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 50,
    ):
        start = _parse_day(date_from)
        end = _parse_day(date_to, end=True)
        if start and end and start >= end:
            raise HTTPException(status_code=400, detail="date_from must be before date_to.")
        query = (
            select(Delivery, Channel.name, Job.name)
            .outerjoin(Channel, Delivery.channel_id == Channel.id)
            .outerjoin(Job, Delivery.job_id == Job.id)
            .where(Delivery.workspace_id == workspace_id)
            .order_by(Delivery.id.desc())
            .limit(max(1, min(limit, 10000)))
        )
        if job_id is not None:
            query = query.where(Delivery.job_id == job_id)
        if channel_id is not None:
            query = query.where(Delivery.channel_id == channel_id)
        if status:
            query = query.where(Delivery.status == status)
        if start:
            query = query.where(Delivery.created_at >= start)
        if end:
            query = query.where(Delivery.created_at < end)
        if q and q.strip():
            needle = f"%{q.strip()[:120]}%"
            query = query.where(
                (Channel.name.ilike(needle))
                | (Job.name.ilike(needle))
                | (Delivery.error.ilike(needle))
                | (Delivery.status.ilike(needle))
                | (Delivery.delivery_key.ilike(needle))
            )
        rows = session.execute(query).all()
        return [
            {
                "id": row.id,
                "workspace_id": row.workspace_id,
                "channel_id": row.channel_id,
                "channel_name": channel_name,
                "job_id": row.job_id,
                "job_name": job_name,
                "run_id": row.run_id,
                "status": row.status,
                "http_status": row.http_status,
                "items": row.items,
                "attempts": int(row.attempts or 0),
                "duration_ms": row.duration_ms,
                "bytes_sent": row.bytes_sent,
                "error": row.error,
                "delivery_key": row.delivery_key,
                "created_at": iso(row.created_at),
                "updated_at": iso(row.updated_at),
            }
            for row, channel_name, job_name in rows
        ]

    @app.get("/api/v1/deliveries")
    def list_deliveries(
        job_id: Optional[int] = None,
        channel_id: Optional[int] = None,
        status: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 50,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        return {
            "deliveries": _delivery_rows(
                session,
                actor["workspace_id"],
                job_id=job_id,
                channel_id=channel_id,
                status=status,
                date_from=date_from,
                date_to=date_to,
                q=q,
                limit=max(1, min(limit, 200)),
            ),
            "filters": {"date_from": date_from, "date_to": date_to, "status": status, "q": q},
        }

    @app.get("/api/v1/deliveries/export")
    def export_deliveries(
        format: str = "csv",
        job_id: Optional[int] = None,
        channel_id: Optional[int] = None,
        status: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 5000,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        rows = _delivery_rows(
            session,
            actor["workspace_id"],
            job_id=job_id,
            channel_id=channel_id,
            status=status,
            date_from=date_from,
            date_to=date_to,
            q=q,
            limit=max(1, min(limit, 10000)),
        )
        columns = [
            "id", "channel_id", "channel_name", "job_id", "job_name", "run_id", "status",
            "http_status", "items", "attempts", "duration_ms", "bytes_sent", "error",
            "delivery_key", "created_at", "updated_at",
        ]
        return _export_response(
            rows,
            columns,
            format,
            "wraith-deliveries",
            {"exported_at": iso(utcnow()), "workspace_id": actor["workspace_id"], "deliveries": rows},
        )

    @app.post("/api/v1/deliveries/{delivery_id}/retry")
    def retry_delivery(
        delivery_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        delivery = scoped_get(session, Delivery, delivery_id, actor["workspace_id"])
        if delivery is None:
            raise HTTPException(status_code=404, detail="Delivery not found.")
        if delivery.status == "ok":
            raise HTTPException(status_code=409, detail="This delivery already succeeded.")
        if not delivery.job_id or not delivery.run_id:
            raise HTTPException(status_code=400, detail="Only job deliveries can be retried.")
        job = scoped_get(session, Job, delivery.job_id, actor["workspace_id"]) if delivery.job_id else None
        run = scoped_get(session, Run, delivery.run_id, actor["workspace_id"]) if delivery.run_id else None
        channel = scoped_get(session, Channel, delivery.channel_id, actor["workspace_id"])
        if job is None or run is None or channel is None:
            raise HTTPException(status_code=400, detail="The related job, run or channel no longer exists.")
        items = [
            Item.from_mapping(raw).to_delivery()
            for raw in (run.selected_items or [])
            if isinstance(raw, dict)
        ]
        delivery_key = delivery.delivery_key or (
            f"job:{job.id}:run:{run.id}:channel:{channel.id}:retry:{secrets.token_hex(4)}"
        )
        delivery.delivery_key = delivery_key
        delivery.status = "pending"
        delivery.error = "Retry queued."
        delivery.updated_at = utcnow()
        event = OutboxEvent(
            workspace_id=actor["workspace_id"],
            topic="delivery",
            payload={
                "channel_id": channel.id,
                "job_id": job.id,
                "run_id": run.id,
                "delivery_key": delivery_key,
                "mode": job.dispatch_mode,
                "payload": {
                    "event": "job.items",
                    "source": "wraith",
                    "job": {"id": job.id, "name": job.name},
                    "run_id": run.id,
                    "items": items,
                },
            },
        )
        session.add(event)
        record_audit(session, actor, "delivery.retry", "delivery", delivery.id, {"channel_id": channel.id, "job_id": job.id})
        session.commit()
        session.refresh(event)
        return {"ok": True, "outbox_id": event.id, "delivery_id": delivery.id, "status": "pending"}

    @app.get("/api/v1/queue/stats")
    def queue_stats(session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        pending = session.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.workspace_id == actor["workspace_id"], OutboxEvent.published_at.is_(None))) or 0
        published = session.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.workspace_id == actor["workspace_id"], OutboxEvent.published_at.is_not(None))) or 0
        river = {}
        river_error = None
        orchestrator = os.getenv("WRAITH_ORCHESTRATOR_INTERNAL_URL", "")
        if orchestrator:
            try:
                import httpx

                response = httpx.get(orchestrator.rstrip("/") + "/queue/health", timeout=2.0)
                if response.status_code == 200:
                    river = response.json()
                else:
                    river_error = f"HTTP {response.status_code}"
            except Exception as exc:
                river_error = f"{type(exc).__name__}: {exc}"
        return {
            "outbox": {"pending": pending, "published": published},
            "river": river,
            "river_error": river_error,
        }
