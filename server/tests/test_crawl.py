from types import SimpleNamespace

import pytest

from app.crawl import (
    DomainRateLimiter,
    FakeCrawler,
    Link,
    Page,
    PlaywrightCrawler,
    RobotsDisallowed,
    _guard_navigation,
    same_host,
)
from app.urlguard import MAX_REDIRECTS, UrlRejected


def test_fake_crawler_returns_registered_page():
    page = Page(
        url="https://example.com/",
        html="<html></html>",
        text="hi",
        links=[Link(href="https://example.com/download", text="下载")],
    )
    crawler = FakeCrawler({"https://example.com/": page})
    assert crawler.fetch("https://example.com/").links[0].text == "下载"
    with pytest.raises(KeyError):
        crawler.fetch("https://example.com/missing")


def test_rate_limiter_spaces_per_domain_but_not_across_domains():
    now = [0.0]
    sleeps = []

    def clock():
        return now[0]

    def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    limiter = DomainRateLimiter(interval_s=2.0, clock=clock, sleep=fake_sleep)
    limiter.wait("a.com")
    limiter.wait("a.com")
    limiter.wait("b.com")
    assert sleeps == [2.0]


def test_robots_disallowed_raises_and_allowed_path_passes(tmp_path, monkeypatch):
    response = SimpleNamespace(
        status_code=200,
        text="User-agent: *\nDisallow: /blocked\n",
    )
    monkeypatch.setattr("app.crawl.httpx.get", lambda *args, **kwargs: response)
    monkeypatch.setattr("app.crawl.validate_url", lambda url, hosts: url)
    crawler = PlaywrightCrawler(DomainRateLimiter(interval_s=0), tmp_path)

    crawler._check_robots("https://example.com/allowed")
    with pytest.raises(RobotsDisallowed):
        crawler._check_robots("https://example.com/blocked")


def test_guard_navigation_rejects_ip_literal():
    with pytest.raises(UrlRejected):
        _guard_navigation("https://127.0.0.1/", "127.0.0.1", 0)


def test_guard_navigation_allows_normal_https():
    calls = []

    def validator(url, hosts):
        calls.append((url, hosts))
        return url

    seen = _guard_navigation("https://example.com/", "example.com", 0, validator=validator)
    assert seen == 1
    assert calls == [("https://example.com/", ["example.com"])]


def test_guard_navigation_caps_redirects():
    def validator(url, hosts):
        return url

    seen = MAX_REDIRECTS
    seen = _guard_navigation("https://example.com/", "example.com", seen, validator=validator)
    assert seen == MAX_REDIRECTS + 1
    with pytest.raises(UrlRejected):
        _guard_navigation("https://example.com/", "example.com", seen, validator=validator)


def test_same_host_compares_hostnames():
    assert same_host("https://example.com/a", "https://example.com/b")
    assert not same_host("https://sub.example.com/", "https://example.com/")
