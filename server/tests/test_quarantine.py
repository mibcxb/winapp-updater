import socket

import httpx
import pytest

from app.crawl import RobotsDisallowed
from app.quarantine import StaticCrawler
from app.urlguard import UrlRejected


def _addrinfo(addr: str):
    if ":" in addr:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (addr, 443, 0, 0))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 443))


def resolver_for(addr: str):
    def resolver(host, port, *args, **kwargs):
        return [_addrinfo(addr)]

    return resolver


public_resolver = resolver_for("93.184.216.34")
private_resolver = resolver_for("192.168.1.10")


def test_static_crawler_extracts_text_and_links():
    html = (
        "<html><body><h1>最新版本 2.3.4</h1>"
        '<a href="/download">下载最新版本</a>'
        "<script>alert('should not run')</script></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=html.encode(),
        )

    crawler = StaticCrawler(
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    page = crawler.fetch("https://example.com/")
    assert "最新版本 2.3.4" in page.text
    assert any(link.href == "https://example.com/download" for link in page.links)
    assert "should not run" not in page.text


def test_static_crawler_rejects_private_resolution():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html></html>")

    crawler = StaticCrawler(
        ["example.com"],
        resolver=private_resolver,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(UrlRejected):
        crawler.fetch("https://example.com/")


def test_static_crawler_rejects_redirect_outside_allowed_hosts():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "https://evil.com/a"})

    crawler = StaticCrawler(
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(UrlRejected):
        crawler.fetch("https://example.com/start")


def test_static_crawler_limits_size_and_content_type():
    def oversized(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"x" * 100)

    crawler = StaticCrawler(
        ["example.com"],
        max_bytes=10,
        resolver=public_resolver,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(oversized)),
    )
    with pytest.raises(UrlRejected, match="large"):
        crawler.fetch("https://example.com/")

    def binary(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "application/octet-stream"})

    crawler = StaticCrawler(
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(binary)),
    )
    with pytest.raises(UrlRejected, match="content-type"):
        crawler.fetch("https://example.com/")


def test_static_crawler_respects_robots():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                headers={"content-type": "text/plain"},
                content=b"User-agent: *\nDisallow: /\n",
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html></html>")

    crawler = StaticCrawler(
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(RobotsDisallowed):
        crawler.fetch("https://example.com/")
