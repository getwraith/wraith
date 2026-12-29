import gzip
import io
import tarfile
import time

import pytest

from wraith_worker.engine import run_feed, run_site, validate_script
from wraith_worker.errors import ScrapeError
from wraith_worker.pacing import PacedEgress


TEX_EXTRACT_OPTIONS = {
    "pattern": r"(?:^|[^\\])(?:\\\\)*%(?P<value>.*)$",
    "group": "value",
    "ignore_blocks": [
        {
            "start": r"\\begin\{(verbatim\*?|Verbatim|lstlisting|minted|alltt)\}",
            "end": r"\\end\{(verbatim\*?|Verbatim|lstlisting|minted|alltt)\}",
        }
    ],
    "ignore_inline": [r"(?<!\\)\\verb\*?([^\sA-Za-z])(.*?)\1"],
    "strip": r"^[%\s]+",
    "trim": True,
    "skip": [
        r"^(?:!TEX\b|!BIB\b|-\*-)",
        r"^[-=_*~#.\s]{2,}$",
    ],
    "ignore_empty": True,
    "max_matches": 200,
    "max_chars": 20_000,
}


class _Response:
    status_code = 200
    headers = {}

    def __init__(self, content, url="https://example.com/"):
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.content = content
        self.text = content.decode("utf-8", "replace")
        self.url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")
        return None


class _Egress:
    last_route = "tor"

    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.active = 0
        self.max_active = 0

    def request(self, method, url, **kwargs):
        self.calls.append({"time": time.monotonic(), "method": method, "url": url})
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            response = self.handler(method, url, kwargs)
            response.url = response.url or url
            return response
        finally:
            self.active -= 1


ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2101.00001v1</id>
    <title>  First Paper  </title>
    <published>2026-01-02T03:04:05Z</published>
    <updated>2026-01-03T03:04:05Z</updated>
    <summary>First summary &amp; notes</summary>
    <author><name>Ada Lovelace</name></author>
    <category term="cond-mat.soft"/>
    <link rel="alternate" href="http://arxiv.org/abs/2101.00001v1"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2101.00002v1</id>
    <title>Second Paper</title>
    <published>2026-01-04T03:04:05Z</published>
    <summary>Second summary</summary>
    <author><name>Grace Hopper</name></author>
    <category term="math.OC"/>
    <link href="http://arxiv.org/abs/2101.00002v1"/>
  </entry>
</feed>
"""

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <title>Site feed</title>
  <item>
    <title>RSS entry</title>
    <link>https://example.com/posts/one</link>
    <pubDate>Mon, 05 Jan 2026 10:00:00 GMT</pubDate>
    <description>Feed description</description>
    <author>editor@example.com</author>
    <category>news</category>
  </item>
</channel></rss>
"""


