"""Per-source request pacing shared by discovery, follow and file downloads."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

from anonymity.egress import EgressError


class RequestPacer:
    """Enforce start-to-start interval, concurrency and total request limits."""

    def __init__(
        self,
        *,
        min_interval_seconds: float = 0.0,
        max_concurrency: int = 1,
        max_requests_per_run: int = 0,
    ) -> None:
        self.min_interval_seconds = max(0.0, float(min_interval_seconds or 0.0))
        self.max_concurrency = max(1, int(max_concurrency or 1))
        self.max_requests_per_run = max(0, int(max_requests_per_run or 0))
        self._condition = threading.Condition()
        self._schedule = threading.Lock()
        self._active = 0
        self._requests = 0
        self._next_start = 0.0

    @property
    def requests(self) -> int:
        with self._condition:
            return self._requests

    @property
    def active(self) -> int:
        with self._condition:
            return self._active

    def _acquire(self) -> None:
        with self._schedule:
            with self._condition:
                while self._active >= self.max_concurrency:
                    self._condition.wait()
                if (
                    self.max_requests_per_run
                    and self._requests >= self.max_requests_per_run
                ):
                    raise EgressError("Request limit for this source run was reached.")
            if self.min_interval_seconds > 0:
                now = time.monotonic()
                delay = self._next_start - now
                if delay > 0:
                    time.sleep(delay)
            now = time.monotonic()
            self._next_start = (
                max(now, self._next_start) + self.min_interval_seconds
            )
            with self._condition:
                self._active += 1
                self._requests += 1

    def _release(self) -> None:
        with self._condition:
            self._active = max(0, self._active - 1)
            self._condition.notify_all()

    @contextmanager
    def slot(self) -> Iterator[None]:
        self._acquire()
        try:
            yield
        finally:
            self._release()


class PacedEgress:
    """Transparent egress proxy applying the source throttle to every call."""

    _wraith_paced = True

    def __init__(self, inner: Any, throttle: Optional[Dict[str, Any]] = None) -> None:
        self._inner = inner
        config = throttle or {}
        self.pacer = RequestPacer(
            min_interval_seconds=float(config.get("min_interval_seconds", 0.0) or 0.0),
            max_concurrency=int(config.get("max_concurrency", 1) or 1),
            max_requests_per_run=int(config.get("max_requests_per_run", 0) or 0),
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def request_slot(self):
        return self.pacer.slot()

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        with self.pacer.slot():
            inner_request = getattr(self._inner, "request", None)
            if callable(inner_request):
                return inner_request(method, url, **kwargs)
            getter = getattr(self._inner, "get", None)
            if callable(getter):
                try:
                    return getter(url, **kwargs)
                except TypeError as exc:
                    if "unexpected keyword argument" in str(exc):
                        return getter(url)
                    raise
            raise AttributeError("Egress client does not support requests.")

    def get(self, url: str, **kwargs: Any) -> Any:
        with self.pacer.slot():
            getter = getattr(self._inner, "get", None)
            if callable(getter):
                return getter(url, **kwargs)
            return self._inner.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        with self.pacer.slot():
            poster = getattr(self._inner, "post", None)
            if callable(poster):
                return poster(url, **kwargs)
            return self._inner.request("POST", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> Any:
        with self.pacer.slot():
            header = getattr(self._inner, "head", None)
            if callable(header):
                return header(url, **kwargs)
            return self._inner.request("HEAD", url, **kwargs)

    def get_text(self, url: str, **kwargs: Any) -> str:
        with self.pacer.slot():
            getter = getattr(self._inner, "get_text", None)
            if callable(getter):
                return getter(url, **kwargs)
            response = self._inner.get(url, **kwargs)
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            return response.text

    def get_bytes(self, url: str, **kwargs: Any) -> bytes:
        with self.pacer.slot():
            getter = getattr(self._inner, "get_bytes", None)
            if callable(getter):
                return getter(url, **kwargs)
            response = self._inner.get(url, **kwargs)
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            return response.content


def paced_egress(egress: Any, script: Optional[Dict[str, Any]] = None) -> Any:
    """Wrap an egress client once when the recipe declares a throttle."""
    if getattr(egress, "_wraith_paced", False):
        return egress
    throttle = (script or {}).get("throttle") if isinstance(script, dict) else None
    if not throttle:
        return egress
    return PacedEgress(egress, throttle)
