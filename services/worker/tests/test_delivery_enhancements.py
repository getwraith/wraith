import datetime
import json

import pytest
from sqlalchemy.orm import Session

from wraith_core.channels import verify_webhook_signature
from wraith_core.db import Base, create_engine_for
from wraith_core.models import AuditEvent, Channel, Delivery, DeliveryBatch, utcnow
from wraith_core.secrets import encrypt_secret
from wraith_worker.delivery import deliver_event, release_due_batches, send_secret_expiry_reminders


class FakeEgress:
    def __init__(self, statuses=None):
        self.statuses = list(statuses or [])
        self.posts = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        status = self.statuses.pop(0) if self.statuses else 200
        return type("Response", (), {"status_code": status, "text": "ok" if status < 300 else "nope"})()


@pytest.fixture()
def db():
    engine = create_engine_for("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def make_channel(db, *, key="channel-1", **overrides):
    values = {
        "name": "Hook",
        "type": "webhook",
        "url_enc": encrypt_secret("https://hook.example/x", "secret"),
        "mode": "digest",
        "signing_secret_enc": encrypt_secret("whsec_current", "secret"),
        "workspace_id": 1,
    }
    values.update(overrides)
    channel = Channel(**values)
    db.add(channel)
    db.commit()
    return channel


def event_for(channel, key="delivery-1", items=None):
    return {
        "channel_id": channel.id,
        "job_id": 1,
        "run_id": 1,
        "delivery_key": key,
        "payload": {
            "event": "job.items",
            "job": {"id": 1, "name": "Job"},
            "items": items if items is not None else [{"title": "One", "url": "https://e/1", "content": "Body", "fields": {"price": "10"}}],
        },
    }


def test_custom_headers_template_and_previous_key_are_sent_during_overlap(db):
    now = utcnow()
    channel = make_channel(
        db,
        headers_enc=encrypt_secret(json.dumps({"X-Team": "research", "Authorization": "Bearer secret"}), "secret"),
        template='{"event":"{{ event }}","count":{{ items | length }},"first":"{{ items[0].title }}"}',
        previous_signing_secret_enc=encrypt_secret("whsec_previous", "secret"),
        previous_secret_expires_at=now + datetime.timedelta(hours=24),
        secret_expires_at=now + datetime.timedelta(days=30),
    )
    egress = FakeEgress([200])
    result = deliver_event(db, event_for(channel), secret="secret", egress=egress)
    assert result["ok"] is True
    _, kwargs = egress.posts[0]
    body = kwargs["data"]
    assert json.loads(body) == {"event": "job.items", "count": 1, "first": "One"}
    headers = kwargs["headers"]
    assert headers["X-Team"] == "research" and headers["Authorization"] == "Bearer secret"
    # The receiver can verify with either key while the overlap window is open.
    assert verify_webhook_signature("whsec_current", headers, body)
    assert verify_webhook_signature("whsec_previous", headers, body)
    assert verify_webhook_signature(["whsec_old", "whsec_current"], headers, body)
    assert "X-Wraith-Signature-Previous" in headers
    # After the overlap window the previous signature header is no longer sent.
    channel.previous_secret_expires_at = utcnow() - datetime.timedelta(minutes=1)
    db.commit()
    egress2 = FakeEgress([200])
    deliver_event(db, event_for(channel, "delivery-2"), secret="secret", egress=egress2)
    assert "X-Wraith-Signature-Previous" not in egress2.posts[0][1]["headers"]


def test_digest_window_defers_until_window_opens(db):
    channel = make_channel(db, digest_window_start=9 * 60, digest_window_end=10 * 60)
    # Force a known time outside the window by setting window far from "now".
    now = utcnow()
    start = (now.hour * 60 + now.minute + 120) % 1440
    end = (start + 30) % 1440
    channel.digest_window_start = start
    channel.digest_window_end = end
    db.commit()
    egress = FakeEgress([200])
    result = deliver_event(db, event_for(channel), secret="secret", egress=egress)
    assert result["status"] == "deferred" and result["retry_after_seconds"] > 0
    assert egress.posts == []
    assert db.query(Delivery).count() == 0

    # Ignoring the window simulates the retry arriving after it opens.
    event = event_for(channel, "delivery-window-open")
    event["_ignore_digest_window"] = True
    result2 = deliver_event(db, event, secret="secret", egress=egress)
    assert result2["ok"] is True and len(egress.posts) == 1


def test_batching_coalesces_items_and_release_flushes_one_digest(db):
    channel = make_channel(db, batch_window_minutes=10)
    now = utcnow()
    first = deliver_event(db, event_for(channel, "batch-1", [{"title": "One", "url": "https://e/1"}]), secret="secret", egress=FakeEgress([200]))
    second = deliver_event(db, event_for(channel, "batch-2", [{"title": "Two", "url": "https://e/2"}]), secret="secret", egress=FakeEgress([200]))
    assert first["status"] == "batched" and second["status"] == "batched"
    assert db.query(DeliveryBatch).count() == 1
    batch = db.query(DeliveryBatch).one()
    assert batch.item_count == 2

    egress = FakeEgress([200])
    # Nothing is due yet.
    early = release_due_batches(db, secret="secret", egress=egress, now=now)
    assert early["released"] == 0 and egress.posts == []

    due = release_due_batches(db, secret="secret", egress=egress, now=now + datetime.timedelta(minutes=11))
    assert due["released"] == 1 and due["errors"] == 0
    assert len(egress.posts) == 1
    body = json.loads(egress.posts[0][1]["data"])
    assert [item["title"] for item in body["items"]] == ["One", "Two"]
    db.refresh(batch)
    assert batch.status == "delivered" and batch.delivery_id
    delivery = db.get(Delivery, batch.delivery_id)
    assert delivery.status == "ok" and delivery.items == 2


def test_rate_limit_defers_without_consuming_budget_and_recovers(db):
    channel = make_channel(db, rate_limit_per_minute=1)
    egress = FakeEgress([200, 200])
    first = deliver_event(db, event_for(channel, "rate-1"), secret="secret", egress=egress)
    assert first["ok"] is True
    second = deliver_event(db, event_for(channel, "rate-2"), secret="secret", egress=egress)
    assert second["status"] == "rate_limited" and second["retry_after_seconds"] > 0
    assert len(egress.posts) == 1
    assert db.query(Delivery).count() == 1
    # Move the first attempt outside the one-minute rate window.
    row = db.query(Delivery).one()
    row.created_at = utcnow() - datetime.timedelta(seconds=61)
    db.commit()
    third = deliver_event(db, event_for(channel, "rate-2"), secret="secret", egress=egress)
    assert third["ok"] is True and len(egress.posts) == 2


def test_secret_expiry_reminders_are_emitted_once_per_secret(db):
    soon = make_channel(db, key="soon", name="Soon", secret_expires_at=utcnow() + datetime.timedelta(days=3))
    make_channel(db, key="expired", name="Expired", secret_expires_at=utcnow() - datetime.timedelta(days=1))
    make_channel(db, key="later", name="Later", secret_expires_at=utcnow() + datetime.timedelta(days=30))
    first = send_secret_expiry_reminders(db)
    assert first["reminded"] == 2
    events = db.query(AuditEvent).order_by(AuditEvent.id).all()
    assert {event.action for event in events} == {"channel.secret_expiring", "channel.secret_expired"}
    assert all(event.workspace_id == 1 for event in events)
    second = send_secret_expiry_reminders(db)
    assert second["reminded"] == 0
    db.refresh(soon)
    assert soon.secret_reminder_at is not None
