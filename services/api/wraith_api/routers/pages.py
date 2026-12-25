"""Page inspection, recipe validation and workflow preview routes."""
from __future__ import annotations

from typing import Any, Dict, List

import yaml
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.items import Item
from wraith_core.errors import public_error
from wraith_core.workflow import WorkflowError, preview_workflow, validate_workflow
from wraith_worker.engine import validate_script
from wraith_api.deps import get_session, require_permission
from wraith_api.schemas import InspectDomIn, ProbeRecipeIn, WorkflowPreviewIn, WorkflowValidateIn
from wraith_worker.egress_resolver import resolve_egress_mode
from wraith_api.validation import sample_items, workflow_or_400


def register_page_routes(app: FastAPI) -> None:
    def _egress(session: Session, mode: str):
        try:
            return resolve_egress_mode(session, mode or "tor")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=public_error(exc, default="The selected access mode is not available right now."))

    def _page_error(exc: Exception):
        message = str(exc)
        category = getattr(exc, "category", None)
        if not category:
            low = message.lower()
            if "403" in low or "refused" in low:
                category = "blocked"
            elif "timed out" in low or "timeout" in low:
                category = "timeout"
            elif "rendered" in low or "playwright" in low:
                category = "browser_render_failed"
            elif "not allowed" in low or "unsafe" in low:
                category = "blocked"
            else:
                category = "unreachable"
        raise HTTPException(status_code=400, detail={"message": message, "error_type": category})

    @app.post("/api/v1/pages/fetch")
    def page_fetch(payload: Dict[str, Any], session: Session = Depends(get_session), _=Depends(require_permission("pages:inspect"))):
        from wraith_worker.pages import fetch_page

        try:
            return fetch_page(
                str(payload.get("url") or ""),
                include_html=bool(payload.get("include_html", False)),
                max_chars=int(payload.get("max_chars", 8000)),
                egress=_egress(session, str(payload.get("egress_mode") or "tor")),
            )
        except ValueError as exc:
            _page_error(exc)

    @app.post("/api/v1/pages/render")
    def page_render(payload: Dict[str, Any], session: Session = Depends(get_session), _=Depends(require_permission("pages:inspect"))):
        from wraith_worker.pages import browser_render

        try:
            return browser_render(
                str(payload.get("url") or ""),
                wait_ms=int(payload.get("wait_ms", 1500)),
                include_html=bool(payload.get("include_html", True)),
                max_chars=int(payload.get("max_chars", 8000)),
                egress=_egress(session, str(payload.get("egress_mode") or "tor")),
            )
        except ValueError as exc:
            _page_error(exc)

    @app.post("/api/v1/pages/analyze")
    def page_analyze(payload: Dict[str, Any], session: Session = Depends(get_session), _=Depends(require_permission("pages:inspect"))):
        from wraith_worker.inspect import suggest_recipe
        from wraith_worker.pages import fetch_page

        html = str(payload.get("html") or "")
        url = str(payload.get("url") or "")
        egress = _egress(session, str(payload.get("egress_mode") or "tor"))
        if not html.strip():
            if not url:
                raise HTTPException(status_code=400, detail="Provide url or html.")
            try:
                page = fetch_page(url, include_html=True, max_chars=1000, egress=egress)
            except ValueError as exc:
                _page_error(exc)
            html = page.get("html") or ""
            url = page.get("final_url") or url
        suggestion = suggest_recipe(html, url or "https://example.com/")
        return {
            **suggestion,
            "script": yaml.safe_dump(suggestion["recipe"], sort_keys=False, allow_unicode=True, default_flow_style=None),
            "url": url,
            "route": getattr(egress, "last_route", None),
        }

    @app.post("/api/v1/recipes/probe")
    def recipe_probe(payload: ProbeRecipeIn, session: Session = Depends(get_session), _=Depends(require_permission("pages:inspect"))):
        from wraith_worker.engine import run_site, validate_script

        try:
            data, errors = validate_script(payload.recipe)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid recipe: {exc}")
        if errors:
            raise HTTPException(status_code=400, detail={"message": "Invalid recipe: " + "; ".join(errors), "error_type": "validation_error"})
        if payload.engine not in ("http", "browser"):
            raise HTTPException(status_code=400, detail={"message": "Engine must be http or browser.", "error_type": "validation_error"})
        target = str(payload.url or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail={"message": "URL is required.", "error_type": "validation_error"})
        egress = _egress(session, payload.egress_mode)
        from wraith_worker.errors import ScriptError

        try:
            result = run_site(
                {"id": 0, "name": "Probe", "base_url": target, "engine": payload.engine, "script": payload.recipe, "script_data": data},
                egress=egress,
            )
        except ScriptError as exc:
            raise HTTPException(status_code=400, detail={"message": public_error(exc, default="The recipe could not be run against that URL. Check the target and try again."), "error_type": "recipe_error"})
        except Exception:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "The recipe could not be run against that URL. Check the target and try again.",
                    "error_type": "unreachable",
                },
            )
        public_items = []
        for document in result.items[:20]:
            item = document if isinstance(document, Item) else Item.from_scraped(document)
            public_items.append(item.to_public(content_limit=None))
        return {
            "ok": True,
            "count": len(result.items),
            "route": result.route,
            "warnings": result.warnings,
            "items": public_items,
        }

    @app.post("/api/v1/pages/inspect")
    def page_inspect(payload: InspectDomIn, session: Session = Depends(get_session), _=Depends(require_permission("pages:inspect"))):
        from wraith_worker.extract import parse_html
        from wraith_worker.pages import browser_render, fetch_page

        egress = _egress(session, payload.egress_mode)
        try:
            if payload.render:
                page = browser_render(payload.url, wait_ms=payload.wait_ms, include_html=True, max_chars=800, egress=egress)
            else:
                page = fetch_page(payload.url, include_html=True, max_chars=800, egress=egress)
        except ValueError as exc:
            _page_error(exc)
        soup = parse_html(page.get("html") or "")
        try:
            nodes = soup.select(payload.selector)
        except Exception as exc:
            raise HTTPException(status_code=400, detail={"message": f"Invalid selector: {exc}", "error_type": "validation_error"})
        elements = []
        for node in nodes[:25]:
            elements.append({
                "tag": node.name,
                "classes": list(node.get("class") or [])[:6],
                "id": node.get("id") or "",
                "text": " ".join(node.get_text(" ", strip=True).split())[:500],
                "html": str(node)[:1500],
            })
        return {"url": page.get("final_url") or payload.url, "selector": payload.selector, "count": len(nodes), "route": page.get("route"), "elements": elements}

    @app.post("/api/v1/recipes/validate")
    def recipe_validate(payload: Dict[str, Any], _=Depends(require_permission("pages:inspect"))):
        recipe = payload.get("recipe")
        if isinstance(recipe, (dict, list)):
            recipe = yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True, default_flow_style=None)
        if not isinstance(recipe, str) or not recipe.strip():
            raise HTTPException(status_code=400, detail="Recipe is required.")
        try:
            data, errors = validate_script(recipe)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid recipe: {exc}")
        return {"ok": not errors, "errors": errors, "recipe": data}

    # -- workflows ----------------------------------------------------
    @app.post("/api/v1/workflows/validate")
    def validate_workflow_endpoint(payload: WorkflowValidateIn, _=Depends(require_permission("pages:inspect"))):
        errors = validate_workflow(payload.workflow)
        return {"ok": not errors, "errors": errors}

    @app.post("/api/v1/workflows/preview")
    def preview_workflow_endpoint(
        payload: WorkflowPreviewIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("pages:inspect")),
    ):
        workflow = workflow_or_400(payload.workflow)
        items: List[Item] = []
        missing: List[int] = []
        from wraith_core.models import Source
        for source_id in payload.source_ids:
            if session.get(Source, source_id) is None or session.get(Source, source_id).workspace_id != actor["workspace_id"]:
                raise HTTPException(status_code=404, detail="Source not found.")
            rows = sample_items(session, source_id, payload.sample_limit, actor["workspace_id"])
            if not rows:
                missing.append(source_id)
            items.extend(rows)
        if not items:
            raise HTTPException(
                status_code=400,
                detail="No sample data for the selected sources. Refresh a source sample first.",
            )
        try:
            result = preview_workflow(workflow, items, payload.inputs)
        except WorkflowError as exc:
            raise HTTPException(status_code=400, detail={"errors": exc.errors})
        from wraith_core.models import SampleSnapshot
        freshness = {}
        limit_warnings: List[str] = []
        for source_id in payload.source_ids:
            snapshot = session.scalars(
                select(SampleSnapshot).where(SampleSnapshot.source_id == source_id, SampleSnapshot.workspace_id == actor["workspace_id"]).order_by(SampleSnapshot.id.desc()).limit(1)
            ).first()
            available = len(snapshot.items or []) if snapshot else 0
            previewed = min(available, payload.sample_limit)
            if available > previewed:
                limit_warnings.append(
                    f"Preview used the first {previewed} of {available} sampled items for source {source_id}; "
                    "raise sample_limit for full coverage."
                )
            freshness[str(source_id)] = {
                "sample_id": snapshot.id if snapshot else None,
                "created_at": snapshot.created_at.isoformat() if snapshot and snapshot.created_at else None,
                "item_count": available,
                "previewed_count": previewed,
                "truncated": available > previewed,
            }
        result["warnings"] = [*(result.get("warnings") or []), *limit_warnings]
        return {"ok": True, **result, "missing_source_samples": missing, "sample_freshness": freshness}
