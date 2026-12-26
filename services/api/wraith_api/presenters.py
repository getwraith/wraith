"""Response presenters shared by API routers."""
from __future__ import annotations

import datetime
from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.errors import DEFAULT_RUN_ERROR, public_error
from wraith_core.models import Job, JobChannel, JobSource, Run, RunSource, Source


def iso(value: Optional[datetime.datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.isoformat()


def source_out(source: Source) -> Dict[str, Any]:
    return {
        "id": source.id,
        "workspace_id": getattr(source, "workspace_id", 1),
        "name": source.name,
        "owner_id": getattr(source, "owner_id", None),
        "base_url": source.base_url,
        "engine": source.engine,
        "egress_mode": getattr(source, "egress_mode", "tor") or "tor",
        "proxy_selector": getattr(source, "proxy_selector", "") or "",
        "enabled": source.enabled,
        "interval_minutes": source.interval_minutes,
        "recipe": source.recipe_yaml,
        "created_at": iso(source.created_at),
        "updated_at": iso(source.updated_at),
        "next_run_at": iso(source.next_run_at),
    }


def job_out(job: Job, session: Session) -> Dict[str, Any]:
    source_ids = [row.source_id for row in session.scalars(select(JobSource).where(JobSource.job_id == job.id))]
    channel_ids = [row.channel_id for row in session.scalars(select(JobChannel).where(JobChannel.job_id == job.id))]
    latest = session.scalars(
        select(Run).where(Run.job_id == job.id).order_by(Run.id.desc()).limit(1)
    ).first()
    return {
        "id": job.id,
        "workspace_id": getattr(job, "workspace_id", 1),
        "name": job.name,
        "owner_id": getattr(job, "owner_id", None),
        "description": job.description,
        "enabled": job.enabled,
        "interval_minutes": job.interval_minutes,
        "workflow": job.workflow_yaml,
        "dispatch_mode": job.dispatch_mode,
        "proxy_session": getattr(job, "proxy_session", "rotate") or "rotate",
        "source_ids": source_ids,
        "channel_ids": channel_ids,
        "created_at": iso(job.created_at),
        "updated_at": iso(job.updated_at),
        "next_run_at": iso(job.next_run_at),
        "last_run_at": iso(job.last_run_at),
        "latest_run": run_out(latest, session) if latest else None,
    }


def run_out(run: Optional[Run], session: Session, *, include_results: bool = False) -> Optional[Dict[str, Any]]:
    if run is None:
        return None
    sources = [
        {
            "source_id": row.source_id,
            "status": row.status,
            "route": row.route,
            "items_found": row.items_found,
            "items_new": row.items_new,
            "error": public_error(row.error, default=DEFAULT_RUN_ERROR) if row.error else None,
        }
        for row in session.scalars(select(RunSource).where(RunSource.run_id == run.id))
    ]
    return {
        "id": run.id,
        "workspace_id": getattr(run, "workspace_id", 1),
        "kind": run.kind,
        "source_id": run.source_id,
        "job_id": run.job_id,
        "status": run.status,
        "route": run.route,
        "items_found": run.items_found,
        "items_new": run.items_new,
        "items_selected": run.items_selected,
        "items_delivered": run.items_delivered,
        "stats": run.stats,
        "egress_metrics": getattr(run, "egress_metrics", None) or {},
        "selected_items_count": len(run.selected_items or []),
        **({"selected_items": run.selected_items or []} if include_results else {}),
        "warnings": [
            public_error(warning, default="A step could not be completed.")
            for warning in (run.warnings or [])
        ],
        "error": public_error(run.error, default=DEFAULT_RUN_ERROR) if run.error else None,
        "idempotency_key": run.idempotency_key,
        "started_at": iso(run.started_at),
        "finished_at": iso(run.finished_at),
        "sources": sources,
    }


def next_revision(session: Session, model, parent_field, parent_id: int) -> int:
    current = session.scalar(
        select(func.max(model.revision)).where(parent_field == parent_id)
    )
    return int(current or 0) + 1
