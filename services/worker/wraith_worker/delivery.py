"""Delivery execution inside the Python worker.

The Go/River queue owns retries and scheduling. This module performs one
delivery attempt, records it, and reports success so River can decide whether
to retry. Generic webhooks are HMAC-signed and every attempt records timing,
payload size and attempt count for the delivery log and channel health.
"""
from __future__ import annotations

import datetime
import json
import logging
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anonymity.egress import get_egress
from wraith_core.channels import (
    mask_channel_url,
    render_webhook_template,
    webhook_headers,
)
from wraith_core.models import (
    AuditEvent,
    Channel,
    Delivery,
    DeliveryBatch,
    Run,
    utcnow,
)
from wraith_core.secrets import decrypt_secret
from wraith_worker import channels as old_channels
from wraith_worker import destinations
from wraith_worker.extract import ScrapedDocument

logger = logging.getLogger(__name__)
SECRET_REMINDER_DAYS = 7
BATCH_RELEASE_LIMIT = 50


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
                metadata={},
            )
        )
    return documents


def _safe_error(exc_or_message: Any, url: str, channel_type: str = "webhook") -> str:
    message = str(exc_or_message)
    if url:
        message = message.replace(url, mask_channel_url(url, channel_type))
    return message[:1000]


def _channel_signing_secret(channel: Channel, secret: str) -> Optional[str]:
    if channel.type != "webhook" or not channel.signing_secret_enc:
        return None
    try:
        return decrypt_secret(channel.signing_secret_enc, secret)
    except Exception:
        return None


def _channel_previous_secret(channel: Channel, secret: str, now: Optional[datetime.datetime] = None) -> Optional[str]:
    if channel.type != "webhook" or not channel.previous_signing_secret_enc:
        return None
    expires = channel.previous_secret_expires_at
    if expires is not None:
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=datetime.timezone.utc)
        current = now or utcnow()
        if expires <= current:
            return None
    try:
        return decrypt_secret(channel.previous_signing_secret_enc, secret)
    except Exception:
        return None


def _channel_custom_headers(channel: Channel, secret: str) -> Dict[str, str]:
    if not channel.headers_enc:
        return {}
    try:
        parsed = json.loads(decrypt_secret(channel.headers_enc, secret))
        return {str(key): str(value) for key, value in parsed.items()} if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _channel_template(channel: Channel) -> Optional[str]:
    return channel.template or None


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


def _digest_window_delay_seconds(channel: Channel, now: Optional[datetime.datetime] = None) -> int:
    """Return 0 when inside the configured UTC window, else seconds until it opens."""
    start = channel.digest_window_start
    end = channel.digest_window_end
    if start is None or end is None:
        return 0
    current = now or utcnow()
    if current.tzinfo is None:
        current = current.replace(tzinfo=datetime.timezone.utc)
    current = current.astimezone(datetime.timezone.utc)
    minute = current.hour * 60 + current.minute
    start, end = int(start), int(end)
    if start < end:
        inside = start <= minute < end
    else:
        inside = minute >= start or minute < end
    if inside:
        return 0
    if minute < start:
        target = current.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)
    else:
        target = (current + datetime.timedelta(days=1)).replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)
    return max(1, int((target - current).total_seconds()))


def _rate_limit_retry_seconds(session: Session, channel: Channel, now: Optional[datetime.datetime] = None) -> int:
    limit = int(channel.rate_limit_per_minute or 0)
    if limit <= 0:
        return 0
    current = now or utcnow()
    if current.tzinfo is None:
        current = current.replace(tzinfo=datetime.timezone.utc)
    cutoff = current - datetime.timedelta(seconds=60)
    rows = session.scalars(
        select(Delivery.created_at)
        .where(Delivery.channel_id == channel.id, Delivery.created_at >= cutoff)
        .order_by(Delivery.created_at)
    ).all()
    if len(rows) < limit:
        return 0
    # Wait until the oldest counted attempt falls out of the one-minute window.
    oldest = rows[0]
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=datetime.timezone.utc)
    return max(1, int(60 - (current - oldest).total_seconds()) + 1)


def _batch_event(session: Session, channel: Channel, event: Dict[str, Any], now: datetime.datetime) -> Dict[str, Any]:
    payload = dict(event.get("payload") or {})
    existing = session.scalar(
        select(DeliveryBatch)
        .where(DeliveryBatch.channel_id == channel.id, DeliveryBatch.status == "pending")
        .order_by(DeliveryBatch.id.desc())
        .limit(1)
    )
    window_minutes = max(1, int(channel.batch_window_minutes or 0))
    if existing is not None:
        merged = dict(existing.payload or {})
        merged_items = list(merged.get("items") or []) + list(payload.get("items") or [])
        merged["items"] = merged_items
        existing.payload = merged
        existing.item_count = len(merged_items)
        batch = existing
    else:
        batch = DeliveryBatch(
            workspace_id=channel.workspace_id,
            channel_id=channel.id,
            job_id=event.get("job_id"),
            run_id=event.get("run_id"),
            payload=payload,
            item_count=len(payload.get("items") or []),
            status="pending",
            due_at=now + datetime.timedelta(minutes=window_minutes),
            created_at=now,
        )
        session.add(batch)
    session.flush()
    return {"ok": True, "status": "batched", "deferred": True, "batch_id": batch.id, "due_at": batch.due_at.isoformat() if batch.due_at else None}


