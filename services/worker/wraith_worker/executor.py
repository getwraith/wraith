"""Execute sources and jobs inside the Python worker boundary.

Target-network access happens only here, through Wraith's anonymity egress.
The Go orchestrator calls the internal API endpoints that invoke these
functions; interactive sample refreshes use ``execute_source`` directly.
"""

from __future__ import annotations

import datetime
import logging
import secrets
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from wraith_worker.egress_resolver import resolve_source_egress
from wraith_worker.extract import ScrapedDocument
from wraith_worker.engine import run_site, validate_script
from wraith_core.errors import DEFAULT_RUN_ERROR, public_error
from wraith_core.items import Item
from wraith_core.models import (
    ItemModel,
    Job,
    JobChannel,
    JobSource,
    OutboxEvent,
    Run,
    RunSource,
    SampleSnapshot,
    Source,
    utcnow,
)
from wraith_core.workflow import load_workflow, run_workflow

logger = logging.getLogger(__name__)


_EGRESS_COUNTERS = ("requests", "failures", "blocked", "challenges", "tor_renews")
_EGRESS_ROUTES = ("by_route", "blocked_by_route", "challenges_by_route")


def _metrics_snapshot(client) -> Dict[str, Any]:
    if client is None or not hasattr(client, "metrics"):
        return {}
    try:
        return client.metrics()
    except Exception:
        return {}


