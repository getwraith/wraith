"""Request validation helpers shared by API routers."""
from __future__ import annotations

import os
from typing import Any, List

import yaml
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.items import Item
from wraith_core.models import ItemModel, SampleSnapshot
from wraith_core.workflow import WorkflowError, load_workflow, validate_workflow
from wraith_worker.engine import validate_script


def validate_recipe(recipe: str) -> None:
    if not isinstance(recipe, str) or not recipe.strip():
        raise HTTPException(status_code=400, detail="Recipe is empty.")
    try:
        data, errors = validate_script(recipe)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid recipe: {exc}")
    if errors:
        raise HTTPException(status_code=400, detail="Invalid recipe: " + "; ".join(errors))
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Recipe must resolve to an object.")


def validate_source_fields(name, base_url, engine, interval, egress_mode="tor", proxy_selector="") -> None:
    errors = []
    if egress_mode not in ("tor", "proxies", "direct"):
        errors.append("Egress mode must be tor, proxies or direct.")
    if egress_mode == "direct" and os.getenv("ALLOW_DIRECT_EGRESS", "1") not in ("1", "true", "yes", "on"):
        errors.append("Direct egress is disabled on this server.")
    if not name or len(name) > 100:
        errors.append("Name is required and must be 100 characters or fewer.")
    if not base_url or not str(base_url).startswith(("http://", "https://")):
        errors.append("Base URL must start with http:// or https://.")
    if engine not in ("http", "browser"):
        errors.append("Engine must be http or browser.")
    if len(str(proxy_selector or "")) > 120:
        errors.append("Proxy selector must be 120 characters or fewer.")
    try:
        interval = int(interval)
        if interval < 0 or interval > 10080:
            errors.append("Interval must be between 0 and 10080 minutes.")
    except (TypeError, ValueError):
        errors.append("Interval must be a number of minutes.")
    if errors:
        raise HTTPException(status_code=400, detail=" ".join(errors))


def workflow_or_400(source: str):
    try:
        return load_workflow(source)
    except WorkflowError as exc:
        raise HTTPException(status_code=400, detail={"errors": exc.errors})


def sample_items(session: Session, source_id: int, limit: int, workspace_id: int | None = None) -> List[Item]:
    query = select(SampleSnapshot).where(SampleSnapshot.source_id == source_id)
    if workspace_id is not None:
        query = query.where(SampleSnapshot.workspace_id == workspace_id)
    snapshot = session.scalars(
        query.order_by(SampleSnapshot.id.desc()).limit(1)
    ).first()
    if snapshot is None:
        return []
    items: List[Item] = []
    for raw in (snapshot.items or [])[:limit]:
        item = Item.from_mapping(raw)
        # Older snapshots stored content truncated at 2,000 characters. When the
        # same URL exists in stored items with a longer matching prefix, hydrate
        # preview evaluation with the full stored content without altering fields.
        if item.url and len(item.content or "") == 2000:
            stored = session.scalar(
                select(ItemModel).where(
                    ItemModel.source_id == source_id,
                    ItemModel.url == item.url,
                    *([ItemModel.workspace_id == workspace_id] if workspace_id is not None else []),
                )
            )
            if (
                stored is not None
                and len(stored.content or "") > 2000
                and (stored.content or "").startswith(item.content or "")
            ):
                item.content = stored.content
        items.append(item)
    return items
