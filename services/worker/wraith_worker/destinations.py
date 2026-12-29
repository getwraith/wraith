"""File, SFTP and Apprise delivery destinations for channel results."""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import posixpath
import re
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from wraith_core.channels import (
    local_delivery_root,
    mask_channel_url,
    parse_sftp_url,
    resolve_local_delivery_path,
)
from wraith_worker.channels import DeliveryResult

MAX_APPRISE_ITEMS = 20
MAX_APPRISE_CONTENT = 280


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _paramiko():
    import paramiko

    return paramiko


def _apprise():
    import apprise

    return apprise


def destination_payloads(
    payload: Dict[str, Any],
    *,
    delivery_key: Optional[str],
    mode: str = "digest",
    test: bool = False,
) -> List[Dict[str, Any]]:
    """Build the JSON document(s) for a file/SFTP destination delivery."""
    base = dict(payload or {})
    if test:
        base = {
            "event": "job.test",
            "source": "wraith",
            "job": base.get("job") or {"id": 0, "name": "Wraith test message"},
            "items": [],
        }
    else:
        base.setdefault("event", "job.items")
        base.setdefault("source", "wraith")
        base.setdefault("items", [])
    if delivery_key:
        base["delivery_id"] = delivery_key
    base["delivered_at"] = _utc_now_iso()
    items = list(base.get("items") or [])
    if mode == "per_item" and not test and len(items) > 1:
        payloads = []
        for index, item in enumerate(items, start=1):
            payloads.append(
                {
                    **base,
                    "items": [item],
                    "item_index": index,
                    "item_count": len(items),
                }
            )
        return payloads
    return [base]


def delivery_filename(delivery_key: Optional[str], index: Optional[int] = None) -> str:
    raw = str(delivery_key or uuid.uuid4().hex)
    token = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")[:80]
    if not token:
        token = uuid.uuid4().hex[:16]
    if index is not None:
        token = f"{token}-{int(index):03d}"
    if not token.startswith("wraith-"):
        token = "wraith-" + token
    return token + ".json"


def safe_destination_error(exc: Any, url: str, channel_type: str) -> str:
    message = f"{type(exc).__name__}: {exc}"
    if url:
        message = message.replace(url, mask_channel_url(url, channel_type))
    if channel_type == "sftp":
        try:
            password = parse_sftp_url(url).get("password")
        except Exception:
            password = None
        if password:
            message = message.replace(password, "••••")
    return message[:1000]


def _ensure_inside_root(directory: str) -> None:
    root = os.path.realpath(local_delivery_root())
    resolved = os.path.realpath(directory)
    if os.path.commonpath([root, resolved]) != root:
        raise ValueError("Local destination must stay inside the configured delivery directory.")


def _write_local(destination_url: str, files: List[Tuple[str, bytes]]) -> int:
    directory = resolve_local_delivery_path(destination_url)
    os.makedirs(directory, mode=0o750, exist_ok=True)
    if not os.path.isdir(directory):
        raise ValueError("Local destination is not a directory.")
    _ensure_inside_root(directory)
    total = 0
    for filename, data in files:
        target = os.path.join(directory, filename)
        if os.path.dirname(os.path.realpath(target)) != os.path.realpath(directory):
            raise ValueError("Local delivery filename is invalid.")
        fd, temporary = tempfile.mkstemp(prefix=".wraith-delivery-", suffix=".tmp", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, data)
            os.fsync(fd)
            os.close(fd)
            fd = -1
            os.replace(temporary, target)
        finally:
            if fd != -1:
                os.close(fd)
            if os.path.exists(temporary):
                os.unlink(temporary)
        total += len(data)
    return total


def _sha256_fingerprint(key) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _sftp_host_key_policy(paramiko, config: Dict[str, Any]):
    expected = (config.get("host_key") or "").strip()
    if expected:
        normalized = expected.replace("SHA256:", "").rstrip("=")

        class FingerprintPolicy(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client, hostname, key):
                actual = _sha256_fingerprint(key).replace("SHA256:", "").rstrip("=")
                if actual != normalized:
                    raise paramiko.SSHException(
                        "SFTP host key fingerprint does not match host_key."
                    )
                client.get_host_keys().add(hostname, key.get_name(), key)

        return FingerprintPolicy()
    if config.get("insecure"):
        return paramiko.AutoAddPolicy()
    return paramiko.RejectPolicy()


def _ensure_remote_dir(sftp, remote_dir: str) -> None:
    normalized = posixpath.normpath(remote_dir or "/")
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    current = "/"
    for part in [segment for segment in normalized.split("/") if segment]:
        current = posixpath.join(current, part)
        try:
            sftp.stat(current)
        except FileNotFoundError:
            sftp.mkdir(current)


