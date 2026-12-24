"""Browser runtime selection and stealth-friendly launch defaults.

Uses Patchright (patched Chromium driver) when installed, falling back to
vanilla Playwright for local development environments.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

from anonymity.useragents import random_user_agent


def load_sync_playwright() -> Tuple[Callable, bool]:
    """Return (sync_playwright, using_patchright)."""
    try:
        from patchright.sync_api import sync_playwright  # type: ignore

        return sync_playwright, True
    except Exception:
        from playwright.sync_api import sync_playwright  # type: ignore

        return sync_playwright, False


def launch_args(stealth: bool) -> list[str]:
    if stealth:
        # Patchright patches Chromium's automation flags itself; avoid passing
        # flags it deliberately removes because they are detection signals.
        return ["--disable-background-networking", "--no-first-run"]
    return [
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-sync",
        "--no-first-run",
        "--disable-features=Translate,MediaRouter,OptimizationHints",
    ]


def context_options(stealth: bool, verify_tls: bool) -> Dict[str, Any]:
    options: Dict[str, Any] = {
        "locale": "en-US",
        "ignore_https_errors": not verify_tls,
    }
    # Patchright docs: do not inject custom headers/user agents when stealth is
    # enabled; a synthetic UA is itself a fingerprint signal.
    if not stealth:
        options["user_agent"] = random_user_agent()
    return options
