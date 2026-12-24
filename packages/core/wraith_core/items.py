"""Generic Wraith item schema shared by sources, workflows and delivery."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

CORE_FIELDS = ("title", "url", "content", "published", "source")


@dataclass
class Item:
    title: str = ""
    url: str = ""
    content: str = ""
    published: Optional[str] = None
    source: str = ""
    fields: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: Dict[str, Any]) -> "Item":
        known = {key: data.get(key) for key in CORE_FIELDS}
        extra = {
            str(key): value
            for key, value in data.items()
            if key not in CORE_FIELDS and key not in ("fields", "metadata")
        }
        fields = dict(data.get("fields") or {})
        fields.update(extra)
        return cls(
            title=str(known.get("title") or ""),
            url=str(known.get("url") or ""),
            content=str(known.get("content") or ""),
            published=known.get("published"),
            source=str(known.get("source") or ""),
            fields=fields,
            metadata=dict(data.get("metadata") or {}),
        )

    @classmethod
    def from_scraped(cls, document) -> "Item":
        return cls(
            title=document.title or "",
            url=document.url or "",
            content=document.text or "",
            published=getattr(document, "published", None),
            source=document.source or "",
            fields=dict((getattr(document, "metadata", None) or {}).get("fields") or {}),
            metadata=dict(getattr(document, "metadata", None) or {}),
        )

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "content": self.content,
            "published": self.published,
            "source": self.source,
            "fields": dict(self.fields),
            "metadata": dict(self.metadata),
        }

    def to_public(self, content_limit: Optional[int] = 2000) -> Dict[str, Any]:
        content = self.content or ""
        if content_limit is not None:
            content = content[:content_limit]
        return {
            "title": self.title,
            "url": self.url,
            "content": content,
            "published": self.published,
            "source": self.source,
            "fields": dict(self.fields),
        }

    def to_delivery(self) -> Dict[str, Any]:
        analysis = self.metadata.get("analysis") or {}
        return {
            "url": self.url,
            "title": self.title or self.url,
            "published": self.published,
            "content": (self.content or "")[:700],
            "source": self.source,
            "fields": dict(self.fields),
            "summary": analysis.get("summary") or "",
            "category": analysis.get("category") or "",
            "tags": analysis.get("tags") or [],
            "relevant": analysis.get("relevant"),
        }

    def get(self, path: str, default: Any = None) -> Any:
        """Read a core field or ``fields.<name>`` for sort/dedupe keys."""
        if path.startswith("fields."):
            return self.fields.get(path.split(".", 1)[1], default)
        if path in CORE_FIELDS:
            return getattr(self, path, default)
        return self.fields.get(path, default)
