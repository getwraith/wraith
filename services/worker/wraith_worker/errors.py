"""Shared scraping errors and run result types."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from wraith_worker.extract import ScrapedDocument


class ScriptError(ValueError):
    """Invalid per-site script or an action the engine cannot perform."""


class ScrapeError(RuntimeError):
    """A run failed while fetching or extracting."""


@dataclass
class RunResult:
    items: List[ScrapedDocument] = field(default_factory=list)
    route: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    diagnostics: Dict[str, Any] = field(default_factory=dict)
