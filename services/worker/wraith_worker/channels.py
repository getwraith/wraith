"""Outbound result channels: Slack, Discord and generic webhooks."""

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from anonymity.egress import EgressClient
from wraith_worker.extract import ScrapedDocument
from wraith_core.channels import webhook_headers
from wraith_core.secrets import mask_webhook

logger = logging.getLogger(__name__)

CHANNEL_TYPES = ("slack", "discord", "webhook")
MAX_ITEMS_PER_MESSAGE = 10
MAX_CONTENT = 700


@dataclass
class DeliveryResult:
    status: str
    http_status: Optional[int] = None
    error: Optional[str] = None
    items: int = 0
    bytes_sent: int = 0
    requests: int = 0
    duration_ms: Optional[int] = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def _summary(item: ScrapedDocument) -> str:
    return (item.text or "").strip()[:MAX_CONTENT]


def _item_payload(item: ScrapedDocument) -> Dict[str, Any]:
    return {
        "url": item.url,
        "title": item.title or item.url,
        "published": item.published,
        "content": (item.text or "")[:MAX_CONTENT],
    }


def _slack_payload(
    site: Dict[str, Any], items: List[ScrapedDocument], test: bool
) -> Dict[str, Any]:
    if test:
        return {
            "text": f"Wraith test message for {site['name']}",
            "blocks": [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": (
                            f"*Wraith connected to {site['name']}*\n"
                            "This test message reached your channel."
                        ),
                    },
                }
            ],
        }
    blocks: List[Dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"{len(items)} new item(s) — {site['name']}"[:150],
            },
        }
    ]
    for item in items[:MAX_ITEMS_PER_MESSAGE]:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"<{item.url}|{(item.title or item.url)[:180]}>\n"
                        f"{_summary(item)}"
                    )[:2900],
                },
            }
        )
    if len(items) > MAX_ITEMS_PER_MESSAGE:
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"+{len(items) - MAX_ITEMS_PER_MESSAGE} more in Wraith",
                    }
                ],
            }
        )
    return {"text": f"{len(items)} new item(s) — {site['name']}", "blocks": blocks}


def _discord_payload(
    site: Dict[str, Any], items: List[ScrapedDocument], test: bool
) -> Dict[str, Any]:
    if test:
        return {
            "content": f"Wraith test message for **{site['name']}** — the channel is connected."
        }
    embeds = [
        {
            "title": (item.title or item.url)[:250],
            "url": item.url,
            "description": _summary(item)[:2000],
            "color": 0xB3362D,
        }
        for item in items[:MAX_ITEMS_PER_MESSAGE]
    ]
    content = f"{len(items)} new item(s) from {site['name']}"
    if len(items) > MAX_ITEMS_PER_MESSAGE:
        content += f" (+{len(items) - MAX_ITEMS_PER_MESSAGE} more in Wraith)"
    return {"content": content[:1900], "embeds": embeds}


def _webhook_payload(
    site: Dict[str, Any], items: List[ScrapedDocument], test: bool
) -> Dict[str, Any]:
    if test:
        return {
            "event": "test",
            "source": "wraith",
            "site": {"id": site["id"], "name": site["name"]},
        }
    return {
        "event": "items",
        "source": "wraith",
        "site": {"id": site["id"], "name": site["name"], "base_url": site["base_url"]},
        "items": [_item_payload(item) for item in items],
    }


PAYLOAD_BUILDERS = {
    "slack": _slack_payload,
    "discord": _discord_payload,
    "webhook": _webhook_payload,
}


def _safe_error(exc: Exception, url: str) -> str:
    message = f"{type(exc).__name__}: {exc}"
    message = message.replace(url, mask_webhook(url))
    return message[:400]


