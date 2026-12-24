"""Small internal HTTP client for calling the Wraith API from the MCP server."""
from __future__ import annotations

from typing import Any, Dict, Optional

import httpx


class WraithAPI:
    def __init__(self, base_url: str, token: str = "", headers: Optional[Dict[str, str]] = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        merged: Dict[str, str] = {"X-Internal-Token": token} if token else {}
        if headers:
            merged.update(headers)
        self.client = httpx.Client(timeout=180.0, headers=merged)

    def request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        response = self.client.request(method, self.base_url + path, json=payload)
        if response.status_code >= 400:
            text = response.text[:1200]
            raise RuntimeError(f"API {method} {path} -> HTTP {response.status_code}: {text}")
        return response.json() if response.content else {}

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        return self.request("POST", path, payload)

    def patch(self, path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        return self.request("PATCH", path, payload)

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def get_text(self, path: str) -> str:
        response = self.client.get(self.base_url + path)
        if response.status_code >= 400:
            raise RuntimeError(f"API GET {path} -> HTTP {response.status_code}: {response.text[:1200]}")
        return response.text
