"""Delivery execution inside the Python worker.

The Go/River queue owns retries and scheduling. This module performs one
delivery attempt, records it, and reports success so River can decide whether
to retry.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anonymity.egress import get_egress
from wraith_worker.extract import ScrapedDocument
from wraith_worker import channels as old_channels
from wraith_core.models import Channel, Delivery, Run
from wraith_core.secrets import decrypt_secret, mask_webhook

logger = logging.getLogger(__name__)


def _webhook_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    payload = dict(event.get("payload") or {})
    payload["event"] = payload.get("event") or "job.items"
    payload["delivery_id"] = event.get("delivery_key")
    if "run_id" not in payload and event.get("run_id"):
        payload["run_id"] = event["run_id"]
    return payload


def _old_documents(payload: Dict[str, Any]) -> List[ScrapedDocument]:
    documents = []
    for item in payload.get("items") or []:
        documents.append(
            ScrapedDocument(
                source=item.get("source") or "",
                url=item.get("url") or "",
                title=item.get("title") or item.get("url") or "",
                text=item.get("content") or "",
                published=item.get("published"),
                metadata={
                    "analysis": {
                        "summary": item.get("summary") or "",
                        "category": item.get("category") or "",
                        "tags": item.get("tags") or [],
                        "relevant": item.get("relevant"),
                    }
                },
            )
        )
    return documents


def deliver_event(session: Session, event: Dict[str, Any], *, secret: str, egress=None) -> Dict[str, Any]:
    channel_id = event.get("channel_id")
    delivery_key = event.get("delivery_key")
    if not channel_id:
        raise ValueError("Delivery event is missing channel_id.")
    existing = None
    if delivery_key:
        existing = session.scalar(select(Delivery).where(Delivery.delivery_key == delivery_key))
        if existing is not None and existing.status == "ok":
            return {"ok": True, "status": "ok", "duplicate": True, "items": existing.items}
    channel = session.get(Channel, int(channel_id))
    if channel is None:
        raise ValueError(f"Channel {channel_id} no longer exists.")
    try:
        url = decrypt_secret(channel.url_enc, secret)
    except Exception as exc:
        raise ValueError(f"Could not decrypt channel URL: {exc}") from exc
    payload = event.get("payload") or {}
    egress = egress or get_egress()
    http_status = None
    error = None
    sent = 0
    try:
        if channel.type == "webhook":
            body = _webhook_payload(event)
            response = egress.post(
                url,
                data=json.dumps(body, ensure_ascii=False),
                headers={
                    "Content-Type": "application/json",
                    "X-Wraith-Delivery": str(delivery_key or ""),
                },
                timeout=15,
                retries=2,
            )
            http_status = response.status_code
            if http_status >= 300:
                error = f"HTTP {http_status}: {response.text[:300]}"
            else:
                sent = len(body.get("items") or [])
        else:
            job = payload.get("job") or {"id": event.get("job_id"), "name": "Wraith job"}
            result = old_channels.deliver_job(
                channel,
                job,
                _old_documents(payload),
                url,
                egress,
                mode=event.get("mode") or channel.mode,
            )
            http_status = result.http_status
            error = result.error
            sent = result.items
            if not result.ok:
                error = error or result.status
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        error = message.replace(url, mask_webhook(url))
    status = "ok" if not error else "error"
    if existing is not None:
        delivery = existing
        delivery.status = status
        delivery.http_status = http_status
        delivery.items = sent if status == "ok" else 0
        delivery.error = (error or "")[:1000] or None
    else:
        delivery = Delivery(
            channel_id=channel.id,
            job_id=event.get("job_id"),
            run_id=event.get("run_id"),
            delivery_key=delivery_key,
            status=status,
            http_status=http_status,
            items=sent if status == "ok" else 0,
            error=(error or "")[:1000] or None,
        )
        session.add(delivery)
    session.flush()
    if status == "ok" and event.get("run_id"):
        total = session.scalar(
            select(func.coalesce(func.sum(Delivery.items), 0))
            .where(Delivery.run_id == event.get("run_id"), Delivery.status == "ok")
        )
        run = session.get(Run, int(event["run_id"]))
        if run is not None:
            run.items_delivered = int(total or 0)
    session.commit()
    return {
        "ok": status == "ok",
        "status": status,
        "http_status": http_status,
        "items": sent if status == "ok" else 0,
        "error": error,
        "delivery_id": delivery.id,
    }
