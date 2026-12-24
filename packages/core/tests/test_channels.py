import time

import pytest

from wraith_core.channels import (
    generate_signing_secret,
    sign_webhook,
    validate_channel_mode,
    validate_channel_type,
    validate_channel_url,
    verify_webhook_signature,
    webhook_headers,
)


def test_channel_url_validation_requires_https_and_blocks_private_targets(monkeypatch):
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    assert validate_channel_url("https://hooks.example.com/services/abc", "slack") == "https://hooks.example.com/services/abc"
    assert validate_channel_url("https://api.example.com/hook", "webhook") == "https://api.example.com/hook"
    for bad in [
        "http://hooks.example.com/hook",
        "https://user:pass@hooks.example.com/hook",
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.4/hook",
        "https://[::1]/hook",
        "ftp://example.com/hook",
        "https://example.com/hook with space",
        "",
    ]:
        with pytest.raises(ValueError):
            validate_channel_url(bad, "webhook")
    with pytest.raises(ValueError):
        validate_channel_url("https://hooks.slack.com", "slack")


def test_private_webhooks_can_be_enabled_explicitly(monkeypatch):
    monkeypatch.setenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", "1")
    assert validate_channel_url("http://127.0.0.1:9000/hook", "webhook") == "http://127.0.0.1:9000/hook"
    assert validate_channel_url("https://localhost:9000/hook", "webhook") == "https://localhost:9000/hook"


def test_channel_type_mode_and_signing_roundtrip():
    assert validate_channel_type("Webhook") == "webhook"
    assert validate_channel_mode("per_item") == "per_item"
    with pytest.raises(ValueError):
        validate_channel_type("email")
    with pytest.raises(ValueError):
        validate_channel_mode("stream")

    secret = generate_signing_secret()
    assert secret.startswith("whsec_") and len(secret) > 30
    body = b'{"event":"job.items","items":[]}'
    ts = int(time.time())
    headers = webhook_headers(secret=secret, body=body, delivery_key="key-1", event="job.items", timestamp=ts)
    assert headers["X-Wraith-Delivery"] == "key-1"
    assert headers["X-Wraith-Event"] == "job.items"
    assert headers["X-Wraith-Timestamp"] == str(ts)
    assert headers["X-Wraith-Signature"] == sign_webhook(secret, ts, body)
    assert verify_webhook_signature(secret, headers, body, now=ts)
    assert not verify_webhook_signature(secret, headers, body + b" ", now=ts)
    assert not verify_webhook_signature(secret, headers, body, now=ts + 600)
    assert not verify_webhook_signature("wrong", headers, body, now=ts)
    assert not verify_webhook_signature(secret, {"X-Wraith-Signature": headers["X-Wraith-Signature"]}, body, now=ts)
