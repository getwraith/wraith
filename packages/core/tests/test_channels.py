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


def test_sftp_local_and_apprise_channel_validation_and_masking(monkeypatch, tmp_path):
    from wraith_core.channels import (
        local_delivery_display,
        mask_channel_url,
        parse_sftp_url,
        resolve_local_delivery_path,
    )

    monkeypatch.setenv("WRAITH_LOCAL_DELIVERY_DIR", str(tmp_path / "deliveries"))
    assert validate_channel_type("SFTP") == "sftp"
    assert validate_channel_type("local") == "local"
    assert validate_channel_type("apprise") == "apprise"

    local_url = validate_channel_url("local://exports/weekly", "local")
    assert local_url == "local://exports/weekly"
    assert resolve_local_delivery_path(local_url) == str((tmp_path / "deliveries" / "exports" / "weekly").resolve())
    assert local_delivery_display(local_url) == "local://exports/weekly"
    absolute_inside = str(tmp_path / "deliveries" / "abs")
    assert validate_channel_url(absolute_inside, "local") == absolute_inside
    assert validate_channel_url("file://" + absolute_inside, "local") == "file://" + absolute_inside
    for bad in [
        "",
        "local://",
        "local://../escape",
        "local:///etc/passwd",
        "file:///etc/passwd",
        "relative/path",
        "local://exports?format=csv",
    ]:
        with pytest.raises(ValueError):
            validate_channel_url(bad, "local")

    monkeypatch.setenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", "1")
    sftp_url = "sftp://deploy:s3cret@127.0.0.1:2222/uploads/drop?key=/keys/id_ed25519&passphrase=pw&host_key=SHA256:abc&timeout=30&insecure=false"
    assert validate_channel_url(sftp_url, "sftp") == sftp_url
    parsed = parse_sftp_url(sftp_url)
    assert parsed["username"] == "deploy" and parsed["password"] == "s3cret"
    assert parsed["host"] == "127.0.0.1" and parsed["port"] == 2222
    assert parsed["path"] == "/uploads/drop" and parsed["key"] == "/keys/id_ed25519"
    assert parsed["passphrase"] == "pw" and parsed["host_key"] == "SHA256:abc"
    assert parsed["timeout"] == 30.0 and parsed["insecure"] is False
    masked = mask_channel_url(sftp_url, "sftp")
    assert masked.startswith("sftp://deploy@127.0.0.1:2222/…")
    assert "s3cret" not in masked and "id_ed25519" not in masked and "passphrase" not in masked
    for bad in [
        "https://example.com/sftp",
        "sftp://host/path",
        "sftp://user@host",
        "sftp://user@host:99999/path",
        "sftp://user@host/path?unknown=1",
        "sftp://user@host/path?insecure=maybe",
        "sftp://user@host/path?timeout=0",
    ]:
        with pytest.raises(ValueError):
            validate_channel_url(bad, "sftp")
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    with pytest.raises(ValueError):
        validate_channel_url("sftp://user@127.0.0.1/path", "sftp")

    apprise_url = "json://hooks.example.com/path,mailto://user:pass@example.com"
    assert validate_channel_url(apprise_url, "apprise") == apprise_url
    masked_apprise = mask_channel_url(apprise_url, "apprise")
    assert masked_apprise == "json://…"
    assert "hooks.example.com" not in masked_apprise and "pass" not in masked_apprise
    for bad in ["", "not-a-url", "invalid://example", "file:///tmp/out", "json://example.com/a with space"]:
        with pytest.raises(ValueError):
            validate_channel_url(bad, "apprise")
