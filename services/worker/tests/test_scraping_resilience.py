from wraith_worker.pages import content_signals, is_thin_html, transient_nav_error


def test_transient_nav_error_matches_playwright_network_failures():
    for message in (
        "Page.goto: net::ERR_CONNECTION_CLOSED",
        "net::ERR_CONNECTION_RESET",
        "net::ERR_TIMED_OUT",
        "Timeout 30000ms exceeded",
        "Target closed",
    ):
        assert transient_nav_error(RuntimeError(message))
    assert not transient_nav_error(RuntimeError("net::ERR_CERT_AUTHORITY_INVALID"))


def test_thin_page_detection():
    assert is_thin_html("")
    assert is_thin_html("<html><head><title>Homepage - Site</title></head><body><h1>Homepage - Site</h1></body></html>")
    real = (
        "<html><body><nav>" + "".join(f"<a href='/p{i}'>Link {i}</a>" for i in range(6)) + "</nav>"
        "<main><article><h2>Vacancy title</h2><p>" + ("Real listing content. " * 20) + "</p></article></main></body></html>"
    )
    assert not is_thin_html(real)
    chars, links, nodes = content_signals(real)
    assert chars > 300 and links == 6 and nodes >= 1


class _Resp:
    status_code = 200
    url = "https://example.com/list"
    text = ""
    headers = {"content-type": "text/html"}

    def __init__(self, text):
        self.text = text
        self.content = text.encode()

    def raise_for_status(self):
        return None


class _Egress:
    last_route = "tor"

    def __init__(self, text):
        self.text = text

    def get(self, url, **kwargs):
        return _Resp(self.text)


def test_http_engine_preserves_extra_recipe_fields():
    from wraith_worker.engine import run_http, validate_script

    html = """
    <html><body>
      <div class="quote">
        <span class="text">First quote</span>
        <small class="author">Ada</small>
        <a class="tag" href="/tag/a">alpha</a>
      </div>
      <div class="quote">
        <span class="text">Second quote</span>
        <small class="author">Grace</small>
        <a class="tag" href="/tag/b">beta</a>
      </div>
    </body></html>
    """
    recipe = {
        "steps": [{"action": "goto", "url": "/"}],
        "extract": {
            "item": "div.quote",
            "fields": {
                "title": "span.text",
                "author": "small.author",
                "tag": "a.tag",
            },
            "max_items": 5,
        },
    }
    script, errors = validate_script(recipe)
    assert errors == []
    result = run_http(
        {"name": "Quotes", "base_url": "https://example.com/"},
        script,
        _Egress(html),
    )
    assert len(result.items) == 2
    assert result.items[0].title == "First quote"
    assert result.items[0].metadata["fields"] == {"author": "Ada", "tag": "alpha"}


def test_json_engine_preserves_extra_fields_and_published():
    from wraith_worker.engine import run_json, validate_script

    payload = '[{"id": 1, "title": "Post one", "body": "Body one", "userId": 3}]'
    recipe = {
        "json": {
            "url": "https://example.com/api",
            "items": "",
            "fields": {
                "title": "title",
                "content": "body",
                "url": "https://example.com/posts/{id}",
                "userId": "userId",
                "published": "missing",
            },
            "max_items": 10,
        }
    }
    script, errors = validate_script(recipe)
    assert errors == []
    result = run_json(
        {"name": "API", "base_url": "https://example.com/"},
        script,
        _Egress(payload),
    )
    assert len(result.items) == 1
    item = result.items[0]
    assert item.title == "Post one"
    assert item.url == "https://example.com/posts/1"
    assert item.metadata["fields"] == {"userId": "3"}
    assert item.published is None


def test_consent_selectors_cover_common_cmp_banners():
    from wraith_worker.consent import CONSENT_SELECTORS

    joined = " ".join(CONSENT_SELECTORS)
    for marker in ("onetrust", "CybotCookiebot", "didomi", "qc-cmp2", "cookie-accept"):
        assert marker.lower() in joined.lower()


def test_browser_runtime_launch_defaults():
    from wraith_worker.browser_runtime import context_options, launch_args, load_sync_playwright

    assert "--enable-automation" not in launch_args(True)
    assert "--disable-component-update" not in launch_args(True)
    assert "user_agent" not in context_options(True, True)
    assert "user_agent" in context_options(False, True)
    sync_playwright, stealth = load_sync_playwright()
    assert callable(sync_playwright)
    assert isinstance(stealth, bool)


def test_json_engine_without_published_field_does_not_serialize_whole_item():
    from wraith_worker.engine import run_json, validate_script

    payload = '[{"id": 1, "title": "Post one", "body": "Body one"}]'
    recipe = {
        "json": {
            "url": "https://example.com/api",
            "items": "",
            "fields": {"title": "title", "content": "body", "url": "https://example.com/posts/{id}"},
            "max_items": 5,
        }
    }
    script, errors = validate_script(recipe)
    assert errors == []
    result = run_json({"name": "API", "base_url": "https://example.com/"}, script, _Egress(payload))
    assert len(result.items) == 1
    assert result.items[0].published is None


def test_run_site_rejects_oversized_recipe():
    import pytest

    from wraith_worker.engine import run_site
    from wraith_worker.errors import ScriptError

    site = {"name": "Big", "base_url": "https://example.com/", "engine": "http", "script": "x" * 200_000}
    with pytest.raises(ScriptError):
        run_site(site, egress=_Egress(""))


