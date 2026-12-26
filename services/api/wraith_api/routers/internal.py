"""Internal worker/orchestrator endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.models import JobSource, OutboxEvent, utcnow
from wraith_api.deps import require_internal
from wraith_api.presenters import run_out


def register_internal_routes(app: FastAPI, factory) -> None:
    @app.post("/internal/runs/jobs/{job_id}")
    def internal_run_job(
        job_id: int,
        payload: Optional[Dict[str, Any]] = None,
        request: Request = None,
        _=Depends(require_internal),
    ):
        from wraith_worker.executor import execute_job

        key = (payload or {}).get("idempotency_key") if isinstance(payload, dict) else None
        value = (payload or {}).get("reprocess_existing", False) if isinstance(payload, dict) else False
        reprocess = value.strip().lower() in ("1", "true", "yes", "on") if isinstance(value, str) else bool(value)
        proxy_session = (payload or {}).get("proxy_session") if isinstance(payload, dict) else None
        with factory() as session:
            run = execute_job(
                session,
                job_id,
                idempotency_key=key,
                reprocess_existing=reprocess,
                proxy_session=proxy_session,
            )
            return {"ok": run.status != "error", "run": run_out(run, session)}

    @app.post("/internal/runs/sources/{source_id}")
    def internal_run_source(
        source_id: int,
        payload: Optional[Dict[str, Any]] = None,
        request: Request = None,
        _=Depends(require_internal),
    ):
        from wraith_worker.executor import execute_source

        key = (payload or {}).get("idempotency_key") if isinstance(payload, dict) else None
        with factory() as session:
            run = execute_source(session, source_id, idempotency_key=key)
            return {"ok": run.status != "error", "run": run_out(run, session)}

    @app.post("/internal/deliveries")
    def internal_deliver(payload: Dict[str, Any], _=Depends(require_internal)):
        from wraith_worker.delivery import deliver_event

        with factory() as session:
            result = deliver_event(session, payload, secret=app.state.admin.secret)
            return result

    @app.post("/internal/deliveries/batches/release")
    def internal_release_batches(_=Depends(require_internal)):
        from wraith_worker.delivery import release_due_batches

        with factory() as session:
            return release_due_batches(session, secret=app.state.admin.secret)

    @app.post("/internal/channels/secret-reminders")
    def internal_secret_reminders(_=Depends(require_internal)):
        from wraith_worker.delivery import send_secret_expiry_reminders

        with factory() as session:
            return send_secret_expiry_reminders(session)

    @app.post("/internal/auth/verify-token")
    def internal_verify_token(payload: Dict[str, Any], _=Depends(require_internal)):
        from wraith_core.auth import (
            effective_permissions,
            hash_api_token,
            intersect_permissions,
            permissions_for_role,
        )
        from wraith_core.models import ApiToken, User, Workspace, WorkspaceMember
        from wraith_core.workspaces import accessible_workspaces, default_workspace_for, membership_permissions

        raw = str((payload or {}).get("token") or "")
        if not raw.startswith("wraith_pat_"):
            raise HTTPException(status_code=401, detail="Invalid token.")
        with factory() as session:
            token = session.scalar(select(ApiToken).where(ApiToken.token_hash == hash_api_token(raw)))
            if token is None or token.revoked_at is not None:
                raise HTTPException(status_code=401, detail="Invalid token.")
            now = utcnow()
            if token.expires_at is not None:
                expires = token.expires_at
                if expires.tzinfo is None:
                    import datetime as _datetime

                    expires = expires.replace(tzinfo=_datetime.timezone.utc)
                if expires <= now:
                    raise HTTPException(status_code=401, detail="Invalid token.")
            user = session.get(User, token.user_id)
            if user is None or not user.enabled:
                raise HTTPException(status_code=401, detail="Invalid token.")
            workspaces = [ws for ws, _ in accessible_workspaces(session, user)]
            workspace_ids = [ws.id for ws in workspaces]
            target_workspace = None
            if token.workspace_id is not None:
                target_workspace = next((ws for ws in workspaces if ws.id == token.workspace_id), None)
                if target_workspace is None:
                    raise HTTPException(status_code=401, detail="Invalid token.")
            else:
                target_workspace = default_workspace_for(workspaces)
                if target_workspace is None:
                    raise HTTPException(status_code=401, detail="Invalid token.")
            member = session.get(WorkspaceMember, (target_workspace.id, user.id))
            if member is None:
                raise HTTPException(status_code=401, detail="Invalid token.")
            token.last_used_at = now
            session.commit()
            permissions = membership_permissions(member)
            role = member.role
            if token.role_override:
                role = token.role_override
                permissions = intersect_permissions(permissions, permissions_for_role(token.role_override))
            return {
                "ok": True,
                "user": user.username,
                "user_id": user.id,
                "role": role,
                "permissions": permissions,
                "workspace_id": token.workspace_id,
                "active_workspace_id": target_workspace.id,
                "workspace_ids": workspace_ids,
                "workspaces": [{"id": ws.id, "name": ws.name, "slug": ws.slug} for ws in workspaces],
            }

    @app.get("/internal/outbox")
    def internal_outbox(_=Depends(require_internal)):
        with factory() as session:
            events = session.scalars(
                select(OutboxEvent).where(OutboxEvent.published_at.is_(None)).order_by(OutboxEvent.id).limit(100)
            ).all()
            return {
                "events": [
                    {
                        "id": event.id,
                        "workspace_id": event.workspace_id,
                        "topic": event.topic,
                        "payload": event.payload,
                        "attempts": event.attempts,
                    }
                    for event in events
                ]
            }

    @app.post("/internal/outbox/{event_id}/published")
    def mark_outbox_published(event_id: int, _=Depends(require_internal)):
        with factory() as session:
            event = session.get(OutboxEvent, event_id)
            if event is None:
                raise HTTPException(status_code=404, detail="Event not found.")
            event.published_at = utcnow()
            event.attempts += 1
            session.commit()