def _tar_gz(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, payload in entries:
            data = payload.encode() if isinstance(payload, str) else payload
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_feed_extractor_reads_atom_fields_nested_paths_attributes_and_regex_transforms():
    handler = lambda method, url, kwargs: _Response(ATOM, "https://export.arxiv.org/api/query")
    egress = _Egress(handler)
    recipe = {
        "extractor": "feed",
        "feed": {
            "url": "https://export.arxiv.org/api/query",
            "item": "entry",
            "fields": {
                "title": {"from": "title", "transforms": ["collapse_whitespace"]},
                "url": "id",
                "published": {"from": "published", "transforms": ["date"]},
                "content": {"from": "summary", "transforms": ["unescape"]},
                "arxiv_id": {"from": "id", "regex": "/([^/]+)$", "group": 1},
                "author": "author.name",
                "category": "category@term",
            },
            "max_items": 10,
        },
    }
    script, errors = validate_script(recipe)
    assert errors == []
    result = run_feed({"name": "Feed", "base_url": "https://arxiv.org/"}, script, egress)
    assert len(result.items) == 2
    first = result.items[0]
    assert first.title == "First Paper"
    assert first.url == "http://arxiv.org/abs/2101.00001v1"
    assert first.published == "2026-01-02"
    assert first.text == "First summary & notes"
    assert first.metadata["fields"] == {
        "arxiv_id": "2101.00001v1",
        "author": "Ada Lovelace",
        "category": "cond-mat.soft",
    }
    # Atom <link href=...> is usable even when mapped by path alone.
    recipe["feed"]["fields"]["url"] = "link"
    script, errors = validate_script(recipe)
    assert errors == []
    result = run_feed({"name": "Feed", "base_url": "https://arxiv.org/"}, script, _Egress(handler))
    assert result.items[0].url == "http://arxiv.org/abs/2101.00001v1"


def test_feed_extractor_reads_rss_fields():
    script, errors = validate_script(
        {
            "feed": {
                "url": "https://example.com/feed.xml",
                "item": "item",
                "fields": {
                    "title": "title",
                    "url": "link",
                    "published": "pubDate",
                    "content": "description",
                    "author": "author",
                    "category": "category",
                },
            }
        }
    )
    assert errors == []
    result = run_feed({"name": "RSS", "base_url": "https://example.com/"}, script, _Egress(lambda *a: _Response(RSS)))
    assert len(result.items) == 1
    item = result.items[0]
    assert item.title == "RSS entry"
    assert item.url == "https://example.com/posts/one"
    assert item.text == "Feed description"
    assert item.metadata["fields"]["author"] == "editor@example.com"
    assert item.metadata["fields"]["category"] == "news"

    script2, errors2 = validate_script(
        {
            "feed": {
                "url": "https://example.com/feed.xml",
                "item": "item",
                "fields": {"title": "title", "published": {"from": "pubDate", "transforms": ["date"]}},
            }
        }
    )
    assert errors2 == []
    rss2 = run_feed({"name": "RSS", "base_url": "https://example.com/"}, script2, _Egress(lambda *a: _Response(RSS)))
    assert rss2.items[0].published == "2026-01-05"


def test_feed_extractor_rejects_invalid_or_unsafe_xml_cleanly():
    recipe = {
        "feed": {
            "url": "https://example.com/feed.xml",
            "item": "entry",
            "fields": {"title": "title", "url": "link"},
        }
    }
    script, errors = validate_script(recipe)
    assert errors == []
    for payload in ("<not xml", '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><feed>&e;</feed>'):
        with pytest.raises(ScrapeError, match="valid or safe XML"):
            run_feed({"name": "Bad", "base_url": "https://example.com/"}, script, _Egress(lambda *a: _Response(payload, "https://example.com/feed.xml")))


def test_example_recipes_are_valid():
    from pathlib import Path

    examples_dir = Path(__file__).resolve().parents[3] / "examples"
    examples = [path for path in sorted(examples_dir.glob("*.yaml")) if path.name != "live-format-sources.yaml"]
    assert len(examples) >= 5
    for example in examples:
        script, errors = validate_script(example.read_text())
        assert errors == [], (example.name, errors)
        assert script.get("files"), example.name
    arxiv_script, errors = validate_script((examples_dir / "arxiv-source.yaml").read_text())
    assert errors == []
    assert arxiv_script["extractor"] == "feed"
    assert arxiv_script["throttle"]["min_interval_seconds"] == 3.0
    assert arxiv_script["files"]["include"] == ["**/*.tex"]


def test_recipe_validation_reports_unknown_options_and_clamps_throttle():
    _, errors = validate_script(
        {
            "steps": [{"goto": "/"}],
            "extract": {"item": "article", "fields": {"title": "h2"}},
            "throttle": {"min_interval_seconds": 3, "max_concurrency": 1, "max_requests_per_run": 10, "bogus": 1},
            "files": {"url": "https://example.com/{id}", "content": {"transform": "extract_lines", "options": {"pattern": "%(?P<value>.*)$", "group": "value"}}, "bad": True},
        }
    )
    joined = " ".join(errors)
    assert "throttle" in joined and "bogus" in joined
    assert "files" in joined and "bad" in joined

    for bad_throttle in (
        {"min_interval_seconds": -1},
        {"max_concurrency": 0},
        {"min_interval_seconds": "fast"},
        {"max_requests_per_run": -2},
    ):
        _, errors = validate_script({"throttle": bad_throttle})
        assert errors, bad_throttle

    script, errors = validate_script(
        {
            "steps": [{"goto": "/"}],
            "extract": {"item": "article", "fields": {"title": "h2"}, "follow_concurrency": 8},
            "throttle": {"min_interval_seconds": 99999, "max_concurrency": 99, "max_requests_per_run": 999999},
        }
    )
    assert errors == []
    assert script["throttle"]["min_interval_seconds"] == 3600.0
    assert script["throttle"]["max_concurrency"] == 16
    assert script["throttle"]["max_requests_per_run"] == 10000
    assert script["extract"]["follow_concurrency"] == 8

    script, errors = validate_script(
        {
            "steps": [{"goto": "/"}],
            "extract": {"item": "article", "fields": {"title": "h2"}},
            "throttle": {"min_interval_seconds": 3, "max_concurrency": 1},
        }
    )
    assert errors == []
    assert script["extract"]["follow_concurrency"] == 1


def test_recipe_validation_files_and_feed_option_errors_and_backward_compat():
    _, errors = validate_script(
        {"feed": {"url": "https://example.com/feed", "item": "entry", "fields": {"title": {"from": "title", "unknown": 1}}, "extra": True}}
    )
    joined = " ".join(errors)
    assert "feed" in joined and "extra" in joined and "unknown" in joined

    _, errors = validate_script(
        {"files": {"url": "https://example.com/{id}", "mode": "nope", "content": {"transform": "does_not_exist"}, "fields": {"x": {"bad": 1}}}}
    )
    joined = " ".join(errors)
    assert "files.mode" in joined and "does_not_exist" in joined and "bad" in joined

    script, errors = validate_script(
        {
            "steps": [{"action": "goto", "url": "/"}],
            "extract": {"item": "article", "fields": {"title": "h2"}, "article_fields": {"content": "p"}},
        }
    )
    assert errors == []
    assert "files" not in script and "throttle" not in script
    assert script["extract"]["follow_concurrency"] == 4


def test_arxiv_style_recipe_uses_feed_files_transform_and_throttle_only():
    archive = _tar_gz(
        [
            ("paper/main.tex", "% First paper note\n\\verb|% ignored|\n"),
            ("paper/appendix.tex", "% Appendix comment\n"),
            ("figure.png", b"\x89PNG\r\n"),
        ]
    )
    recipe = {
        "extractor": "feed",
        "throttle": {"min_interval_seconds": 0.06, "max_concurrency": 1, "max_requests_per_run": 10},
        "feed": {
            "url": "https://export.arxiv.org/api/query",
            "item": "entry",
            "fields": {
                "title": {"from": "title", "transforms": ["collapse_whitespace"]},
                "url": "id",
                "published": {"from": "published", "transforms": ["date"]},
                "content": "summary",
                "arxiv_id": {"from": "id", "regex": "/([^/]+)$", "group": 1},
            },
            "max_items": 5,
        },
        "files": {
            "url": "https://arxiv.org/src/{arxiv_id}",
            "include": ["**/*.tex"],
            "exclude": ["**/.*"],
            "mode": "merge",
            "content": {"transform": "extract_lines", "options": TEX_EXTRACT_OPTIONS},
            "max_archive_bytes": 2_000_000,
            "max_uncompressed_bytes": 1_000_000,
        },
    }
    script, errors = validate_script(recipe)
    assert errors == []

    def handler(method, url, kwargs):
        if "export.arxiv.org" in url:
            return _Response(ATOM, url)
        if "arxiv.org/src" in url:
            return _Response(archive, url)
        raise AssertionError(url)

    egress = _Egress(handler)
    result = run_site({"name": "arXiv", "base_url": "https://arxiv.org/", "engine": "http", "script_data": script}, egress=egress)
    assert len(result.items) == 2
    assert result.items[0].metadata["fields"]["arxiv_id"] == "2101.00001v1"
    assert "paper/main.tex:1: First paper note" in result.items[0].text
    assert "paper/appendix.tex:1: Appendix comment" in result.items[0].text
    assert "ignored" not in result.items[0].text
    assert "paper/main.tex:1: First paper note" in result.items[1].text
    assert "paper/appendix.tex:1: Appendix comment" in result.items[1].text
    assert len(egress.calls) == 3
    gaps = [egress.calls[i + 1]["time"] - egress.calls[i]["time"] for i in range(2)]
    assert all(gap >= 0.05 for gap in gaps), gaps


def test_files_stage_works_with_json_discovery_and_warns_without_failing_run():
    payload = '[{"id": 7, "title": "Dataset", "url": "https://example.com/ds/7", "body": "manifest"}]'
    archive = _tar_gz([("notes/readme.tex", "% JSON sourced note\n")])
    recipe = {
        "json": {
            "url": "https://example.com/api.json",
            "fields": {"title": "title", "content": "body", "url": "url", "item_id": "id"},
        },
        "files": {
            "url": "https://example.com/files/{item_id}.tar.gz",
            "include": ["**/*.tex"],
            "fields": {"comments": {"transform": "extract_lines", "options": TEX_EXTRACT_OPTIONS}},
        },
    }
    script, errors = validate_script(recipe)
    assert errors == []

    def handler(method, url, kwargs):
        if url.endswith("api.json"):
            return _Response(payload, url)
        return _Response(archive, url)

    egress = _Egress(handler)
    result = run_site({"name": "JSON", "base_url": "https://example.com/", "script_data": script}, egress=egress)
    assert len(result.items) == 1
    assert result.items[0].text == "manifest"
    assert "notes/readme.tex:1: JSON sourced note" in result.items[0].metadata["fields"]["comments"]

    # A missing field or failed file download warns but keeps the discovery item.
    broken = dict(recipe, files={"url": "https://example.com/files/{missing}.tar.gz", "include": ["**/*.tex"], "content": {"transform": "extract_lines", "options": TEX_EXTRACT_OPTIONS}})
    script_b, errors_b = validate_script(broken)
    assert errors_b == []
    result_b = run_site({"name": "JSON", "base_url": "https://example.com/", "script_data": script_b}, egress=_Egress(lambda *a: _Response(payload, "https://example.com/api.json")))
    assert len(result_b.items) == 1
    assert result_b.items[0].text == "manifest"
    assert result_b.warnings and "missing field" in result_b.warnings[0]


def _http_listing(n_items=3):
    rows = "".join(
        f'<article><h2><a href="/p/{i}">Item {i}</a></h2></article>' for i in range(1, n_items + 1)
    )
    return f"<html><body>{rows}</body></html>"


def test_throttle_enforces_start_to_start_interval_sequential_follows_and_request_limit():
    listing = _http_listing(3)
    recipe = {
        "steps": [{"goto": "/"}],
        "extract": {
            "item": "article",
            "fields": {"title": "h2 a", "url": "h2 a@href"},
            "article_fields": {"content": "p"},
            "follow": True,
            "follow_concurrency": 8,
            "max_items": 5,
        },
        "throttle": {"min_interval_seconds": 0.08, "max_concurrency": 1, "max_requests_per_run": 100},
    }
    script, errors = validate_script(recipe)
    assert errors == []
    assert script["extract"]["follow_concurrency"] == 1

    def handler(method, url, kwargs):
        if url.rstrip("/") == "https://example.com":
            return _Response(listing, url)
        return _Response(f"<html><body><p>Detail for {url}</p></body></html>", url)

    egress = _Egress(handler)
    result = run_site({"name": "Paced", "base_url": "https://example.com/", "engine": "http", "script_data": script}, egress=egress)
    assert len(result.items) == 3
    assert len(egress.calls) == 4
    assert egress.max_active == 1
    gaps = [egress.calls[i + 1]["time"] - egress.calls[i]["time"] for i in range(3)]
    assert all(gap >= 0.07 for gap in gaps), gaps

    # Request budget is enforced across discovery and follow calls.
    limited = dict(recipe, throttle={"min_interval_seconds": 0, "max_concurrency": 1, "max_requests_per_run": 1})
    script_l, errors_l = validate_script(limited)
    assert errors_l == []
    egress_l = _Egress(handler)
    result_l = run_site({"name": "Paced", "base_url": "https://example.com/", "engine": "http", "script_data": script_l}, egress=egress_l)
    assert len(egress_l.calls) == 1
    assert len(result_l.items) == 3
    assert any("Request limit" in warning for warning in result_l.warnings)


def test_paced_egress_throttles_redirect_hops():
    from wraith_worker.safe_fetch import safe_get

    responses = [
        _Response(b"", "https://example.com/start"),
        _Response(b"ok", "https://example.com/next"),
    ]
    responses[0].status_code = 302
    responses[0].headers = {"location": "/next"}
    egress = _Egress(lambda *a: responses.pop(0))
    paced = PacedEgress(egress, {"min_interval_seconds": 0.07, "max_concurrency": 1})
    response = safe_get(paced, "https://example.com/start")
    assert response.status_code == 200
    assert len(egress.calls) == 2
    assert egress.calls[1]["time"] - egress.calls[0]["time"] >= 0.06