def test_recipe_can_extract_only_custom_named_fields():
    from wraith_worker.engine import run_http, validate_script

    html = '<html><body><div class="row"><span class="name">Widget</span><span class="cost">12.50</span></div></body></html>'
    recipe = {
        "steps": [{"action": "goto", "url": "/"}],
        "extract": {
            "item": "div.row",
            "fields": {"product_name": "span.name", "price_eur": "span.cost"},
            "max_items": 5,
        },
    }
    script, errors = validate_script(recipe)
    assert errors == []
    result = run_http({"name": "Shop", "base_url": "https://example.com/"}, script, _Egress(html))
    assert len(result.items) == 1
    item = result.items[0]
    assert item.title.endswith("#item-1")  # URL fallback when title is omitted
    assert item.metadata["fields"] == {"product_name": "Widget", "price_eur": "12.50"}


def test_sitemap_namespace_constant_parses_sitemap(monkeypatch):
    from wraith_worker import engine

    class Response:
        content = b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/a</loc></url></urlset>'
        text = content.decode()
        url = "https://example.com/sitemap.xml"

        def raise_for_status(self):
            return None

    class Egress:
        last_route = "tor"

        def get(self, url):
            return Response()

    monkeypatch.setattr(engine, "extract_article", lambda *a, **k: type("Doc", (), {"title": "A", "url": "https://example.com/a", "text": "", "published": None, "source": "s", "metadata": {}})())
    script = {"sitemap": {"url": "/sitemap.xml", "url_prefix": "", "url_contains": "/a", "sort_lastmod": True, "max_items": 1, "max_age_days": 0}}
    result = engine.run_sitemap({"name": "s", "base_url": "https://example.com"}, script, Egress())
    assert len(result.items) == 1
    assert not any("Sitemap failed" in warning for warning in result.warnings)


def test_sitemap_age_filter_uses_datetime_without_name_error(monkeypatch):
    from wraith_worker import engine

    class Response:
        content = b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/old</loc><lastmod>2000-01-01T00:00:00Z</lastmod></url></urlset>'
        text = content.decode()

        def raise_for_status(self):
            return None

    class Egress:
        last_route = "tor"

        def get(self, url):
            return Response()

    monkeypatch.setattr(engine, "extract_article", lambda *a, **k: None)
    script = {"sitemap": {"url": "https://example.com/sitemap.xml", "url_prefix": "", "url_contains": "/old", "sort_lastmod": True, "max_items": 5, "max_age_days": 30}}
    result = engine.run_sitemap({"name": "Old", "base_url": "https://example.com"}, script, Egress())
    assert result.items == []
    assert not any("Sitemap failed" in warning for warning in result.warnings)
    assert any("No sitemap entries matched" in warning for warning in result.warnings)


def test_fetch_page_403_message_avoids_tool_names():
    import pytest

    from wraith_worker.pages import fetch_page

    class Refused:
        status_code = 403
        text = ""
        headers = {}
        url = "https://example.com/"

    class Egress:
        last_route = "tor"

        def get(self, url):
            return Refused()

    with pytest.raises(ValueError) as excinfo:
        fetch_page("https://example.com/", egress=Egress())
    message = str(excinfo.value)
    assert "HTTP 403" in message
    assert "browser_render" not in message and "analyze_page" not in message
    assert "browser rendering" in message


def test_page_summary_and_dom_outline_helpers():
    from wraith_worker.pages import _summary

    html = (
        '<html><head><title>Page title</title><meta name="description" content="Desc"></head>'
        '<body><main><h1>Heading</h1><p>' + ("Body text " * 20) + '</p>'
        '<a href="/one">One</a><a href="https://other.example/two">Two</a></main></body></html>'
    )
    summary = _summary(html, "https://example.com/start", 500)
    assert summary["title"] == "Heading"
    assert summary["description"] == "Desc"
    assert "Body text" in summary["text"]
    assert summary["links"] == [
        {"text": "One", "url": "https://example.com/one"},
        {"text": "Two", "url": "https://other.example/two"},
    ]
    assert summary["dom"]["tags"]["main"] == 1
    assert any(node["tag"] == "main" for node in summary["dom"]["nodes"])


def test_recipe_suggestions_and_text_link_helpers():
    from wraith_worker.extract import clean_text, extract_links, filter_links
    from wraith_worker.inspect import suggest_recipe

    html = """
    <html><body><main>
      <article class="card"><h2><a href="/a">Alpha</a></h2><p>First summary text</p><time datetime="2026-12-18">today</time></article>
      <article class="card"><h2><a href="/b">Beta</a></h2><p>Second summary text</p><time datetime="2026-12-17">yesterday</time></article>
    </main></body></html>
    """
    suggestion = suggest_recipe(html, "https://example.com/")
    recipe = suggestion["recipe"]
    assert recipe["extract"]["item"]
    assert {"title", "url", "content", "date"} <= set(suggestion["fields"])
    assert suggestion["candidates"]
    assert recipe["extract"]["max_items"] == 20

    assert clean_text("<![CDATA[<p>Hello &amp; world</p>]]>") == "Hello & world"
    links = extract_links(html, "https://example.com/")
    assert "https://example.com/a" in links and "https://example.com/b" in links
    filtered = filter_links(
        ["https://example.com/a", "mailto:x@example.com", "https://other.example/b", "https://example.com/x.jpg"],
        "https://example.com",
        same_site=True,
    )
    assert filtered == ["https://example.com/a"]
