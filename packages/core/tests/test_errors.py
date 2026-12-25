from wraith_core.errors import DEFAULT_RUN_ERROR, public_error


def test_public_error_hides_infrastructure_details():
    for raw in (
        "ProxyError: SOCKS5 user:secret@proxy.internal:9050 failed",
        "EgressError: All egress attempts failed for https://example.com/",
        "RuntimeError: API GET /api/v1/runs/2 -> HTTP 500: connection refused",
        "OperationalError: could not connect to postgres",
        "Traceback (most recent call last):\n  File \"/app/x.py\", line 1",
    ):
        assert public_error(raw) == DEFAULT_RUN_ERROR


def test_public_error_preserves_product_validation_messages():
    assert public_error("ValueError: Name is required.") == "Name is required."
    assert public_error("That address is not allowed.") == "That address is not allowed."
    assert public_error("UnsafeTargetError: private address") == "That address is not allowed."
    assert public_error("", default="Fallback.") == "Fallback."