def deliver_event(session: Session, event: Dict[str, Any], *, secret: str, egress=None) -> Dict[str, Any]:
    channel_id = event.get("channel_id")
    delivery_key = event.get("delivery_key")
    batch_flush = bool(event.get("_batch_flush"))
    if not channel_id:
        raise ValueError("Delivery event is missing channel_id.")
    existing = None
    if delivery_key and not batch_flush:
        existing = session.scalar(select(Delivery).where(Delivery.delivery_key == delivery_key))
        if existing is not None and existing.status == "ok":
            return {"ok": True, "status": "ok", "duplicate": True, "items": existing.items}
    channel = session.get(Channel, int(channel_id))
    if channel is None:
        raise ValueError(f"Channel {channel_id} no longer exists.")
    now = utcnow()

    if not channel.enabled:
        if existing is None:
            delivery = Delivery(
                workspace_id=channel.workspace_id,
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

    # Digest batching: coalesce items into a pending batch and let the release
    # worker flush them once the window closes.
    if int(channel.batch_window_minutes or 0) > 0 and not batch_flush:
        result = _batch_event(session, channel, event, now)
        session.commit()
        return result

    # Rate limits are enforced before a delivery row is created so snoozed
    # attempts do not consume the channel's budget.
    retry_after = _rate_limit_retry_seconds(session, channel, now)
    if retry_after > 0:
        return {"ok": True, "status": "rate_limited", "deferred": True, "retry_after_seconds": retry_after, "items": 0}
    window_delay = _digest_window_delay_seconds(channel, now)
    if window_delay > 0 and not event.get("_ignore_digest_window"):
        return {"ok": True, "status": "deferred", "deferred": True, "retry_after_seconds": window_delay, "items": 0}

    try:
        url = decrypt_secret(channel.url_enc, secret)
    except Exception as exc:
        raise ValueError(f"Could not decrypt channel URL: {exc}") from exc
    signing_secret = _channel_signing_secret(channel, secret)
    previous_secret = _channel_previous_secret(channel, secret, now)
    custom_headers = _channel_custom_headers(channel, secret)
    template = _channel_template(channel)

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
            if template:
                try:
                    body = render_webhook_template(template, body_dict)
                except ValueError as exc:
                    error = _safe_error(exc, url, channel.type)
                    body = b""
            else:
                body = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
            if error is None:
                # A custom template controls the body; the event still pairs
                # with signature/delivery headers unless the template says so.
                headers = webhook_headers(
                    secret=signing_secret,
                    previous_secret=previous_secret,
                    body=body,
                    delivery_key=delivery_key,
                    event=str(body_dict.get("event")),
                    extra_headers=custom_headers,
                )
                response = egress.post(url, data=body, headers=headers, timeout=15, retries=2)
                http_status = response.status_code
                bytes_sent = len(body)
                if http_status >= 300:
                    error = _safe_error(f"HTTP {http_status}: {response.text[:300]}", url, channel.type)
                else:
                    sent = len(body_dict.get("items") or [])
                    status = "ok"
        elif channel.type in ("sftp", "local", "apprise"):
            legacy_payload = dict(payload)
            if not isinstance(legacy_payload.get("job"), dict):
                legacy_payload["job"] = {"id": event.get("job_id"), "name": "Wraith job"}
            result = destinations.deliver_destination(
                channel.type,
                url,
                legacy_payload,
                delivery_key=delivery_key,
                mode=event.get("mode") or channel.mode,
                test=False,
            )
            http_status = result.http_status
            bytes_sent = result.bytes_sent
            duration_ms = result.duration_ms
            if result.status == "skipped":
                status = "skipped"
                sent = 0
            elif not result.ok:
                error = _safe_error(result.error or result.status, url, channel.type)
            else:
                status = "ok"
                sent = result.items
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
                error = _safe_error(result.error or result.status, url, channel.type)
            else:
                status = "ok"
                sent = result.items
    except Exception as exc:
        error = _safe_error(f"{type(exc).__name__}: {exc}", url, channel.type)
    if duration_ms is None:
        duration_ms = int((time.monotonic() - started) * 1000)

    if status == "error" and not error:
        error = "Delivery failed."
    final_status = status if status in ("ok", "skipped") else "error"
    now = utcnow()
    if existing is not None and not batch_flush:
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
            workspace_id=channel.workspace_id,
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


def release_due_batches(session: Session, *, secret: str, egress=None, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Flush pending digest batches whose window has closed, one channel at a time."""
    current = now or utcnow()
    batches = session.scalars(
        select(DeliveryBatch)
        .where(DeliveryBatch.status == "pending", DeliveryBatch.due_at <= current)
        .order_by(DeliveryBatch.channel_id, DeliveryBatch.id)
        .limit(BATCH_RELEASE_LIMIT)
    ).all()
    released = 0
    deferred = 0
    errors = 0
    grouped: Dict[int, List[DeliveryBatch]] = {}
    for batch in batches:
        grouped.setdefault(batch.channel_id, []).append(batch)
    for channel_id, group in grouped.items():
        channel = session.get(Channel, channel_id)
        if channel is None:
            for batch in group:
                batch.status = "skipped"
                batch.error = "Channel no longer exists."
            continue
        first = group[0]
        merged_payload = dict(first.payload or {})
        items: List[Any] = []
        for batch in group:
            items.extend((batch.payload or {}).get("items") or [])
        merged_payload["items"] = items
        event = {
            "channel_id": channel_id,
            "job_id": first.job_id,
            "run_id": first.run_id,
            "delivery_key": f"batch:{channel_id}:{first.id}:{group[-1].id}:{secrets.token_hex(4)}",
            "mode": "digest",
            "payload": merged_payload,
            "_batch_flush": True,
        }
        result = deliver_event(session, event, secret=secret, egress=egress)
        if result.get("deferred"):
            # Stay pending; the next release tick retries after the deferral.
            delay = max(1, int(result.get("retry_after_seconds") or 30))
            for batch in group:
                batch.due_at = current + datetime.timedelta(seconds=delay)
            deferred += 1
            continue
        released += 1
        if result.get("status") != "ok":
            errors += 1
        for batch in group:
            batch.status = "delivered" if result.get("status") == "ok" else "error"
            batch.delivered_at = utcnow()
            batch.delivery_id = result.get("delivery_id")
            batch.error = result.get("error")
    session.commit()
    return {"ok": True, "released": released, "deferred": deferred, "errors": errors}


def send_secret_expiry_reminders(session: Session, *, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Create workspace audit reminders for webhook secrets expiring soon."""
    current = now or utcnow()
    horizon = current + datetime.timedelta(days=SECRET_REMINDER_DAYS)
    channels = session.scalars(
        select(Channel).where(
            Channel.type == "webhook",
            Channel.secret_expires_at.is_not(None),
            Channel.secret_expires_at <= horizon,
            Channel.secret_reminder_at.is_(None),
        )
    ).all()
    reminded = 0
    for channel in channels:
        expires = channel.secret_expires_at
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=datetime.timezone.utc)
        expired = bool(expires is not None and expires <= current)
        session.add(
            AuditEvent(
                workspace_id=channel.workspace_id,
                actor_id=None,
                actor_name="system",
                action="channel.secret_expired" if expired else "channel.secret_expiring",
                entity_type="channel",
                entity_id=str(channel.id),
                details={
                    "name": channel.name,
                    "secret_expires_at": expires.isoformat() if expires else None,
                    "expired": expired,
                },
            )
        )
        channel.secret_reminder_at = current
        reminded += 1
    session.commit()
    return {"ok": True, "reminded": reminded, "channel_ids": [channel.id for channel in channels]}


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
    previous_secret = _channel_previous_secret(channel, secret)
    custom_headers = _channel_custom_headers(channel, secret)
    template = _channel_template(channel)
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
        try:
            body = render_webhook_template(template, payload) if template else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except ValueError as exc:
            body = b""
            error = _safe_error(exc, url, channel.type)
        if error is None:
            headers = webhook_headers(
                secret=signing_secret,
                previous_secret=previous_secret,
                body=body,
                delivery_key=delivery_key,
                event="job.test",
                extra_headers=custom_headers,
            )
            try:
                response = egress.post(url, data=body, headers=headers, timeout=15, retries=2)
                http_status = response.status_code
                bytes_sent = len(body)
                if http_status >= 300:
                    error = _safe_error(f"HTTP {http_status}: {response.text[:200]}", url, channel.type)
            except Exception as exc:
                error = _safe_error(f"{type(exc).__name__}: {exc}", url, channel.type)
        duration_ms = int((time.monotonic() - started) * 1000)
    elif channel.type in ("sftp", "local", "apprise"):
        test_payload = {
            "event": "job.test",
            "source": "wraith",
            "job": job,
            "items": [],
        }
        result = destinations.deliver_destination(
            channel.type,
            url,
            test_payload,
            delivery_key=delivery_key,
            mode=channel.mode,
            test=True,
        )
        http_status = result.http_status
        error = _safe_error(result.error, url, channel.type) if result.error else None
        bytes_sent = result.bytes_sent
        duration_ms = result.duration_ms
        if result.status != "ok" and not error:
            error = result.status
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
        error = _safe_error(result.error, url, channel.type) if result.error else None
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
