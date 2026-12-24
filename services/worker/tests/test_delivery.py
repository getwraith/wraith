from dataclasses import dataclass

import pytest
from sqlalchemy.orm import Session

from wraith_core.secrets import encrypt_secret
from wraith_worker.delivery import deliver_event
from wraith_core.db import Base, create_engine_for
from wraith_core.models import Channel, Delivery, Run


class FakeEgress:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.posts = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        status = self.statuses.pop(0)
        return type("Response", (), {"status_code": status, "text": "ok" if status < 300 else "nope"})()


@pytest.fixture()
def db():
    engine = create_engine_for("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _event(db, key="delivery-1"):
    channel = Channel(name="Hook", type="webhook", url_enc=encrypt_secret("https://hook.example/x", "secret"), mode="digest")
    db.add(channel)
    db.flush()
    run = Run(kind="job", job_id=1, status="running")
    db.add(run)
    db.flush()
    return {
        "channel_id": channel.id,
        "job_id": 1,
        "run_id": run.id,
        "delivery_key": key,
        "payload": {
            "event": "job.items",
            "job": {"id": 1, "name": "Job"},
            "items": [{"title": "One", "url": "https://e/1", "content": "Body", "fields": {"price": "10"}}],
        },
    }


def test_delivery_ok_records_payload_and_run_count(db):
    event = _event(db)
    result = deliver_event(db, event, secret="secret", egress=FakeEgress([200]))
    assert result["ok"] is True
    delivery = db.query(Delivery).one()
    assert delivery.status == "ok" and delivery.items == 1
    run = db.get(Run, event["run_id"])
    assert run.items_delivered == 1


def test_delivery_failure_records_error_and_retry_is_idempotent_on_success(db):
    event = _event(db, "delivery-retry")
    failure = deliver_event(db, event, secret="secret", egress=FakeEgress([500]))
    assert failure["ok"] is False
    assert db.query(Delivery).one().status == "error"
    success = deliver_event(db, event, secret="secret", egress=FakeEgress([200]))
    assert success["ok"] is True
    # A retry updates the same idempotent delivery record.
    rows = db.query(Delivery).all()
    assert len(rows) == 1 and rows[0].status == "ok"
    duplicate = deliver_event(db, event, secret="secret", egress=FakeEgress([200]))
    assert duplicate.get("duplicate") is True


def test_delivery_secret_failure_raises(db):
    event = _event(db, "delivery-secret")
    event["channel_id"] = 999
    with pytest.raises(ValueError):
        deliver_event(db, event, secret="secret", egress=FakeEgress([200]))


def test_delivery_error_masks_webhook_secret_url(db):
    event = _event(db, "delivery-secret-url")

    class RaisingEgress:
        def post(self, url, **kwargs):
            raise RuntimeError(f"connection failed to {url}")

    result = deliver_event(db, event, secret="secret", egress=RaisingEgress())
    assert result["ok"] is False
    assert "hook.example" in result["error"]
    assert "/x" not in result["error"]
    assert "delivery.example" not in result["error"]
    stored = db.query(Delivery).one()
    assert stored.status == "error"
    assert "/x" not in (stored.error or "")


def test_webhook_delivery_is_signed_and_records_health_and_metrics(db):
    from wraith_core.channels import verify_webhook_signature

    event = _event(db, "delivery-signed")
    channel = db.get(Channel, event["channel_id"])
    signing_secret = "whsec_test_secret"
    channel.signing_secret_enc = encrypt_secret(signing_secret, "secret")
    db.commit()
    egress = FakeEgress([200])
    result = deliver_event(db, event, secret="secret", egress=egress)
    assert result["ok"] is True
    url, kwargs = egress.posts[0]
    assert kwargs["data"].startswith(b'{"event": "job.items"')
    headers = kwargs["headers"]
    assert headers["X-Wraith-Delivery"] == "delivery-signed"
    assert headers["X-Wraith-Event"] == "job.items"
    assert verify_webhook_signature(signing_secret, headers, kwargs["data"])
    db.refresh(channel)
    assert channel.last_status == "ok" and channel.last_error is None
    assert channel.last_delivery_at is not None and channel.last_success_at is not None
    delivery = db.query(Delivery).one()
    assert delivery.attempts == 1
    assert delivery.bytes_sent == len(kwargs["data"])
    assert delivery.duration_ms is not None and delivery.duration_ms >= 0
    assert delivery.updated_at is not None


def test_disabled_channel_is_skipped_without_request(db):
    event = _event(db, "delivery-disabled")
    channel = db.get(Channel, event["channel_id"])
    channel.enabled = False
    db.commit()
    egress = FakeEgress([200])
    result = deliver_event(db, event, secret="secret", egress=egress)
    assert result["status"] == "skipped" and result["items"] == 0
    assert egress.posts == []
    delivery = db.query(Delivery).one()
    assert delivery.status == "skipped"
    assert db.get(Run, event["run_id"]).items_delivered == 0


def test_deliver_test_signs_webhook_and_updates_test_health(db):
    from wraith_core.channels import verify_webhook_signature
    from wraith_worker.delivery import deliver_test

    secret = "another-signing-secret"
    channel = Channel(
        name="Hook",
        type="webhook",
        url_enc=encrypt_secret("https://hook.example/test", "secret"),
        signing_secret_enc=encrypt_secret(secret, "secret"),
        mode="digest",
    )
    db.add(channel)
    db.commit()
    egress = FakeEgress([204])
    result = deliver_test(db, channel.id, secret="secret", egress=egress)
    assert result["ok"] is True and result["http_status"] == 204
    _, kwargs = egress.posts[0]
    assert verify_webhook_signature(secret, kwargs["headers"], kwargs["data"])
    assert b'"event": "job.test"' in kwargs["data"] or b'"event":"job.test"' in kwargs["data"]
    db.refresh(channel)
    assert channel.last_test_ok is True and channel.last_test_at is not None

    failed = deliver_test(db, channel.id, secret="secret", egress=FakeEgress([503]))
    assert failed["ok"] is False
    db.refresh(channel)
    assert channel.last_test_ok is False