def deliver(
    channel: Dict[str, Any],
    site: Dict[str, Any],
    items: List[ScrapedDocument],
    url: str,
    egress: EgressClient,
    test: bool = False,
) -> DeliveryResult:
    """Post results to one channel. Never raises; returns a delivery result."""
    builder = PAYLOAD_BUILDERS.get(channel.get("type", "webhook"), _webhook_payload)
    if test:
        payloads = [builder(site, [], True)]
    else:
        if not items:
            return DeliveryResult("skipped", items=0)
        if channel.get("mode") == "per_item":
            payloads = [builder(site, [item], False) for item in items]
        else:
            payloads = [builder(site, items, False)]

    sent = 0
    last_status: Optional[int] = None
    last_error: Optional[str] = None
    for payload in payloads:
        try:
            response = egress.post(
                url,
                data=json.dumps(payload, ensure_ascii=False),
                headers={"Content-Type": "application/json"},
                timeout=15,
                retries=2,
            )
            last_status = response.status_code
            if response.status_code >= 300:
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                break
            sent += 1 if test else len(payload.get("items", items))
        except Exception as exc:
            last_error = _safe_error(exc, url)
            break

    if last_error:
        logger.warning(
            "Delivery to %s (%s) failed: %s",
            channel.get("name"),
            channel.get("type"),
            last_error,
        )
        return DeliveryResult("error", last_status, last_error, sent)
    logger.info(
        "Delivered %s item(s) to %s (%s)",
        sent,
        channel.get("name"),
        channel.get("type"),
    )
    return DeliveryResult("ok", last_status, None, sent)


def test_items() -> List[ScrapedDocument]:
    return [
        ScrapedDocument(
            source="Wraith",
            url="https://example.com/wraith-test",
            title="Wraith channel test",
            text="If you can read this, Wraith can deliver scraped results here.",
        )
    ]


def parsed_host(url: str) -> str:
    return urlparse(url).hostname or ""


# -- job deliveries ------------------------------------------------------
MAX_SOURCES_IN_HEADING = 4


def _job_item(item: ScrapedDocument) -> Dict[str, Any]:
    analysis = item.metadata.get("analysis") or {}
    return {
        "url": item.url,
        "title": item.title or item.url,
        "published": item.published,
        "content": (item.text or "")[:MAX_CONTENT],
        "source": item.source,
        "summary": analysis.get("summary") or "",
        "category": analysis.get("category") or "",
        "tags": analysis.get("tags") or [],
        "relevant": analysis.get("relevant"),
    }


def _job_sources(items: List[ScrapedDocument]) -> List[str]:
    return sorted({item.source for item in items if item.source})


def _job_heading(job: Dict[str, Any], items: List[ScrapedDocument]) -> str:
    sources = _job_sources(items)
    suffix = ""
    if sources:
        shown = ", ".join(sources[:MAX_SOURCES_IN_HEADING])
        if len(sources) > MAX_SOURCES_IN_HEADING:
            shown += f" +{len(sources) - MAX_SOURCES_IN_HEADING}"
        suffix = f" — {shown}"
    return f"{len(items)} item(s) — {job['name']}{suffix}"


def _job_line(item: ScrapedDocument) -> str:
    analysis = item.metadata.get("analysis") or {}
    summary = analysis.get("summary") or (item.text or "").strip()[:MAX_CONTENT]
    prefix = f"[{item.source}] " if item.source else ""
    return f"{prefix}{summary}"


def _job_slack_payload(job, items, test):
    if test:
        return {"text": f"Wraith job {job['name']} is connected."}
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": _job_heading(job, items)[:150]},
        }
    ]
    for item in items[:MAX_ITEMS_PER_MESSAGE]:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"<{item.url}|{(item.title or item.url)[:180]}>\n"
                        f"{_job_line(item)}"
                    )[:2900],
                },
            }
        )
    if len(items) > MAX_ITEMS_PER_MESSAGE:
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"+{len(items) - MAX_ITEMS_PER_MESSAGE} more in Wraith",
                    }
                ],
            }
        )
    return {"text": _job_heading(job, items), "blocks": blocks}