def _metrics_delta(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    if not after:
        return {}
    if not before:
        return after
    delta: Dict[str, Any] = {
        key: max(0, int(after.get(key) or 0) - int(before.get(key) or 0))
        for key in _EGRESS_COUNTERS
    }
    for key in _EGRESS_ROUTES:
        current = after.get(key) or {}
        previous = before.get(key) or {}
        delta[key] = {
            name: max(0, int(value or 0) - int(previous.get(name) or 0))
            for name, value in current.items()
        }
    current_status = after.get("status_counts") or {}
    previous_status = before.get("status_counts") or {}
    delta["status_counts"] = {
        code: max(0, int(count or 0) - int(previous_status.get(code) or 0))
        for code, count in current_status.items()
    }
    requests = delta["requests"]
    delta["block_rate"] = round(delta["blocked"] / requests, 3) if requests else 0.0
    delta["challenge_rate"] = round(delta["challenges"] / requests, 3) if requests else 0.0
    return delta


def _total_metrics(per_source: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    totals: Dict[str, Any] = {key: 0 for key in _EGRESS_COUNTERS}
    for key in _EGRESS_ROUTES:
        totals[key] = {"tor": 0, "proxy": 0, "direct": 0}
    totals["status_counts"] = {}
    for metrics in per_source.values():
        for key in _EGRESS_COUNTERS:
            totals[key] += int(metrics.get(key) or 0)
        for key in _EGRESS_ROUTES:
            for name, value in (metrics.get(key) or {}).items():
                totals[key][name] = int(totals[key].get(name, 0)) + int(value or 0)
        for code, count in (metrics.get("status_counts") or {}).items():
            totals["status_counts"][code] = int(totals["status_counts"].get(code, 0)) + int(count or 0)
    requests = totals["requests"]
    totals["block_rate"] = round(totals["blocked"] / requests, 3) if requests else 0.0
    totals["challenge_rate"] = round(totals["challenges"] / requests, 3) if requests else 0.0
    return totals


def _insert_run(session: Session, run: Run) -> Run:
    """Insert a run once; concurrent duplicate idempotency keys return the winner."""
    try:
        with session.begin_nested():
            session.add(run)
            session.flush()
        return run
    except IntegrityError:
        if run.idempotency_key:
            existing = session.scalar(select(Run).where(Run.idempotency_key == run.idempotency_key))
            if existing is not None:
                return existing
        raise


def _recipe_data(source: Source) -> Dict[str, Any]:
    data, errors = validate_script(source.recipe_yaml)
    if errors:
        raise ValueError("Invalid source recipe: " + "; ".join(errors))
    if not isinstance(data, dict):
        raise ValueError("Source recipe must resolve to an object.")
    return data


def _site_dict(source: Source, recipe: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": source.id,
        "name": source.name,
        "base_url": source.base_url,
        "engine": source.engine,
        "script": source.recipe_yaml,
        "script_data": recipe,
    }


def _documents_to_items(documents: List[ScrapedDocument], source_name: str) -> List[Item]:
    items = []
    for document in documents:
        item = Item.from_scraped(document)
        if not item.source:
            item.source = source_name
        items.append(item)
    return items


def _save_items(
    session: Session, source_id: int, run_id: int, items: List[Item], workspace_id: int = 1
) -> Tuple[int, List[Item]]:
    new_items: List[Item] = []
    seen_urls = set()
    for item in items:
        if not item.url or item.url in seen_urls:
            continue
        seen_urls.add(item.url)
        existing = session.scalar(
            select(ItemModel).where(ItemModel.source_id == source_id, ItemModel.url == item.url)
        )
        if existing is not None:
            continue
        session.add(
            ItemModel(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                url=item.url,
                title=item.title,
                content=item.content,
                published=(item.published or None) and str(item.published)[:100],
                fields=item.fields,
                metadata_json=item.metadata,
            )
        )
        new_items.append(item)
    session.flush()
    return len(new_items), new_items


def _store_sample(session: Session, source: Source, run_id: int, items: List[Item], route: Optional[str], warnings: List[str]) -> None:
    # Keep full content in the sample snapshot so previews evaluate the same
    # text as live job runs. The UI/API slices content only at display time.
    session.add(
        SampleSnapshot(
            workspace_id=getattr(source, "workspace_id", 1) or 1,
            source_id=source.id,
            url=source.base_url,
            items=[item.to_public(content_limit=None) for item in items[:50]],
            route=route,
            warnings=warnings,
        )
    )


def _unique_items(items: List[Item]) -> List[Item]:
    unique: List[Item] = []
    seen = set()
    for item in items:
        if not item.url or item.url in seen:
            continue
        seen.add(item.url)
        unique.append(item)
    return unique


def _existing_job_items(session: Session, job_id: int, source_id: int, source_name: str) -> List[Item]:
    rows = session.scalars(
        select(ItemModel)
        .join(Run, ItemModel.run_id == Run.id)
        .where(Run.job_id == job_id, ItemModel.source_id == source_id)
        .order_by(ItemModel.id.desc())
    ).all()
    items: List[Item] = []
    for row in rows:
        items.append(
            Item.from_mapping(
                {
                    "title": row.title,
                    "url": row.url,
                    "content": row.content or "",
                    "published": row.published,
                    "source": source_name,
                    "fields": row.fields or {},
                    "metadata": row.metadata_json or {},
                }
            )
        )
    return _unique_items(items)


def execute_source(
    session: Session,
    source_id: int,
    *,
    idempotency_key: Optional[str] = None,
    egress=None,
    sample: bool = False,
) -> Run:
    source = session.get(Source, source_id)
    if source is None:
        raise ValueError(f"Source {source_id} not found.")
    if idempotency_key:
        existing = session.scalar(select(Run).where(Run.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
    new_run = Run(
        workspace_id=getattr(source, "workspace_id", 1) or 1,
        kind="source",
        source_id=source.id,
        status="running",
        idempotency_key=idempotency_key,
        started_at=utcnow(),
    )
    run = _insert_run(session, new_run)
    if run is not new_run:
        return run
    client = egress
    try:
        recipe = _recipe_data(source)
        if client is None:
            client = resolve_source_egress(session, source)
        result = run_site(_site_dict(source, recipe), egress=client)
        items = _documents_to_items(result.items, source.name)
        # A sample refresh is a preview cache, not a production run: do not mark
        # these URLs as already collected or the first job run would see nothing.
        source_workspace_id = getattr(source, "workspace_id", 1) or 1
        new_count = 0 if sample else _save_items(session, source.id, run.id, items, source_workspace_id)[0]
        route = getattr(result, "route", None)
        warnings = list(getattr(result, "warnings", []) or [])
        _store_sample(session, source, run.id, items, route, warnings)
        run.status = "success"
        run.route = route
        run.items_found = len(items)
        run.items_new = new_count
        run.items_selected = len(items)
        run.warnings = warnings
        run.finished_at = utcnow()
        session.add(
            RunSource(
                workspace_id=getattr(source, "workspace_id", 1) or 1,
                run_id=run.id,
                source_id=source.id,
                status="success",
                route=route,
                items_found=len(items),
                items_new=new_count,
            )
        )
        source.next_run_at = (
            utcnow() + datetime.timedelta(minutes=source.interval_minutes)
            if source.enabled and source.interval_minutes > 0
            else None
        )
    except Exception as exc:
        logger.warning("Source %s run failed: %s", source_id, exc)
        run.status = "error"
        run.error = public_error(exc, default="The source could not be completed. Check the source and try again.")
        run.finished_at = utcnow()
        session.add(
            RunSource(
                workspace_id=getattr(source, "workspace_id", 1) or 1,
                run_id=run.id,
                source_id=source.id,
                status="error",
                error=run.error,
            )
        )
    metrics = _metrics_snapshot(client)
    if metrics:
        run.egress_metrics = metrics
    session.commit()
    session.refresh(run)
    return run


def _delivery_payload(job: Job, run: Run, items: List[Item]) -> Dict[str, Any]:
    return {
        "event": "job.items",
        "source": "wraith",
        "job": {"id": job.id, "name": job.name},
        "run_id": run.id,
        "items": [item.to_delivery() for item in items],
    }


def execute_job(
    session: Session,
    job_id: int,
    *,
    idempotency_key: Optional[str] = None,
    egress=None,
    reprocess_existing: bool = False,
    proxy_session: Optional[str] = None,
) -> Run:
    job = session.get(Job, job_id)
    if job is None:
        raise ValueError(f"Job {job_id} not found.")
    proxy_session = str(proxy_session or getattr(job, "proxy_session", None) or "rotate").lower()
    if proxy_session not in ("rotate", "sticky"):
        raise ValueError("proxy_session must be rotate or sticky.")
    if idempotency_key:
        existing = session.scalar(select(Run).where(Run.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
    workflow = load_workflow(job.workflow_yaml)
    source_ids = [
        row.source_id
        for row in session.scalars(select(JobSource).where(JobSource.job_id == job.id))
    ]
    channel_ids = [
        row.channel_id
        for row in session.scalars(select(JobChannel).where(JobChannel.job_id == job.id))
    ]
    sources = [session.get(Source, sid) for sid in source_ids]
    sources = [source for source in sources if source is not None]
    job_workspace_id = getattr(job, "workspace_id", 1) or 1
    run = Run(workspace_id=job_workspace_id, kind="job", job_id=job.id, status="running", idempotency_key=idempotency_key, started_at=utcnow())
    existing_run = _insert_run(session, run)
    if existing_run is not run or existing_run.status != "running":
        return existing_run
    all_items: List[Item] = []
    warnings: List[str] = []
    ok_sources = 0
    found = 0
    new = 0
    sticky_clients: Dict[str, Any] = {}
    per_source_metrics: Dict[str, Dict[str, Any]] = {}
    try:
        for source in sources:
            session.refresh(run)
            if run.status == "cancelled":
                run.finished_at = run.finished_at or utcnow()
                session.commit()
                return run
            source_id = source.id
            source_name = source.name
            source_mode = (getattr(source, "egress_mode", None) or "tor").lower()
            client = egress
            before_metrics = _metrics_snapshot(client)
            try:
                with session.begin_nested():
                    recipe = _recipe_data(source)
                    if client is None:
                        scope = f"job:{job.id}:source:{source.id}"
                        if proxy_session == "sticky" and source_mode == "proxies":
                            key = getattr(source, "proxy_selector", "") or ""
                            client = sticky_clients.get(key)
                            if client is None:
                                client = resolve_source_egress(
                                    session, source, sticky=True, isolation_scope=scope
                                )
                                sticky_clients[key] = client
                        else:
                            client = resolve_source_egress(
                                session,
                                source,
                                sticky=False,
                                isolation_scope=scope,
                            )
                    result = run_site(_site_dict(source, recipe), egress=client)
                    items = _unique_items(_documents_to_items(result.items, source_name))
                    new_count, new_items = _save_items(session, source_id, run.id, items, job_workspace_id)
                    session.add(
                        RunSource(
                            workspace_id=job_workspace_id,
                            run_id=run.id,
                            source_id=source_id,
                            status="success",
                            route=getattr(result, "route", None),
                            items_found=len(items),
                            items_new=new_count,
                        )
                    )
                # Scheduled runs stay incremental (only newly stored items) to
                # avoid duplicate daily deliveries. Manual reruns and retries
                # can evaluate every current item, including already-stored ones.
                all_items.extend(items if reprocess_existing else new_items)
                found += len(items)
                new += new_count
                ok_sources += 1
            except Exception as exc:
                message = public_error(exc, default="the source could not be completed.")
                warnings.append(f"{source_name}: {message}")
                session.add(
                    RunSource(
                        workspace_id=job_workspace_id,
                        run_id=run.id,
                        source_id=source_id,
                        status="error",
                        error=message,
                    )
                )
                if reprocess_existing:
                    existing = _existing_job_items(session, job.id, source_id, source_name)
                    if existing:
                        all_items.extend(existing)
                        warnings.append(f"{source_name}: using {len(existing)} existing job items after source failure")
            finally:
                after_metrics = _metrics_snapshot(client)
                if after_metrics:
                    per_source_metrics[str(source_id)] = _metrics_delta(
                        before_metrics, after_metrics
                    )
        session.refresh(run)
        if per_source_metrics:
            run.egress_metrics = {
                "per_source": per_source_metrics,
                "totals": _total_metrics(per_source_metrics),
            }
        if run.status == "cancelled":
            run.finished_at = run.finished_at or utcnow()
            session.commit()
            return run
        processed = run_workflow(workflow, all_items)
        warnings.extend(processed.warnings)
        selected = processed.items
        payload = _delivery_payload(job, run, selected)
        for channel_id in sorted(set(channel_ids)):
            delivery_key = f"job:{job.id}:run:{run.id}:channel:{channel_id}:{secrets.token_hex(6)}"
            session.add(
                OutboxEvent(
                    workspace_id=job_workspace_id,
                    topic="delivery",
                    payload={
                        "channel_id": channel_id,
                        "job_id": job.id,
                        "run_id": run.id,
                        "delivery_key": delivery_key,
                        "mode": job.dispatch_mode,
                        "payload": payload,
                    },
                )
            )
        run.status = "success" if ok_sources == len(sources) and not warnings else ("partial" if ok_sources else "error")
        run.items_found = found
        run.items_new = new
        run.items_selected = len(selected)
        run.selected_items = [item.to_public(content_limit=None) for item in selected[:1000]]
        run.stats = processed.steps
        run.warnings = warnings
        run.finished_at = utcnow()
        job.last_run_at = run.started_at
        job.next_run_at = (
            utcnow() + datetime.timedelta(minutes=job.interval_minutes)
            if job.enabled and job.interval_minutes > 0
            else None
        )
    except Exception as exc:
        logger.exception("Job %s failed", job_id)
        run.status = "error"
        run.error = public_error(exc, default=DEFAULT_RUN_ERROR)
        run.warnings = warnings
        run.finished_at = utcnow()
    session.commit()
    session.refresh(run)
    return run