def _upload_sftp(destination_url: str, files: List[Tuple[str, bytes]]) -> int:
    config = parse_sftp_url(destination_url)
    paramiko = _paramiko()
    client = paramiko.SSHClient()
    total = 0
    try:
        if not config.get("host_key") and not config.get("insecure"):
            known_hosts = config.get("known_hosts")
            if known_hosts:
                if not os.path.exists(known_hosts):
                    raise ValueError("SFTP known_hosts file was not found.")
                client.load_host_keys(known_hosts)
            else:
                client.load_system_host_keys()
        client.set_missing_host_key_policy(_sftp_host_key_policy(paramiko, config))
        has_password = config.get("password") is not None
        key_path = config.get("key")
        use_default_keys = not has_password and not key_path
        client.connect(
            hostname=config["host"],
            port=config["port"],
            username=config["username"],
            password=config.get("password"),
            key_filename=key_path,
            passphrase=config.get("passphrase"),
            timeout=config["timeout"],
            banner_timeout=config["timeout"],
            auth_timeout=config["timeout"],
            allow_agent=use_default_keys,
            look_for_keys=use_default_keys,
        )
        sftp = client.open_sftp()
        try:
            remote_dir = config["path"]
            _ensure_remote_dir(sftp, remote_dir)
            for filename, data in files:
                final_path = posixpath.join(remote_dir, filename)
                temp_path = posixpath.join(remote_dir, f".{filename}.{uuid.uuid4().hex[:8]}.tmp")
                try:
                    with sftp.file(temp_path, "wb") as handle:
                        handle.write(data)
                        handle.flush()
                    try:
                        sftp.rename(temp_path, final_path)
                    except Exception:
                        try:
                            sftp.remove(final_path)
                        except Exception:
                            pass
                        sftp.rename(temp_path, final_path)
                except Exception:
                    try:
                        sftp.remove(temp_path)
                    except Exception:
                        pass
                    raise
                total += len(data)
        finally:
            try:
                sftp.close()
            except Exception:
                pass
    finally:
        try:
            client.close()
        except Exception:
            pass
    return total


def _apprise_message(payload: Dict[str, Any], *, test: bool = False) -> Tuple[str, str]:
    job = payload.get("job") if isinstance(payload.get("job"), dict) else {}
    job_name = str(job.get("name") or "Wraith job")
    if test or payload.get("event") == "job.test":
        return f"Wraith — {job_name}", "Wraith test notification: this channel is connected."
    items = payload.get("items") if isinstance(payload.get("items"), list) else []
    title = f"Wraith — {job_name} ({len(items)} item{'s' if len(items) != 1 else ''})"
    lines: List[str] = []
    for item in items[:MAX_APPRISE_ITEMS]:
        if not isinstance(item, dict):
            continue
        label = str(item.get("title") or item.get("url") or "(untitled)")
        url = str(item.get("url") or "")
        content = str(item.get("content") or "").strip()
        if len(content) > MAX_APPRISE_CONTENT:
            content = content[: MAX_APPRISE_CONTENT - 3].rstrip() + "…"
        line = f"• {label}"
        if url:
            line += f"\n  {url}"
        if content:
            line += f"\n  {content}"
        lines.append(line)
    if len(items) > MAX_APPRISE_ITEMS:
        lines.append(f"…and {len(items) - MAX_APPRISE_ITEMS} more in Wraith")
    if not lines:
        lines.append("No selected items.")
    return title, "\n".join(lines)


def _send_apprise(destination_url: str, messages: List[Tuple[str, str]]) -> int:
    apprise = _apprise()
    total = 0
    try:
        client = apprise.Apprise()
        if not client.add(destination_url) or len(client) == 0:
            raise ValueError("Invalid Apprise destination.")
        body_format = getattr(getattr(apprise, "NotifyFormat", None), "TEXT", None)
        for title, body in messages:
            kwargs: Dict[str, Any] = {"title": title, "body": body}
            if body_format is not None:
                kwargs["body_format"] = body_format
            result = client.notify(**kwargs)
            if not result:
                raise RuntimeError("Apprise notification failed.")
            total += len(body.encode("utf-8")) + len(title.encode("utf-8"))
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise
        raise RuntimeError(f"Apprise notification failed ({type(exc).__name__}).") from exc
    return total


def deliver_destination(
    channel_type: str,
    destination_url: str,
    payload: Dict[str, Any],
    *,
    delivery_key: Optional[str] = None,
    mode: str = "digest",
    test: bool = False,
) -> DeliveryResult:
    """Deliver selected results to an SFTP, local-folder or Apprise destination."""
    started = time.monotonic()
    sent = 0
    total_bytes = 0
    requests_sent = 0
    try:
        payloads = destination_payloads(payload, delivery_key=delivery_key, mode=mode, test=test)
        if channel_type in ("sftp", "local"):
            files: List[Tuple[str, bytes]] = []
            for index, document in enumerate(payloads, start=1):
                filename = delivery_filename(
                    delivery_key,
                    index if len(payloads) > 1 else None,
                )
                data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
                files.append((filename, data))
            if channel_type == "local":
                total_bytes = _write_local(destination_url, files)
            else:
                total_bytes = _upload_sftp(destination_url, files)
            requests_sent = len(files)
            sent = 1 if test else sum(len(document.get("items") or []) for document in payloads)
        elif channel_type == "apprise":
            messages = [_apprise_message(document, test=test) for document in payloads]
            total_bytes = _send_apprise(destination_url, messages)
            requests_sent = len(messages)
            sent = 1 if test else sum(len(document.get("items") or []) for document in payloads)
        else:
            raise ValueError(f"Unsupported destination type: {channel_type}.")
    except Exception as exc:
        return DeliveryResult(
            "error",
            None,
            safe_destination_error(exc, destination_url, channel_type),
            sent,
            bytes_sent=total_bytes,
            requests=requests_sent,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    return DeliveryResult(
        "ok",
        None,
        None,
        sent,
        bytes_sent=total_bytes,
        requests=requests_sent,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
