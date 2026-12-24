"""Delivery execution inside the Python worker.

The Go/River queue owns retries and scheduling. This module performs one
delivery attempt, records it, and reports success so River can decide whether
to retry. Generic webhooks are HMAC-signed and every attempt records timing,
payload size and attempt count for the delivery log and channel health.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anonymity.egress import get_egress
from wraith_core.channels import webhook_headers
from wraith_core.models import Channel, Delivery, Run, utcnow
from wraith_core.secrets import decrypt_secret, mask_webhook
from wraith_worker import channels as old_channels
from wraith_worker.extract import ScrapedDocument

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


def _safe_error(exc_or_message: Any, url: str) -> str:
    message = str(exc_or_message)
    if url:
        message = message.replace(url, mask_webhook(url))
    return message[:1000]


def _channel_signing_secret(channel: Channel, secret: str) -> Optional[str]:
    if channel.type != "webhook" or not channel.signing_secret_enc:
        return None
    try:
        return decrypt_secret(channel.signing_secret_enc, secret)
    except Exception:
        return None


def _update_channel_health(channel: Channel, status: str, error: Optional[str]) -> None:
    if status not in ("ok", "error"):
        return
    now = utcnow()
    channel.last_status = status
    channel.last_error = (error or "")[:1000] or None if status == "error" else None
    channel.last_delivery_at = now
    if status == "ok":
        channel.last_success_at = now
    else:
        channel.last_failure_at = now


def _recalculate_run_delivered(session: Session, run_id: Optional[int]) -> None:
    if not run_id:
        return
    total = session.scalar(
        select(func.coalesce(func.sum(Delivery.items), 0))
        .where(Delivery.run_id == run_id, Delivery.status == "ok")
    )
    run = session.get(Run, int(run_id))
    if run is not None:
        run.items_delivered = int(total or 0)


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

    if not channel.enabled:
        now = utcnow()
        if existing is None:
            delivery = Delivery(
                channel_id=channel.id,
                job_id=event.get("job_id"),
                run_id=event.get("run_id"),
                delivery_key=delivery_key,
                status="skipped",
                items=0,
                error="Channel is disabled.",
                created_at=now,
                updated_at=now,
            )
            session.add(delivery)
        else:
            existing.status = "skipped"
            existing.error = "Channel is disabled."
            existing.updated_at = now
            delivery = existing
        session.commit()
        return {"ok": True, "status": "skipped", "items": 0, "delivery_id": delivery.id}

    try:
        url = decrypt_secret(channel.url_enc, secret)
    except Exception as exc:
        raise ValueError(f"Could not decrypt channel URL: {exc}") from exc
    signing_secret = _channel_signing_secret(channel, secret)

    payload = event.get("payload") or {}
    egress = egress or get_egress()
    http_status = None
    error = None
    sent = 0
    bytes_sent = 0
    duration_ms: Optional[int] = None
    status = "error"
    started = time.monotonic()
    try:
        if channel.type == "webhook":
            body_dict = _webhook_payload(event)
            body = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
            headers = webhook_headers(
                secret=signing_secret,
                body=body,
                delivery_key=delivery_key,
                event=str(body_dict.get("event")),
            )
            response = egress.post(url, data=body, headers=headers, timeout=15, retries=2)
            http_status = response.status_code
            bytes_sent = len(body)
            if http_status >= 300:
                error = _safe_error(f"HTTP {http_status}: {response.text[:300]}", url)
            else:
                sent = len(body_dict.get("items") or [])
                status = "ok"
        else:
            job = payload.get("job") or {"id": event.get("job_id"), "name": "Wraith job"}
            result = old_channels.deliver_job(
                {
                    "id": channel.id,
                    "name": channel.name,
                    "type": channel.type,
                    "mode": channel.mode,
                },
                job,
                _old_documents(payload),
                url,
                egress,
                mode=event.get("mode") or channel.mode,
                delivery_key=delivery_key,
                signing_secret=signing_secret,
            )
            http_status = result.http_status
            bytes_sent = result.bytes_sent
            duration_ms = result.duration_ms
            if result.status == "skipped":
                status = "skipped"
                sent = 0
            elif not result.ok:
                error = _safe_error(result.error or result.status, url)
            else:
                status = "ok"
                sent = result.items
    except Exception as exc:
        error = _safe_error(f"{type(exc).__name__}: {exc}", url)
    if duration_ms is None:
        duration_ms = int((time.monotonic() - started) * 1000)

    if status == "error" and not error:
        error = "Delivery failed."
    final_status = status if status in ("ok", "skipped") else "error"
    now = utcnow()
    if existing is not None:
        delivery = existing
        delivery.status = final_status
        delivery.http_status = http_status
        delivery.items = sent if final_status == "ok" else 0
        delivery.error = (error or "")[:1000] or None
        delivery.attempts = int(delivery.attempts or 0) + 1
        delivery.duration_ms = duration_ms
        delivery.bytes_sent = bytes_sent
        delivery.updated_at = now
    else:
        delivery = Delivery(
            channel_id=channel.id,
            job_id=event.get("job_id"),
            run_id=event.get("run_id"),
            delivery_key=delivery_key,
            status=final_status,
            http_status=http_status,
            items=sent if final_status == "ok" else 0,
            attempts=1,
            duration_ms=duration_ms,
            bytes_sent=bytes_sent,
            error=(error or "")[:1000] or None,
            created_at=now,
            updated_at=now,
        )
        session.add(delivery)
    _update_channel_health(channel, final_status, error)
    session.flush()
    if final_status == "ok" and event.get("run_id"):
        _recalculate_run_delivered(session, event.get("run_id"))
    session.commit()
    return {
        "ok": final_status == "ok",
        "status": final_status,
        "http_status": http_status,
        "items": sent if final_status == "ok" else 0,
        "error": error,
        "delivery_id": delivery.id,
        "attempts": int(delivery.attempts or 0),
        "duration_ms": duration_ms,
        "bytes_sent": bytes_sent,
    }


def deliver_test(session: Session, channel_id: int, *, secret: str, egress=None) -> Dict[str, Any]:
    """Send a one-off test message to a saved channel and record test health."""
    channel = session.get(Channel, int(channel_id))
    if channel is None:
        raise ValueError(f"Channel {channel_id} no longer exists.")
    try:
        url = decrypt_secret(channel.url_enc, secret)
    except Exception as exc:
        raise ValueError(f"Could not decrypt channel URL: {exc}") from exc
    signing_secret = _channel_signing_secret(channel, secret)
    egress = egress or get_egress()
    delivery_key = f"test:{channel.id}:{secrets.token_hex(6)}"
    job = {"id": 0, "name": "Wraith test message"}
    started = time.monotonic()
    http_status: Optional[int] = None
    error = None
    bytes_sent = 0
    duration_ms: Optional[int] = None
    if channel.type == "webhook":
        payload = old_channels.JOB_PAYLOAD_BUILDERS["webhook"](job, [], True)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = webhook_headers(
            secret=signing_secret,
            body=body,
            delivery_key=delivery_key,
            event="job.test",
        )
        try:
            response = egress.post(url, data=body, headers=headers, timeout=15, retries=2)
            http_status = response.status_code
            bytes_sent = len(body)
            if http_status >= 300:
                error = _safe_error(f"HTTP {http_status}: {response.text[:200]}", url)
        except Exception as exc:
            error = _safe_error(f"{type(exc).__name__}: {exc}", url)
        duration_ms = int((time.monotonic() - started) * 1000)
    else:
        result = old_channels.deliver_job(
            {
                "id": channel.id,
                "name": channel.name,
                "type": channel.type,
                "mode": channel.mode,
            },
            job,
            [],
            url,
            egress,
            mode=channel.mode,
            test=True,
            delivery_key=delivery_key,
            signing_secret=signing_secret,
        )
        http_status = result.http_status
        error = _safe_error(result.error, url) if result.error else None
        bytes_sent = result.bytes_sent
        duration_ms = result.duration_ms
        if result.status != "ok" and not error:
            error = result.status
    ok = error is None
    channel.last_test_at = utcnow()
    channel.last_test_ok = ok
    session.commit()
    return {
        "ok": ok,
        "status": "ok" if ok else "error",
        "http_status": http_status,
        "error": error,
        "duration_ms": duration_ms,
        "bytes_sent": bytes_sent,
    }
