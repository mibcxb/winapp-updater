import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.crawl import DomainRateLimiter, PlaywrightCrawler

SITE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture()
def server():
    handler = partial(SimpleHTTPRequestHandler, directory=str(SITE))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()


@pytest.mark.integration
def test_playwright_extracts_text_links_and_screenshot(server, tmp_path, monkeypatch):
    pytest.importorskip("playwright")
    monkeypatch.setattr("app.crawl.validate_url", lambda url, hosts: url)

    crawler = PlaywrightCrawler(DomainRateLimiter(0.0), tmp_path)
    # The local fixture is plain HTTP; the production guard is intentionally
    # bypassed for this integration test.
    crawler.validator = lambda url, hosts: url
    crawler._robots[server] = None
    try:
        page = crawler.fetch(f"{server}/index.html")
        assert "最新版本 2.3.4" in page.text
        assert any("下载最新版本" in link.text for link in page.links)
        assert page.screenshot_path and Path(page.screenshot_path).exists()
    finally:
        crawler.close()
