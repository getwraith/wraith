"""Anonymity / egress layer.

All outbound scraping traffic should go through :func:`get_egress`.  The layer
supports Tor (with circuit rotation), a rotating pool of free proxies, a hybrid
of both, or a deliberately explicit ``direct`` mode for debugging.

Nothing in this package promises perfect anonymity; it removes the obvious
network-level traces (origin IP, DNS lookups, cookies, stable User-Agent,
proxy environment variables) and documents the remaining ones.
"""

from .config import EgressConfig
from .egress import EgressClient, EgressError, get_egress, configure_egress

__all__ = [
    "EgressConfig",
    "EgressClient",
    "EgressError",
    "get_egress",
    "configure_egress",
]
