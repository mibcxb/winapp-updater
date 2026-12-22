import os
import sys
import types
from pathlib import Path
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
    _guard_request,
    _guard_robots_hop,
    cleanup_playwright_temp,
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
    monkeypatch.setattr("app.crawl._robots_get", lambda *args, **kwargs: response)
    monkeypatch.setattr("app.crawl.validate_url", lambda url, hosts: url)
    monkeypatch.setattr(
        "app.crawl.pin_url",
        lambda url, hosts: (url, {"host": "example.com"}, {"sni_hostname": "example.com"}),
    )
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


def _allow(url, hosts):
    return url


def test_guard_request_rejects_unsafe_subresources():
    with pytest.raises(UrlRejected):
        _guard_request("http://example.com/logo.png", set(), validator=_allow)
    with pytest.raises(UrlRejected):
        _guard_request("https://127.0.0.1/logo.png", set(), validator=_allow)


def test_guard_request_allows_https_and_caches_host_validation():
    calls = []

    def validator(url, hosts):
        calls.append((url, hosts))
        return url

    seen: set[str] = set()
    first = _guard_request("https://cdn.example.com/a.png", seen, validator=validator)
    second = _guard_request("https://cdn.example.com/b.png", seen, validator=validator)
    assert first == second == "cdn.example.com"
    assert calls == [("https://cdn.example.com/a.png", ["cdn.example.com"])]


def test_guard_robots_hop_rejects_ip_literal_and_private_hosts():
    with pytest.raises(UrlRejected):
        _guard_robots_hop("https://127.0.0.1/robots.txt")

    def reject_private(url, hosts):
        raise UrlRejected("private address")

    with pytest.raises(UrlRejected):
        _guard_robots_hop("https://internal.example/robots.txt", validator=reject_private)


def test_guard_robots_hop_allows_public_https():
    url = "https://example.com/robots.txt"
    assert _guard_robots_hop(url, validator=_allow) == url


def test_robots_fetch_stops_after_five_redirects(tmp_path, monkeypatch):
    calls = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        return SimpleNamespace(
            status_code=302,
            headers={"location": f"https://example.com/robots-{len(calls)}"},
        )

    monkeypatch.setattr("app.crawl._robots_get", fake_get)
    monkeypatch.setattr("app.crawl.validate_url", _allow)
    crawler = PlaywrightCrawler(DomainRateLimiter(interval_s=0), tmp_path)

    crawler._check_robots("https://example.com/")
    assert crawler._robots["https://example.com"] is None
    assert len(calls) == 6


def test_same_host_compares_hostnames():
    assert same_host("https://example.com/a", "https://example.com/b")
    assert not same_host("https://sub.example.com/", "https://example.com/")


class FakePage:
    def __init__(self):
        self.url = ""
        self.closed = False

    def route(self, pattern, handler):
        return None

    def goto(self, url, **kwargs):
        self.url = url

    def wait_for_load_state(self, *args, **kwargs):
        return None

    def content(self):
        return "<html>demo</html>"

    def inner_text(self, selector):
        return "demo text"

    def eval_on_selector_all(self, selector, script):
        return []

    def screenshot(self, path=None, full_page=False):
        if path:
            Path(path).write_bytes(b"png")

    def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, browser):
        self.browser = browser

    def new_page(self):
        self.browser.pages += 1
        return FakePage()

    def close(self):
        return None


class FakeBrowser:
    def __init__(self):
        self.connected = True
        self.closed = 0
        self.pages = 0
        self.context_kwargs = {}

    def is_connected(self):
        return self.connected

    def new_context(self, **kwargs):
        self.context_kwargs = kwargs
        return FakeContext(self)

    def new_page(self, **kwargs):
        self.pages += 1
        return FakePage()

    def close(self):
        self.connected = False
        self.closed += 1


class FakeChromium:
    def __init__(self):
        self.launches = 0
        self.browser = None

    def launch(self, **kwargs):
        self.launches += 1
        self.browser = FakeBrowser()
        return self.browser


class FakePlaywright:
    def __init__(self):
        self.chromium = FakeChromium()

    def stop(self):
        return None


class FakeSyncPlaywright:
    def __init__(self, playwright):
        self.playwright = playwright

    def start(self):
        return self.playwright

    def __enter__(self):
        return self.playwright

    def __exit__(self, *args):
        return None


def test_reuses_browser_across_fetches(tmp_path, monkeypatch):
    playwright = FakePlaywright()
    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.Error = RuntimeError
    fake_sync_api.sync_playwright = lambda: FakeSyncPlaywright(playwright)
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
    monkeypatch.setattr("app.crawl.validate_url", _allow)

    crawler = PlaywrightCrawler(DomainRateLimiter(interval_s=0), tmp_path)
    crawler._robots["https://example.com"] = None

    first = crawler.fetch("https://example.com/a")
    second = crawler.fetch("https://example.com/b")

    assert first.url == "https://example.com/a"
    assert second.url == "https://example.com/b"
    assert playwright.chromium.launches == 1
    assert playwright.chromium.browser.pages == 2
    assert playwright.chromium.browser.context_kwargs["accept_downloads"] is False

    crawler.close()
    assert playwright.chromium.browser.closed == 1


def test_cleanup_playwright_temp_removes_only_stale_matching_entries(tmp_path):
    old = 1000
    old_artifacts = tmp_path / "playwright-artifacts-old"
    old_profile = tmp_path / "playwright_chromiumdev_profile-old"
    unrelated = tmp_path / "keep-me"
    for directory in (old_artifacts, old_profile, unrelated):
        directory.mkdir()
        (directory / "file.bin").write_bytes(b"x")
        os.utime(directory, (old, old))

    recent = tmp_path / "playwright-artifacts-new"
    recent.mkdir()
    (recent / "file.bin").write_bytes(b"x")

    assert cleanup_playwright_temp(tmp_path, now=old + 1000) == 2
    assert not old_artifacts.exists()
    assert not old_profile.exists()
    assert unrelated.exists()
    assert recent.exists()

    assert (
        cleanup_playwright_temp(
            tmp_path,
            now=old + 700,
            min_age_seconds=600,
            include_profiles=False,
        )
        == 0
    )
    (recent / "file.bin").unlink()
    os.utime(recent, (old, old))
    (recent / "file.bin").write_bytes(b"x")
    os.utime(recent, (old, old))
    assert (
        cleanup_playwright_temp(
            tmp_path,
            now=old + 700,
            min_age_seconds=600,
            include_profiles=False,
        )
        == 1
    )
    assert not recent.exists()