def _job_discord_payload(job, items, test):
    if test:
        return {"content": f"Wraith job **{job['name']}** is connected."}
    embeds = []
    for item in items[:MAX_ITEMS_PER_MESSAGE]:
        analysis = item.metadata.get("analysis") or {}
        embeds.append(
            {
                "title": (item.title or item.url)[:250],
                "url": item.url,
                "description": (
                    analysis.get("summary") or (item.text or "")[:2000]
                )[:2000],
                "color": 0x087E83,
                "footer": {"text": f"{item.source} · {job['name']}"[:200]},
            }
        )
    content = _job_heading(job, items)
    if len(items) > MAX_ITEMS_PER_MESSAGE:
        content += f" (+{len(items) - MAX_ITEMS_PER_MESSAGE} more in Wraith)"
    return {"content": content[:1900], "embeds": embeds}


def _job_webhook_payload(job, items, test):
    if test:
        return {
            "event": "job.test",
            "source": "wraith",
            "job": {"id": job["id"], "name": job["name"]},
        }
    return {
        "event": "job.items",
        "source": "wraith",
        "job": {"id": job["id"], "name": job["name"]},
        "sources": _job_sources(items),
        "items": [_job_item(item) for item in items],
    }


JOB_PAYLOAD_BUILDERS = {
    "slack": _job_slack_payload,
    "discord": _job_discord_payload,
    "webhook": _job_webhook_payload,
}


def deliver_job(
    channel: Dict[str, Any],
    job: Dict[str, Any],
    items: List[ScrapedDocument],
    url: str,
    egress: EgressClient,
    mode: str = "inherit",
    test: bool = False,
    *,
    delivery_key: Optional[str] = None,
    signing_secret: Optional[str] = None,
) -> DeliveryResult:
    """Post a job's processed items to one channel."""
    import time

    builder = JOB_PAYLOAD_BUILDERS.get(
        channel.get("type", "webhook"), _job_webhook_payload
    )
    if test:
        payloads = [builder(job, [], True)]
    else:
        if not items:
            return DeliveryResult("skipped", items=0)
        effective = mode if mode in ("digest", "per_item") else channel.get("mode")
        if effective == "per_item":
            payloads = [builder(job, [item], False) for item in items]
        else:
            payloads = [builder(job, items, False)]

    started = time.monotonic()
    sent = 0
    total_bytes = 0
    requests_sent = 0
    last_status: Optional[int] = None
    last_error: Optional[str] = None
    channel_type = channel.get("type", "webhook")
    for payload in payloads:
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = webhook_headers(
                secret=signing_secret if channel_type == "webhook" else None,
                body=body,
                delivery_key=delivery_key,
                event=str(payload.get("event") or ("job.test" if test else "job.items")),
            )
            response = egress.post(
                url,
                data=body,
                headers=headers,
                timeout=15,
                retries=2,
            )
            requests_sent += 1
            total_bytes += len(body)
            last_status = response.status_code
            if response.status_code >= 300:
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                break
            sent += 1 if test else len(payload.get("items", items))
        except Exception as exc:
            last_error = _safe_error(exc, url)
            break
    duration_ms = int((time.monotonic() - started) * 1000)
    if last_error:
        logger.warning(
            "Job delivery to %s (%s) failed: %s",
            channel.get("name"),
            channel.get("type"),
            last_error,
        )
        return DeliveryResult(
            "error", last_status, last_error, sent,
            bytes_sent=total_bytes, requests=requests_sent, duration_ms=duration_ms,
        )
    logger.info(
        "Delivered %s job item(s) to %s (%s)",
        sent,
        channel.get("name"),
        channel.get("type"),
    )
    return DeliveryResult(
        "ok", last_status, None, sent,
        bytes_sent=total_bytes, requests=requests_sent, duration_ms=duration_ms,
    )
