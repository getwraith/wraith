"""Job CRUD, preview and run-trigger routes."""
from __future__ import annotations

import datetime
import re
import secrets
from typing import Any, Dict, List, Optional

from fastapi import Body, Depends, FastAPI, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.items import Item
from wraith_core.models import (
    Channel,
    ItemModel,
    Job,
    JobChannel,
    JobRevision,
    JobSource,
    OutboxEvent,
    Run,
    SampleSnapshot,
    Source,
    utcnow,
)
from wraith_core.workflow import WorkflowError, preview_workflow
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_core.workspaces import scoped_get
from wraith_api.presenters import iso, job_out, next_revision, run_out
from wraith_api.schemas import JobIn, JobPatch
from wraith_api.validation import sample_items, workflow_or_400




def register_job_routes(app: FastAPI) -> None:
    @app.get("/api/v1/jobs")
    def list_jobs(session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        jobs = session.scalars(select(Job).where(Job.workspace_id == actor["workspace_id"]).order_by(Job.name)).all()
        return {"jobs": [job_out(job, session) for job in jobs]}

    @app.post("/api/v1/jobs", status_code=201)
    def create_job(
        payload: JobIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("jobs:write", csrf=True)),
    ):
        workflow = workflow_or_400(payload.workflow)
        if payload.dispatch_mode not in ("inherit", "digest", "per_item"):
            raise HTTPException(status_code=400, detail="Unknown dispatch mode.")
        if payload.proxy_session not in ("rotate", "sticky"):
            raise HTTPException(status_code=400, detail="proxy_session must be rotate or sticky.")
        if not payload.name.strip() or len(payload.name) > 100:
            raise HTTPException(status_code=400, detail="Name is required and must be 100 characters or fewer.")
        if session.scalar(select(Job).where(Job.name == payload.name.strip(), Job.workspace_id == actor["workspace_id"])):
            raise HTTPException(status_code=409, detail="A job with that name already exists.")
        sources = session.scalars(select(Source).where(Source.id.in_(payload.source_ids), Source.workspace_id == actor["workspace_id"])).all()
        if len(sources) != len(set(payload.source_ids)):
            raise HTTPException(status_code=400, detail="One or more sources do not exist.")
        channels = session.scalars(select(Channel).where(Channel.id.in_(payload.channel_ids), Channel.workspace_id == actor["workspace_id"])).all()
        if len(channels) != len(set(payload.channel_ids)):
            raise HTTPException(status_code=400, detail="One or more channels do not exist.")
        job = Job(
            workspace_id=actor["workspace_id"],
            name=payload.name.strip(),
            owner_id=actor.get("uid") if isinstance(actor.get("uid"), int) else None,
            description=payload.description[:300],
            enabled=payload.enabled,
            interval_minutes=int(payload.interval_minutes),
            workflow_yaml=payload.workflow,
            dispatch_mode=payload.dispatch_mode,
            proxy_session=payload.proxy_session,
            next_run_at=utcnow() + datetime.timedelta(minutes=int(payload.interval_minutes))
            if payload.interval_minutes and payload.enabled
            else None,
        )
        session.add(job)
        session.flush()
        session.add(
            JobRevision(
                workspace_id=actor["workspace_id"],
                job_id=job.id, revision=1, workflow_yaml=payload.workflow,
                note=payload.note or "Created", author=actor["user"],
            )
        )
        for source_id in sorted(set(payload.source_ids)):
            session.add(JobSource(workspace_id=actor["workspace_id"], job_id=job.id, source_id=source_id))
        for channel_id in sorted(set(payload.channel_ids)):
            session.add(JobChannel(workspace_id=actor["workspace_id"], job_id=job.id, channel_id=channel_id))
        record_audit(session, actor, "job.create", "job", job.id, {"name": job.name, "proxy_session": job.proxy_session})
        session.commit()
        session.refresh(job)
        return {"job": job_out(job, session)}

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("workspace:read"))):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        revisions = session.scalars(
            select(JobRevision).where(JobRevision.job_id == job_id, JobRevision.workspace_id == actor["workspace_id"]).order_by(JobRevision.revision.desc())
        ).all()
        runs = session.scalars(select(Run).where(Run.job_id == job_id, Run.workspace_id == actor["workspace_id"]).order_by(Run.id.desc()).limit(10)).all()
        data = job_out(job, session)
        data["revisions"] = [
            {"revision": rev.revision, "created_at": iso(rev.created_at), "note": rev.note, "author": rev.author, "workflow": rev.workflow_yaml}
            for rev in revisions
        ]
        data["runs"] = [run_out(run, session) for run in runs]
        data["latest_run_id"] = runs[0].id if runs else None
        data["latest_results"] = (runs[0].selected_items or []) if runs else []
        return {"job": data}

    @app.patch("/api/v1/jobs/{job_id}")
    def update_job(
        job_id: int,
        payload: JobPatch,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("jobs:write", csrf=True)),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        workflow_changed = payload.workflow is not None and payload.workflow != job.workflow_yaml
        if payload.workflow is not None:
            workflow_or_400(payload.workflow)
        name = payload.name if payload.name is not None else job.name
        clash = session.scalar(select(Job).where(Job.name == name.strip(), Job.workspace_id == actor["workspace_id"], Job.id != job_id))
        if clash:
            raise HTTPException(status_code=409, detail="A job with that name already exists.")
        job.name = name.strip()
        job.description = (payload.description if payload.description is not None else job.description)[:300]
        job.enabled = payload.enabled if payload.enabled is not None else job.enabled
        job.interval_minutes = int(payload.interval_minutes if payload.interval_minutes is not None else job.interval_minutes)
        job.dispatch_mode = payload.dispatch_mode or job.dispatch_mode
        if job.dispatch_mode not in ("inherit", "digest", "per_item"):
            raise HTTPException(status_code=400, detail="Unknown dispatch mode.")
        if payload.proxy_session is not None:
            if payload.proxy_session not in ("rotate", "sticky"):
                raise HTTPException(status_code=400, detail="proxy_session must be rotate or sticky.")
            job.proxy_session = payload.proxy_session
        if payload.workflow is not None:
            job.workflow_yaml = payload.workflow
            if workflow_changed:
                revision = next_revision(session, JobRevision, JobRevision.job_id, job_id)
                session.add(
                    JobRevision(
                        workspace_id=actor["workspace_id"],
                        job_id=job_id, revision=revision, workflow_yaml=payload.workflow,
                        note=payload.note or "Workflow updated", author=actor["user"],
                    )
                )
        if payload.source_ids is not None:
            sources = session.scalars(select(Source).where(Source.id.in_(payload.source_ids), Source.workspace_id == actor["workspace_id"])).all()
            if len(sources) != len(set(payload.source_ids)):
                raise HTTPException(status_code=400, detail="One or more sources do not exist.")
            session.execute(JobSource.__table__.delete().where(JobSource.job_id == job_id))
            for source_id in sorted(set(payload.source_ids)):
                session.add(JobSource(workspace_id=actor["workspace_id"], job_id=job_id, source_id=source_id))
        if payload.channel_ids is not None:
            channels = session.scalars(select(Channel).where(Channel.id.in_(payload.channel_ids), Channel.workspace_id == actor["workspace_id"])).all()
            if len(channels) != len(set(payload.channel_ids)):
                raise HTTPException(status_code=400, detail="One or more channels do not exist.")
            session.execute(JobChannel.__table__.delete().where(JobChannel.job_id == job_id))
            for channel_id in sorted(set(payload.channel_ids)):
                session.add(JobChannel(workspace_id=actor["workspace_id"], job_id=job_id, channel_id=channel_id))
        job.next_run_at = (
            utcnow() + datetime.timedelta(minutes=job.interval_minutes)
            if job.enabled and job.interval_minutes > 0
            else None
        )
        record_audit(session, actor, "job.update", "job", job.id, {"name": job.name, "proxy_session": job.proxy_session})
        session.commit()
        session.refresh(job)
        return {"job": job_out(job, session)}

    @app.delete("/api/v1/jobs/{job_id}")
    def delete_job(job_id: int, session: Session = Depends(get_session), actor=Depends(require_permission("jobs:write", csrf=True))):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        record_audit(session, actor, "job.delete", "job", job.id, {"name": job.name})
        session.delete(job)
        session.commit()
        return {"ok": True}

    @app.post("/api/v1/jobs/{job_id}/preview")
    def preview_job_workflow(
        job_id: int,
        payload: Dict[str, Any],
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        workflow_source = payload.get("workflow") or job.workflow_yaml
        workflow = workflow_or_400(workflow_source)
        source_ids = [row.source_id for row in session.scalars(select(JobSource).where(JobSource.job_id == job_id, JobSource.workspace_id == actor["workspace_id"]))]
        items: List[Item] = []
        sample_limit = max(1, min(int(payload.get("sample_limit", 100)), 500))
        for source_id in source_ids:
            items.extend(sample_items(session, source_id, sample_limit, actor["workspace_id"]))
        if not items:
            raise HTTPException(status_code=400, detail="No sample data for this job's sources.")
        try:
            result = preview_workflow(workflow, items, payload.get("inputs") or {})
        except WorkflowError as exc:
            raise HTTPException(status_code=400, detail={"errors": exc.errors})
        freshness = {}
        limit_warnings: List[str] = []
        for source_id in source_ids:
            snapshot = session.scalars(
                select(SampleSnapshot).where(SampleSnapshot.source_id == source_id, SampleSnapshot.workspace_id == actor["workspace_id"]).order_by(SampleSnapshot.id.desc()).limit(1)
            ).first()
            available = len(snapshot.items or []) if snapshot else 0
            previewed = min(available, sample_limit)
            if available > previewed:
                limit_warnings.append(
                    f"Preview used the first {previewed} of {available} sampled items for source {source_id}; "
                    "raise sample_limit for full coverage."
                )
            freshness[str(source_id)] = {
                "sample_id": snapshot.id if snapshot else None,
                "created_at": iso(snapshot.created_at) if snapshot and snapshot.created_at else None,
                "item_count": available,
                "previewed_count": previewed,
                "truncated": available > previewed,
            }
        result["warnings"] = [*(result.get("warnings") or []), *limit_warnings]
        return {"ok": True, **result, "sample_freshness": freshness}

    @app.get("/api/v1/jobs/{job_id}/results")
    def get_job_results(
        job_id: int,
        q: Optional[str] = None,
        source_id: Optional[int] = None,
        limit: int = 1000,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        limit = max(1, min(limit, 2000))
        base = (
            select(ItemModel, Source)
            .join(Source, ItemModel.source_id == Source.id, isouter=True)
            .join(Run, ItemModel.run_id == Run.id)
            .where(Run.job_id == job_id, Run.workspace_id == actor["workspace_id"], ItemModel.workspace_id == actor["workspace_id"])
        )
        count_query = (
            select(func.count())
            .select_from(ItemModel)
            .join(Run, ItemModel.run_id == Run.id)
            .where(Run.job_id == job_id, Run.workspace_id == actor["workspace_id"])
        )
        if q and q.strip():
            needle = f"%{q.strip()[:120]}%"
            search = (
                (ItemModel.title.ilike(needle))
                | (ItemModel.content.ilike(needle))
                | (ItemModel.url.ilike(needle))
            )
            base = base.where(search)
            count_query = count_query.where(search)
        if source_id is not None:
            base = base.where(ItemModel.source_id == source_id)
            count_query = count_query.where(ItemModel.source_id == source_id)
        total = int(session.scalar(count_query) or 0)
        rows = session.execute(base.order_by(ItemModel.id.desc()).limit(limit)).all()
        items = [
            {
                "id": item.id,
                "workspace_id": item.workspace_id,
                "source_id": item.source_id,
                "source_name": source.name if source else f"Source {item.source_id}",
                "run_id": item.run_id,
                "title": item.title,
                "url": item.url,
                "content": item.content or "",
                "published": item.published,
                "fields": item.fields or {},
                "fetched_at": iso(item.fetched_at),
            }
            for item, source in rows
        ]
        field_counts: Dict[str, int] = {}
        for item in items:
            for key in (item.get("fields") or {}):
                field_counts[str(key)] = field_counts.get(str(key), 0) + 1
        fields = [
            {"key": key, "count": count}
            for key, count in sorted(field_counts.items(), key=lambda pair: (-pair[1], pair[0]))
        ]
        source_rows = session.execute(
            select(Source.id, Source.name, func.count(ItemModel.id))
            .select_from(ItemModel)
            .join(Source, ItemModel.source_id == Source.id, isouter=True)
            .join(Run, ItemModel.run_id == Run.id)
            .where(Run.job_id == job_id, Run.workspace_id == actor["workspace_id"], ItemModel.workspace_id == actor["workspace_id"])
            .group_by(Source.id, Source.name)
        ).all()
        sources = [
            {"id": source_id_value, "name": source_name or f"Source {source_id_value}", "count": int(count)}
            for source_id_value, source_name, count in sorted(source_rows, key=lambda row: (-int(row[2]), row[1] or ""))
        ]
        return {
            "job": job_out(job, session),
            "items": items,
            "total": total,
            "truncated": total > len(items),
            "fields": fields,
            "sources": sources,
        }

    @app.get("/api/v1/jobs/{job_id}/timeline")
    def get_job_timeline(
        job_id: int,
        days: int = 84,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("workspace:read")),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        days = max(7, min(int(days), 365))
        now = datetime.datetime.now(datetime.timezone.utc)
        since = (now - datetime.timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
        all_runs = session.scalars(
            select(Run).where(Run.job_id == job_id, Run.workspace_id == actor["workspace_id"]).order_by(Run.started_at)
        ).all()
        window_runs = []
        for run in all_runs:
            if run.started_at is None:
                continue
            started = run.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=datetime.timezone.utc)
            started = started.astimezone(datetime.timezone.utc)
            if started >= since:
                window_runs.append((run, started))
        run_ids = [run.id for run, _ in window_runs]
        new_urls_by_run: Dict[int, set] = {}
        if run_ids:
            for run_id, url in session.execute(
                select(ItemModel.run_id, ItemModel.url).where(ItemModel.run_id.in_(run_ids), ItemModel.workspace_id == actor["workspace_id"])
            ).all():
                new_urls_by_run.setdefault(run_id, set()).add(url)
        buckets: Dict[str, Dict[str, int]] = {}
        for run, started in window_runs:
            key = started.date().isoformat()
            bucket = buckets.setdefault(
                key,
                {"selected": 0, "results_new": 0, "results_existing": 0, "found": 0, "new": 0, "runs": 0},
            )
            selected_total = int(run.items_selected or 0)
            selected_items = run.selected_items or []
            if selected_items:
                new_urls = new_urls_by_run.get(run.id, set())
                results_new = sum(
                    1
                    for item in selected_items
                    if isinstance(item, dict) and item.get("url") and item.get("url") in new_urls
                )
            else:
                results_new = min(selected_total, int(run.items_new or 0))
            results_new = max(0, min(selected_total, results_new))
            bucket["selected"] += selected_total
            bucket["results_new"] += results_new
            bucket["results_existing"] += selected_total - results_new
            bucket["found"] += int(run.items_found or 0)
            bucket["new"] += int(run.items_new or 0)
            bucket["runs"] += 1
        points = []
        start_day = since.date()
        for offset in range(days):
            day = (start_day + datetime.timedelta(days=offset)).isoformat()
            bucket = buckets.get(day, {"selected": 0, "results_new": 0, "results_existing": 0, "found": 0, "new": 0, "runs": 0})
            points.append({
                "date": day,
                "results": bucket["selected"],
                "results_new": bucket["results_new"],
                "results_existing": bucket["results_existing"],
                **bucket,
            })
        totals = {
            key: sum(point[key] for point in points)
            for key in ("results", "selected", "results_new", "results_existing", "found", "new", "runs")
        }
        return {"job_id": job_id, "days": days, "since": since.isoformat(), "points": points, "totals": totals}

    @app.post("/api/v1/jobs/{job_id}/run", status_code=202)
    def trigger_job(
        job_id: int,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("jobs:write", csrf=True)),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        reprocess = True
        if isinstance(payload, dict) and "reprocess_existing" in payload:
            value = payload.get("reprocess_existing")
            reprocess = value.strip().lower() in ("1", "true", "yes", "on") if isinstance(value, str) else bool(value)
        proxy_session = None
        if isinstance(payload, dict) and payload.get("proxy_session") is not None:
            proxy_session = str(payload.get("proxy_session")).strip().lower()
            if proxy_session not in ("rotate", "sticky"):
                raise HTTPException(status_code=400, detail="proxy_session must be rotate or sticky.")
        supplied_key = payload.get("idempotency_key") if isinstance(payload, dict) else None
        idempotency_key = f"job:{job_id}:{secrets.token_hex(8)}"
        if supplied_key is not None:
            candidate = str(supplied_key).strip()
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", candidate):
                raise HTTPException(
                    status_code=400,
                    detail="idempotency_key must be 1-120 characters using letters, numbers, dot, dash, underscore or colon.",
                )
            idempotency_key = candidate
        event_payload: Dict[str, Any] = {
            "job_id": job_id,
            "idempotency_key": idempotency_key,
            "reprocess_existing": reprocess,
        }
        if proxy_session:
            event_payload["proxy_session"] = proxy_session
        event = OutboxEvent(workspace_id=actor["workspace_id"], topic="run.job", payload=event_payload)
        session.add(event)
        record_audit(session, actor, "job.run", "job", job_id, {"reprocess_existing": reprocess, **({"proxy_session": proxy_session} if proxy_session else {})})
        session.commit()
        session.refresh(event)
        return {
            "ok": True,
            "outbox_id": event.id,
            "idempotency_key": idempotency_key,
            "status": "queued",
            "reprocess_existing": reprocess,
            **({"proxy_session": proxy_session} if proxy_session else {}),
        }
