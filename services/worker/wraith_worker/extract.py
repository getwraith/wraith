"""Generic content extraction helpers (HTML, feeds, sitemaps)."""

import datetime
import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from wraith_worker.date_extract import (
    _extract_from_dutch_text,
    _extract_from_geplaatst_op,
    _extract_from_jsonld,
    _extract_from_meta,
    _extract_from_time_element,
    _parse_date_string,
)

logger = logging.getLogger(__name__)

REMOVE_TAGS = (
    "script",
    "style",
    "noscript",
    "svg",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "iframe",
    "button",
)

CONTENT_SELECTORS = (
    "article",
    "main",
    "[role='main']",
    ".post-content",
    ".article-content",
    ".entry-content",
    ".content",
    "#content",
)

TITLE_SELECTORS = ("meta[property='og:title']", "meta[name='twitter:title']", "h1", "title")


@dataclass
class ScrapedDocument:
    """A single scraped page, independent of any storage backend."""

    source: str
    url: str
    title: str
    text: str
    published: Optional[str] = None
    fetched_at: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )
    metadata: Dict[str, str] = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        payload = f"{self.url}\n{self.title}\n{self.text}".encode("utf-8", "replace")
        return hashlib.sha256(payload).hexdigest()

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "url": self.url,
            "title": self.title,
            "text": self.text,
            "published": self.published,
            "fetched_at": self.fetched_at,
            "metadata": self.metadata,
        }


def parse_html(html: str) -> BeautifulSoup:
    """Parse with lxml when available (typically 2-4x faster than html.parser)."""
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # lxml may be absent or reject the document
        return BeautifulSoup(html, "html.parser")


def _text_of(element) -> str:
    if element is None:
        return ""
    return clean_text(element.get_text(" ", strip=True))


_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)
_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def clean_text(value: str) -> str:
    """Normalise extracted text.

    Feed sources wrap values in ``<![CDATA[ ... ]]>`` and often embed HTML
    inside that payload; both would otherwise reach the database verbatim.
    """
    if not value:
        return ""
    text = str(value)
    while "<![CDATA[" in text:
        text = _CDATA_RE.sub(r"\1", text)
    if "&" in text or _TAG_RE.search(text):
        # Resolve entities and drop any HTML carried inside the payload.
        text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def find_title(soup: BeautifulSoup, selectors: Optional[Dict[str, str]] = None) -> str:
    if selectors and selectors.get("title"):
        value = _text_of(soup.select_one(selectors["title"]))
        if value:
            return value
    for selector in TITLE_SELECTORS:
        element = soup.select_one(selector)
        if element is None:
            continue
        value = element.get("content") if element.name == "meta" else _text_of(element)
        if value:
            return str(value).strip()
    return ""


def find_publish_date(soup: BeautifulSoup) -> Optional[str]:
    """Return an ISO date string using the same heuristics as the legacy loader."""
    for extractor in (
        _extract_from_jsonld,
        _extract_from_meta,
        _extract_from_time_element,
        _extract_from_geplaatst_op,
        _extract_from_dutch_text,
    ):
        try:
            value = extractor(soup)
        except Exception:  # pragma: no cover - extraction is best effort
            value = None
        if value:
            return value.isoformat()
    return None


def find_publish_date_from_text(text: str) -> Optional[str]:
    value = _parse_date_string(text.strip()) if text else None
    if value:
        return value.isoformat()
    return None


def extract_text(
    soup: BeautifulSoup, selectors: Optional[Dict[str, str]] = None
) -> str:
    for tag in soup(REMOVE_TAGS):
        tag.decompose()

    node = None
    if selectors and selectors.get("content"):
        node = soup.select_one(selectors["content"])
    if node is None:
        for selector in CONTENT_SELECTORS:
            node = soup.select_one(selector)
            if node is not None:
                break
    if node is None:
        node = soup.body or soup

    paragraphs = [p.get_text(" ", strip=True) for p in node.find_all(["p", "h2", "h3", "li"])]
    paragraphs = [re.sub(r"\s+", " ", p) for p in paragraphs if p and p.strip()]
    if paragraphs:
        return "\n\n".join(paragraphs)
    return re.sub(r"[ \t]+", " ", node.get_text("\n", strip=True)).strip()


def extract_article(
    html: str,
    url: str,
    selectors: Optional[Dict[str, str]] = None,
    source: str = "",
    metadata: Optional[Dict[str, str]] = None,
) -> ScrapedDocument:
    """Turn an HTML page into a :class:`ScrapedDocument`."""
    soup = parse_html(html)
    title = find_title(soup, selectors)
    published = find_publish_date(soup)
    text = extract_text(soup, selectors)
    return ScrapedDocument(
        source=source or urlparse(url).netloc,
        url=url,
        title=title,
        text=text,
        published=published,
        metadata=dict(metadata or {}),
    )


def extract_links(
    html: str,
    base_url: str,
    selectors: Optional[Dict[str, str]] = None,
) -> List[str]:
    """Extract item links from a listing page."""
    soup = parse_html(html)
    selectors = selectors or {}
    item_selector = selectors.get("item")
    link_selector = selectors.get("link")

    links: List[str] = []
    if item_selector:
        items = soup.select(item_selector)
        for item in items:
            anchor = item.select_one(link_selector) if link_selector else item
            href = anchor.get("href") if anchor is not None else None
            if not href and anchor is not None and anchor.name != "a":
                child = anchor.select_one("a[href]")
                href = child.get("href") if child else None
            if href:
                links.append(urljoin(base_url, href))
    else:
        for anchor in soup.select("a[href]"):
            href = anchor.get("href")
            if href:
                links.append(urljoin(base_url, href))

    seen = set()
    unique = []
    for link in links:
        link = link.split("#", 1)[0]
        if link not in seen:
            seen.add(link)
            unique.append(link)
    return unique


def origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def same_registrable_host(url: str, base_url: str) -> bool:
    """Cheap same-site check (host or subdomain of the base host)."""
    a = urlparse(url).netloc.lower()
    b = urlparse(base_url).netloc.lower()
    if not a or not b:
        return False
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def filter_links(
    links: Iterable[str],
    base_url: str,
    url_prefix: Optional[str] = None,
    same_site: bool = False,
    exclude_extensions: bool = True,
) -> List[str]:
    result = []
    seen = set()
    for link in links:
        if link in seen:
            continue
        parsed = urlparse(link)
        if parsed.scheme not in ("http", "https"):
            continue
        if same_site and not same_registrable_host(link, base_url):
            continue
        if url_prefix and not link.startswith(url_prefix):
            continue
        if exclude_extensions:
            path = parsed.path.lower()
            if path.endswith(
                (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".ico")
            ):
                continue
        seen.add(link)
        result.append(link)
    return result
