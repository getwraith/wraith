# Channels and delivery

Channels are durable destinations for a job's selected results. Configure them
under **Delivery** in the web app or through the agent tools
(`create_channel`, `update_channel`, `test_channel`, `list_channels`,
`list_deliveries`, `retry_delivery`, `rotate_channel_secret`,
`delete_channel`).

## Channel types

| Type | Best for | Response format |
|---|---|---|
| **Webhook** | Your own service, automation or archive | JSON `POST` signed with HMAC-SHA256 |
| **Slack** | A Slack channel via an incoming webhook | Slack blocks; first 10 items per digest |
| **Discord** | A Discord channel via an incoming webhook | Discord embeds; first 10 items per digest |

Every channel has a delivery mode:

- **Digest** (default) — sends one batched message per run. Fast, easy to read
  and strongly recommended for Slack/Discord and most webhooks.
- **Per item** — sends one request per selected result. Useful when a consumer
  expects one record per request.

Disabled channels are skipped cleanly: the delivery log records `skipped` and
no request is made. Re-enable the channel and retry the delivery when ready.

## Safe setup

- **HTTPS only.** Plain HTTP is rejected except for explicitly allowed local
  development (`WRAITH_ALLOW_PRIVATE_WEBHOOKS=1`, which also allows loopback and
  private addresses). By default loopback, private, link-local and credentialed
  URLs are rejected to reduce SSRF/exfiltration risk.
- **Encrypted at rest.** Destination URLs and webhook signing secrets are
  encrypted with the instance secret. The UI and MCP list responses only expose
  a masked URL (`https://host/…tail`) and `has_signing_secret`; the raw URL is
  never returned.
- **Per-channel signing secret.** Generic webhook channels receive a
  `whsec_…` secret shown once at creation. Rotate it from the UI or with
  `rotate_channel_secret`; the old secret stops validating immediately.
- **Test before wiring.** `Test` sends a signed `job.test` payload and records
  the latest test result and error on the channel without touching job runs.

## Webhook payloads

Generic webhook job payloads look like:

```json
{
  "event": "job.items",
  "source": "wraith",
  "job": {"id": 19, "name": "Turtle families"},
  "run_id": 133,
  "delivery_id": "job:19:run:133:channel:2:…",
  "items": [
    {
      "url": "https://example.com/item",
      "title": "Item title",
      "published": null,
      "content": "First 700 characters of content",
      "source": "Source name",
      "fields": {"custom_field": "value"},
      "summary": "",
      "category": "",
      "tags": [],
      "relevant": null
    }
  ]
}
```

Request headers:

| Header | Meaning |
|---|---|
| `Content-Type: application/json` | UTF-8 JSON body |
| `User-Agent: Wraith-Delivery/1.0` | Stable client identifier |
| `X-Wraith-Delivery` | Idempotency key, stable across retries for the same delivery |
| `X-Wraith-Event` | `job.items`, `job.test`, etc. |
| `X-Wraith-Timestamp` | Unix seconds used in the signature |
| `X-Wraith-Signature` | `t=<timestamp>,v1=<hex hmac-sha256>` |

The signature is computed over `timestamp + "." + raw_request_body` with the
channel's signing secret (the raw bytes, before JSON parsing). Verify it before
trusting a payload, reject timestamps older than a few minutes, and dedupe on
`X-Wraith-Delivery`:

```python
import hashlib, hmac, time

def verify(secret: str, headers: dict, body: bytes, tolerance: int = 300) -> bool:
    ts = headers.get("X-Wraith-Timestamp", "")
    signature = headers.get("X-Wraith-Signature", "")
    if not ts.isdigit() or abs(int(time.time()) - int(ts)) > tolerance:
        return False
    expected = f"t={ts},v1=" + hmac.new(
        secret.encode(), ts.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)
```

## Delivery reliability and speed

- **Durable retries.** Failed attempts are retried with backoff by the
  delivery service. Each attempt updates the same delivery record with an
  incremented `attempts` count, HTTP status, duration, payload size and a
  sanitized error (credentials are masked).
- **Idempotent receivers.** Keep `X-Wraith-Delivery` and ignore duplicates.
  Retries and manual **Retry** reuse the delivery key.
- **Fast by default.** Digest mode sends one request per run. HTTP keep-alive,
  short timeouts and a couple of fast in-attempt retries handle transient
  hiccups; slower failures are retried asynchronously.
- **Health at a glance.** Each channel shows its last delivery/test status,
  last success/failure time and last error. The delivery log shows channel and
  job names, attempts, bytes transferred, duration and per-row **Retry** for
  failed or skipped job deliveries.
- **Payload caps.** Content is capped at 700 characters per item and Slack/
  Discord digests show the first 10 items plus a “more in Wraith” summary. Use
  a generic webhook for full item payloads including all custom fields.

## What people usually connect

- **Slack or Discord** for human-readable alerts and review.
- **A signed webhook** to your own API, n8n/Zapier/Make, a data lake or a
  spreadsheet automation. Verify `X-Wraith-Signature` and dedupe with
  `X-Wraith-Delivery`.
- **One channel per audience** (for example `#ops-alerts`, `#data-review`, or a
  per-customer webhook) and attach it to the jobs that should feed it.
- **Outbound network path.** Channels use the instance's configured outbound
  egress settings (Tor by default for online instances). Hosted deployments can
  set `WRAITH_ALLOW_PRIVATE_WEBHOOKS=1` only when delivering to a trusted
  internal/local receiver intentionally.
