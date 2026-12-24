"""Minimal Tor control-port client.

Used to ask Tor for a fresh circuit (``SIGNAL NEWNYM``), which changes the exit
node.  Authentication supports the standard cookie file or a password.  No
external dependency beyond the standard library so the container stays small.
"""

import binascii
import hashlib
import logging
import os
import socket
import threading
import time
from typing import Optional

from .config import TorConfig

logger = logging.getLogger(__name__)

_SOCKS_SCHEME_PREFIXES = ("socks5h://", "socks5://", "socks4a://", "socks4://")


def parse_socks_endpoint(url: str) -> tuple:
    """Return (host, port) from a SOCKS URL such as ``socks5h://tor:9050``."""
    value = url
    for prefix in _SOCKS_SCHEME_PREFIXES:
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    if "@" in value:  # credentials in the URL
        value = value.rsplit("@", 1)[1]
    host, _, port = value.rpartition(":")
    if not host:
        return value, 9050
    return host, int(port)


def isolated_socks_url(socks_url: str, isolation_key: str) -> str:
    """Add a deterministic SOCKS username token for Tor stream isolation.

    Tor with ``IsolateSOCKSAuth`` maps distinct SOCKS credentials to distinct
    circuits. The token is hashed so source/job names never reach Tor logs.
    """
    if not isolation_key:
        return socks_url
    scheme, sep, rest = socks_url.partition("://")
    if not sep:
        scheme, rest = "socks5h", socks_url
    # Drop any existing credentials before adding the isolation token.
    rest = rest.rsplit("@", 1)[-1]
    token = hashlib.sha256(isolation_key.encode("utf-8")).hexdigest()[:16]
    return f"{scheme}://wraith-{token}:x@{rest}"


class TorController:
    """Health-check and circuit rotation for a local/remote Tor daemon."""

    def __init__(self, config: TorConfig):
        self.config = config
        self._lock = threading.Lock()
        self._available: Optional[bool] = None
        self._available_at = 0.0
        self._last_renew = 0.0
        self._renew_failures = 0

    # -- health ---------------------------------------------------------
    def is_available(self, force: bool = False, ttl: float = 30.0) -> bool:
        """Check whether the SOCKS port accepts connections (cached)."""
        if not self.config.enabled:
            return False
        now = time.monotonic()
        if (
            not force
            and self._available is not None
            and now - self._available_at < ttl
        ):
            return self._available

        host, port = parse_socks_endpoint(self.config.socks_url)
        try:
            with socket.create_connection((host, port), timeout=1.5):
                available = True
        except OSError:
            available = False
        self._available = available
        self._available_at = now
        if not available:
            logger.warning("Tor SOCKS endpoint %s:%s is not reachable", host, port)
        return available

    @property
    def proxies(self) -> dict:
        return self.config.proxies

    # -- control protocol ----------------------------------------------
    def _authenticate(self, sock: socket.socket, reader) -> None:
        if self.config.password:
            password = self.config.password.replace("\\", "\\\\").replace('"', '\\"')
            payload = f'AUTHENTICATE "{password}"\r\n'.encode()
        elif self.config.cookie_path and os.path.exists(self.config.cookie_path):
            with open(self.config.cookie_path, "rb") as handle:
                cookie = binascii.hexlify(handle.read()).decode()
            payload = f"AUTHENTICATE {cookie}\r\n".encode()
        else:
            payload = b"AUTHENTICATE\r\n"

        sock.sendall(payload)
        self._read_status(reader, "AUTHENTICATE")

    def _read_status(self, reader, operation: str) -> None:
        while True:
            line = reader.readline()
            if not line:
                raise ConnectionError("Tor control connection closed")
            text = line.decode("utf-8", "replace").strip()
            if text.startswith("250 "):
                return
            if text.startswith("250-") or text.startswith("250+"):
                continue
            if text.startswith("5"):
                raise RuntimeError(f"Tor control {operation} failed: {text}")
            # 4xx are transient warnings; keep reading for the final status.
            if text.startswith("4"):
                raise RuntimeError(f"Tor control {operation} failed: {text}")

    def renew_circuit(self) -> bool:
        """Ask Tor for a new circuit.  Returns True on success."""
        if not self.config.enabled or not self.is_available():
            return False

        with self._lock:
            try:
                with socket.create_connection(
                    (self.config.control_host, self.config.control_port),
                    timeout=self.config.control_timeout,
                ) as sock:
                    sock.settimeout(self.config.control_timeout)
                    reader = sock.makefile("rb")
                    self._authenticate(sock, reader)
                    sock.sendall(b"SIGNAL NEWNYM\r\n")
                    self._read_status(reader, "SIGNAL NEWNYM")
                self._last_renew = time.monotonic()
                self._renew_failures = 0
                logger.info("Requested a fresh Tor circuit (NEWNYM)")
                return True
            except (OSError, RuntimeError, ConnectionError) as exc:
                self._renew_failures += 1
                logger.warning("Could not rotate Tor circuit: %s", exc)
                return False

    @property
    def seconds_since_renew(self) -> float:
        if self._last_renew == 0.0:
            return float("inf")
        return time.monotonic() - self._last_renew

    def status(self) -> dict:
        return {
            "enabled": self.config.enabled,
            "socks": self.config.socks_url,
            "control": f"{self.config.control_host}:{self.config.control_port}",
            "available": self.is_available(),
            "seconds_since_renew": (
                None
                if self._last_renew == 0.0
                else round(self.seconds_since_renew, 1)
            ),
        }


def check_tor_exit(proxies: dict, timeout: float = 15.0) -> Optional[dict]:
    """Ask the Tor check service which exit node is in use."""
    import requests

    try:
        response = requests.get(
            "https://check.torproject.org/api/ip",
            proxies=proxies,
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()
        return response.json()
    except Exception as exc:  # pragma: no cover - network dependent
        logger.warning("Tor exit check failed: %s", exc)
        return None
