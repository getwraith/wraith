"""Per-resource duplicate and workspace-transfer actions for sources, jobs and channels."""
from __future__ import annotations

import datetime
from typing import Any, Dict, Optional

from fastapi import Body, Depends, FastAPI, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.channels import generate_signing_secret
from wraith_core.models import (
    Channel,
    Delivery,
    DeliveryBatch,
    ItemModel,
    Job,
    JobChannel,
    JobRevision,
    JobSource,
    Run,
    RunSource,
    SampleSnapshot,
    Source,
    SourceRevision,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from wraith_core.secrets import encrypt_secret
from wraith_core.workspaces import (
    DEFAULT_WORKSPACE_ID,
    membership_permissions,
    scoped_get,
    workspace_owner_id,
)
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_api.presenters import job_out, source_out
from wraith_api.routers.delivery import _channel_public


def _copy_name(existing: str, suffix: str, max_len: int) -> str:
    base = f"{existing} {suffix}"
    if len(base) <= max_len:
        return base
    return (existing[: max_len - len(suffix) - 1].rstrip() + " " + suffix)[:max_len]


def _name_available(session: Session, model, name: str, workspace_id: int) -> bool:
    return session.scalar(select(model).where(model.workspace_id == workspace_id, model.name == name)) is None


def _next_copy_name(session: Session, model, name: str, workspace_id: int, max_len: int) -> str:
    candidate = _copy_name(name, "(copy)", max_len)
    if _name_available(session, model, candidate, workspace_id):
        return candidate
    for index in range(2, 1000):
        candidate = _copy_name(name, f"(copy {index})", max_len)
        if _name_available(session, model, candidate, workspace_id):
            return candidate
    raise HTTPException(status_code=409, detail="Could not allocate a unique copy name.")


def _clean_requested_name(value: Optional[str], fallback: str, max_len: int) -> str:
    name = str(value or "").strip()
    if not name:
        return fallback
    if len(name) > max_len:
        raise HTTPException(status_code=400, detail=f"Name must be {max_len} characters or fewer.")
    return name


def _target_workspace(session: Session, actor: Dict[str, Any], workspace_id: int) -> Workspace:
    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Target workspace not found.")
    if workspace.archived_at is not None:
        raise HTTPException(status_code=409, detail="The target workspace is archived.")
    return workspace


def _require_target_permissions(session: Session, actor: Dict[str, Any], workspace: Workspace, permissions: list[str]) -> None:
    if actor.get("internal") and not actor.get("actor_authenticated"):
        return
    uid = actor.get("uid")
    member = session.get(WorkspaceMember, (workspace.id, uid)) if isinstance(uid, int) else None
    if member is None:
        raise HTTPException(status_code=403, detail="You do not have access to the target workspace.")
    granted = membership_permissions(member)
    for permission in permissions:
        if permission not in granted:
            raise HTTPException(status_code=403, detail=f"Missing permission in target workspace: {permission}.")


def _target_owner(session: Session, actor: Dict[str, Any], workspace: Workspace) -> Optional[int]:
    uid = actor.get("uid")
    if isinstance(uid, int) and session.get(WorkspaceMember, (workspace.id, uid)) is not None:
        return uid
    return workspace_owner_id(session, workspace)


def _clone_source(session: Session, source: Source, workspace_id: int, name: str, owner_id: Optional[int], actor_name: str) -> Source:
    clone = Source(
        workspace_id=workspace_id,
        name=name,
        owner_id=owner_id,
        base_url=source.base_url,
        engine=source.engine,
        egress_mode=source.egress_mode,
        proxy_selector=source.proxy_selector,
        enabled=source.enabled,
        interval_minutes=source.interval_minutes,
        recipe_yaml=source.recipe_yaml,
        created_at=utcnow(),
        updated_at=utcnow(),
        next_run_at=(utcnow() + datetime.timedelta(minutes=source.interval_minutes)) if source.enabled and source.interval_minutes > 0 else None,
    )
    session.add(clone)
    session.flush()
    revisions = session.scalars(select(SourceRevision).where(SourceRevision.source_id == source.id).order_by(SourceRevision.revision)).all()
    if revisions:
        for revision in revisions:
            session.add(SourceRevision(
                workspace_id=workspace_id,
                source_id=clone.id,
                revision=revision.revision,
                recipe_yaml=revision.recipe_yaml,
                note=revision.note,
                author=actor_name,
                created_at=revision.created_at,
            ))
    else:
        session.add(SourceRevision(workspace_id=workspace_id, source_id=clone.id, revision=1, recipe_yaml=clone.recipe_yaml, note="Copied", author=actor_name))
    latest_sample = session.scalars(
        select(SampleSnapshot).where(SampleSnapshot.source_id == source.id).order_by(SampleSnapshot.id.desc()).limit(1)
    ).first()
    if latest_sample is not None:
        session.add(SampleSnapshot(
            workspace_id=workspace_id,
            source_id=clone.id,
            source_revision=latest_sample.source_revision,
            url=latest_sample.url,
            items=list(latest_sample.items or []),
            route=latest_sample.route,
            warnings=list(latest_sample.warnings or []),
            created_at=latest_sample.created_at,
        ))
    return clone


def _clone_channel(session: Session, channel: Channel, workspace_id: int, name: str, owner_id: Optional[int], app_secret: str) -> Channel:
    now = utcnow()
    signing_secret = generate_signing_secret() if channel.type == "webhook" else None
    clone = Channel(
        workspace_id=workspace_id,
        name=name,
        owner_id=owner_id,
        type=channel.type,
        url_enc=channel.url_enc,
        signing_secret_enc=encrypt_secret(signing_secret, app_secret) if signing_secret else None,
        secret_rotated_at=now if signing_secret else None,
        headers_enc=channel.headers_enc,
        template=channel.template,
        digest_window_start=channel.digest_window_start,
        digest_window_end=channel.digest_window_end,
        batch_window_minutes=int(channel.batch_window_minutes or 0),
        rate_limit_per_minute=int(channel.rate_limit_per_minute or 0),
        mode=channel.mode,
        enabled=bool(channel.enabled),
        created_at=now,
        updated_at=now,
    )
    session.add(clone)
    session.flush()
    return clone


def _clone_job(
    session: Session,
    job: Job,
    workspace_id: int,
    name: str,
    owner_id: Optional[int],
    actor_name: str,
    source_ids: list[int],
    channel_ids: list[int],
) -> Job:
    clone = Job(
        workspace_id=workspace_id,
        name=name,
        owner_id=owner_id,
        description=job.description,
        enabled=job.enabled,
        interval_minutes=job.interval_minutes,
        workflow_yaml=job.workflow_yaml,
        dispatch_mode=job.dispatch_mode,
        proxy_session=job.proxy_session,
        created_at=utcnow(),
        updated_at=utcnow(),
        next_run_at=(utcnow() + datetime.timedelta(minutes=job.interval_minutes)) if job.enabled and job.interval_minutes > 0 else None,
    )
    session.add(clone)
    session.flush()
    revisions = session.scalars(select(JobRevision).where(JobRevision.job_id == job.id).order_by(JobRevision.revision)).all()
    if revisions:
        for revision in revisions:
            session.add(JobRevision(
                workspace_id=workspace_id,
                job_id=clone.id,
                revision=revision.revision,
                workflow_yaml=revision.workflow_yaml,
                note=revision.note,
                author=actor_name,
                created_at=revision.created_at,
            ))
    else:
        session.add(JobRevision(workspace_id=workspace_id, job_id=clone.id, revision=1, workflow_yaml=clone.workflow_yaml, note="Copied", author=actor_name))
    for source_id in sorted(set(source_ids)):
        session.add(JobSource(workspace_id=workspace_id, job_id=clone.id, source_id=source_id))
    for channel_id in sorted(set(channel_ids)):
        session.add(JobChannel(workspace_id=workspace_id, job_id=clone.id, channel_id=channel_id))
    return clone


def register_resource_action_routes(app: FastAPI) -> None:
    app_secret = lambda: app.state.admin.secret  # noqa: E731

    # -- sources -----------------------------------------------------
    @app.post("/api/v1/sources/{source_id}/duplicate", status_code=201)
    def duplicate_source(
        source_id: int,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("sources:write", csrf=True)),
    ):
        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        fallback = _next_copy_name(session, Source, source.name, actor["workspace_id"], 100)
        name = _clean_requested_name((payload or {}).get("name"), fallback, 100)
        if not _name_available(session, Source, name, actor["workspace_id"]):
            raise HTTPException(status_code=409, detail="A source with that name already exists.")
        clone = _clone_source(session, source, actor["workspace_id"], name, actor.get("uid") if isinstance(actor.get("uid"), int) else None, actor["user"])
        record_audit(session, actor, "source.duplicate", "source", clone.id, {"from_source_id": source.id, "name": clone.name})
        session.commit()
        session.refresh(clone)
        return {"source": source_out(clone)}

    @app.post("/api/v1/sources/{source_id}/transfer")
    def transfer_source(
        source_id: int,
        payload: Dict[str, Any] = Body(...),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("sources:write", csrf=True)),
    ):
        source = scoped_get(session, Source, source_id, actor["workspace_id"])
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found.")
        try:
            target_id = int(payload.get("workspace_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="workspace_id is required.")
        if target_id == source.workspace_id:
            raise HTTPException(status_code=400, detail="The source is already in that workspace.")
        target = _target_workspace(session, actor, target_id)
        _require_target_permissions(session, actor, target, ["sources:write"])
        if not _name_available(session, Source, source.name, target.id):
            raise HTTPException(status_code=409, detail="A source with that name already exists in the target workspace.")
        attached = session.scalar(select(JobSource).where(JobSource.source_id == source.id).limit(1))
        if attached is not None:
            raise HTTPException(status_code=409, detail="Detach this source from its jobs before transferring it.")
        old_workspace_id = source.workspace_id
        old_owner_id = source.owner_id
        source_runs = session.scalars(select(Run).where(Run.kind == "source", Run.source_id == source.id, Run.workspace_id == old_workspace_id)).all()
        source_run_ids = [run.id for run in source_runs]
        source.workspace_id = target.id
        source.owner_id = _target_owner(session, actor, target)
        for model in (SourceRevision, SampleSnapshot, ItemModel):
            for row in session.scalars(select(model).where(model.source_id == source.id, model.workspace_id == old_workspace_id)).all():
                row.workspace_id = target.id
        for run in source_runs:
            run.workspace_id = target.id
        if source_run_ids:
            for row in session.scalars(select(RunSource).where(RunSource.run_id.in_(source_run_ids), RunSource.workspace_id == old_workspace_id)).all():
                row.workspace_id = target.id
        session.flush()
        record_audit(session, {**actor, "workspace_id": old_workspace_id}, "source.transfer_out", "source", source.id, {"to_workspace_id": target.id, "name": source.name})
        record_audit(session, {**actor, "workspace_id": target.id}, "source.transfer_in", "source", source.id, {"from_workspace_id": old_workspace_id, "name": source.name, "previous_owner_id": old_owner_id})
        session.commit()
        session.refresh(source)
        return {"ok": True, "source": source_out(source), "from_workspace_id": old_workspace_id, "to_workspace_id": target.id}

    # -- jobs --------------------------------------------------------
    @app.post("/api/v1/jobs/{job_id}/duplicate", status_code=201)
    def duplicate_job(
        job_id: int,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("jobs:write", csrf=True)),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        fallback = _next_copy_name(session, Job, job.name, actor["workspace_id"], 100)
        name = _clean_requested_name((payload or {}).get("name"), fallback, 100)
        if not _name_available(session, Job, name, actor["workspace_id"]):
            raise HTTPException(status_code=409, detail="A job with that name already exists.")
        source_ids = [row.source_id for row in session.scalars(select(JobSource).where(JobSource.job_id == job.id))]
        channel_ids = [row.channel_id for row in session.scalars(select(JobChannel).where(JobChannel.job_id == job.id))]
        clone = _clone_job(session, job, actor["workspace_id"], name, actor.get("uid") if isinstance(actor.get("uid"), int) else None, actor["user"], source_ids, channel_ids)
        record_audit(session, actor, "job.duplicate", "job", clone.id, {"from_job_id": job.id, "name": clone.name})
        session.commit()
        session.refresh(clone)
        return {"job": job_out(clone, session)}

    @app.post("/api/v1/jobs/{job_id}/transfer")
    def transfer_job(
        job_id: int,
        payload: Dict[str, Any] = Body(...),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("jobs:write", csrf=True)),
    ):
        job = scoped_get(session, Job, job_id, actor["workspace_id"])
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        try:
            target_id = int(payload.get("workspace_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="workspace_id is required.")
        if target_id == job.workspace_id:
            raise HTTPException(status_code=400, detail="The job is already in that workspace.")
        target = _target_workspace(session, actor, target_id)
        _require_target_permissions(session, actor, target, ["jobs:write"])
        if not _name_available(session, Job, job.name, target.id):
            raise HTTPException(status_code=409, detail="A job with that name already exists in the target workspace.")
        owner_id = _target_owner(session, actor, target)
        mapped_sources: list[int] = []
        mapped_channels: list[int] = []
        old_workspace_id = job.workspace_id
        for link in session.scalars(select(JobSource).where(JobSource.job_id == job.id)).all():
            source = session.get(Source, link.source_id)
            if source is None:
                continue
            existing = session.scalar(select(Source).where(Source.workspace_id == target.id, Source.name == source.name))
            if existing is not None:
                mapped_sources.append(existing.id)
                continue
            _require_target_permissions(session, actor, target, ["sources:write"])
            clone_source = _clone_source(session, source, target.id, source.name, owner_id, actor["user"])
            mapped_sources.append(clone_source.id)
        for link in session.scalars(select(JobChannel).where(JobChannel.job_id == job.id)).all():
            channel = session.get(Channel, link.channel_id)
            if channel is None:
                continue
            existing = session.scalar(select(Channel).where(Channel.workspace_id == target.id, Channel.name == channel.name))
            if existing is not None:
                mapped_channels.append(existing.id)
                continue
            _require_target_permissions(session, actor, target, ["channels:write"])
            clone_channel = _clone_channel(session, channel, target.id, channel.name, owner_id, app_secret())
            mapped_channels.append(clone_channel.id)
        clone = _clone_job(session, job, target.id, job.name, owner_id, actor["user"], mapped_sources, mapped_channels)
        session.flush()
        record_audit(session, {**actor, "workspace_id": old_workspace_id}, "job.transfer_out", "job", job.id, {"to_workspace_id": target.id, "name": job.name, "new_job_id": clone.id})
        record_audit(session, {**actor, "workspace_id": target.id}, "job.transfer_in", "job", clone.id, {"from_workspace_id": old_workspace_id, "name": clone.name})
        session.delete(job)
        session.commit()
        session.refresh(clone)
        return {"ok": True, "job": job_out(clone, session), "from_workspace_id": old_workspace_id, "to_workspace_id": target.id, "copied_source_ids": mapped_sources, "copied_channel_ids": mapped_channels}

    # -- channels ----------------------------------------------------
    @app.post("/api/v1/channels/{channel_id}/duplicate", status_code=201)
    def duplicate_channel(
        channel_id: int,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = scoped_get(session, Channel, channel_id, actor["workspace_id"])
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        fallback = _next_copy_name(session, Channel, channel.name, actor["workspace_id"], 80)
        name = _clean_requested_name((payload or {}).get("name"), fallback, 80)
        if not _name_available(session, Channel, name, actor["workspace_id"]):
            raise HTTPException(status_code=409, detail="A channel with that name already exists.")
        clone = _clone_channel(session, channel, actor["workspace_id"], name, actor.get("uid") if isinstance(actor.get("uid"), int) else None, app_secret())
        record_audit(session, actor, "channel.duplicate", "channel", clone.id, {"from_channel_id": channel.id, "name": clone.name})
        session.commit()
        session.refresh(clone)
        body: Dict[str, Any] = {"channel": _channel_public(clone, app_secret())}
        if clone.signing_secret_enc:
            from wraith_core.secrets import decrypt_secret

            body["signing_secret"] = decrypt_secret(clone.signing_secret_enc, app_secret())
        return body

    @app.post("/api/v1/channels/{channel_id}/transfer")
    def transfer_channel(
        channel_id: int,
        payload: Dict[str, Any] = Body(...),
        session: Session = Depends(get_session),
        actor=Depends(require_permission("channels:write", csrf=True)),
    ):
        channel = scoped_get(session, Channel, channel_id, actor["workspace_id"])
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found.")
        try:
            target_id = int(payload.get("workspace_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="workspace_id is required.")
        if target_id == channel.workspace_id:
            raise HTTPException(status_code=400, detail="The channel is already in that workspace.")
        target = _target_workspace(session, actor, target_id)
        _require_target_permissions(session, actor, target, ["channels:write"])
        if not _name_available(session, Channel, channel.name, target.id):
            raise HTTPException(status_code=409, detail="A channel with that name already exists in the target workspace.")
        attached = session.scalar(select(JobChannel).where(JobChannel.channel_id == channel.id).limit(1))
        if attached is not None:
            raise HTTPException(status_code=409, detail="Detach this channel from its jobs before transferring it.")
        old_workspace_id = channel.workspace_id
        channel.workspace_id = target.id
        channel.owner_id = _target_owner(session, actor, target)
        for model in (Delivery, DeliveryBatch):
            for row in session.scalars(select(model).where(model.channel_id == channel.id, model.workspace_id == old_workspace_id)).all():
                row.workspace_id = target.id
        session.flush()
        record_audit(session, {**actor, "workspace_id": old_workspace_id}, "channel.transfer_out", "channel", channel.id, {"to_workspace_id": target.id, "name": channel.name})
        record_audit(session, {**actor, "workspace_id": target.id}, "channel.transfer_in", "channel", channel.id, {"from_workspace_id": old_workspace_id, "name": channel.name})
        session.commit()
        session.refresh(channel)
        return {"ok": True, "channel": _channel_public(channel, app_secret()), "from_workspace_id": old_workspace_id, "to_workspace_id": target.id}
