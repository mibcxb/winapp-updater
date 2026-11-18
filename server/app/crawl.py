from __future__ import annotations

import contextlib
import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.urlguard import MAX_REDIRECTS, UrlRejected, validate_url

MAX_TEXT_CHARS = 12000
MAX_HTML_CHARS = 500_000
MAX_LINKS = 200
BOT_NAME = "winapp-updater-bot"
BOT_USER_AGENT = f"{BOT_NAME}/0.1 (+https://example.invalid/bot)"


class RobotsDisallowed(PermissionError):
    pass


@dataclass
class Link:
    href: str
    text: str = ""


@dataclass
class Page:
    url: str
    html: str
    text: str
    links: list[Link] = field(default_factory=list)
    screenshot_path: str | None = None


class Crawler(Protocol):
    def fetch(self, url: str) -> Page: ...


class FakeCrawler:
    def __init__(self, pages: dict[str, Page]):
        self.pages = pages

    def fetch(self, url: str) -> Page:
        try:
            return self.pages[url]
        except KeyError:
            raise KeyError(url) from None


class DomainRateLimiter:
    def __init__(self, interval_s: float, clock=time.monotonic, sleep=time.sleep):
        self.interval_s = interval_s
        self.clock = clock
        self.sleep = sleep
        self._last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        last = self._last.get(host)
        now = self.clock()
        if last is not None:
            delay = self.interval_s - (now - last)
            if delay > 0:
                self.sleep(delay)
                now = self.clock()
        self._last[host] = now


def _guard_navigation(
    url: str,
    hostname: str,
    document_requests: int,
    validator: Callable[[str, list[str]], str] = validate_url,
) -> int:
    if document_requests > MAX_REDIRECTS:
        raise UrlRejected("too many redirects")
    validator(url, [hostname])
    return document_requests + 1


class PlaywrightCrawler:
    def __init__(self, rate_limiter: DomainRateLimiter, screenshot_dir: Path):
        self.rate_limiter = rate_limiter
        self.screenshot_dir = Path(screenshot_dir)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        self._robots: dict[str, RobotFileParser | None] = {}

    def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            validate_url(origin, [parts.hostname or ""])
            parser = RobotFileParser()
            try:
                response = httpx.get(
                    f"{origin}/robots.txt",
                    headers={"User-Agent": BOT_USER_AGENT},
                    follow_redirects=True,
                    timeout=10,
                )
                if 200 <= response.status_code < 300:
                    parser.parse(response.text.splitlines())
                else:
                    parser = None
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
                parser = None
            self._robots[origin] = parser
        parser = self._robots[origin]
        if parser is not None and not parser.can_fetch(BOT_NAME, url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")

    def fetch(self, url: str) -> Page:
        host = urlsplit(url).hostname or ""
        validate_url(url, [host])
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright

        self._check_robots(url)
        self.rate_limiter.wait(host)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(
                    locale="zh-CN",
                    user_agent=BOT_USER_AGENT,
                    extra_http_headers={"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
                )
                document_requests = 0

                def _on_route(route) -> None:
                    nonlocal document_requests
                    request = route.request
                    if request.resource_type == "document":
                        try:
                            document_requests = _guard_navigation(
                                request.url, host, document_requests
                            )
                        except UrlRejected:
                            route.abort()
                            return
                    route.continue_()

                page.route("**/*", _on_route)
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                with contextlib.suppress(PlaywrightError):
                    page.wait_for_load_state("networkidle", timeout=10000)
                html = page.content()[:MAX_HTML_CHARS]
                try:
                    text = page.inner_text("body")[:MAX_TEXT_CHARS]
                except PlaywrightError:
                    text = ""
                links = page.eval_on_selector_all(
                    "a[href]",
                    f"els => els.slice(0, {MAX_LINKS}).map("
                    "e => ({href: e.href, text: (e.innerText || '').trim()}))",
                )
                final_url = page.url
                digest = hashlib.sha256(final_url.encode()).hexdigest()[:16]
                shot = self.screenshot_dir / f"page-{digest}.png"
                try:
                    page.screenshot(path=str(shot), full_page=True)
                    screenshot = str(shot)
                except (PlaywrightError, OSError):
                    screenshot = None
                return Page(
                    url=final_url,
                    html=html,
                    text=text,
                    links=[Link(href=urljoin(final_url, l["href"]), text=l["text"]) for l in links][
                        :MAX_LINKS
                    ],
                    screenshot_path=screenshot,
                )
            finally:
                browser.close()


def same_host(url: str, base_url: str) -> bool:
    return (urlsplit(url).hostname or "") == (urlsplit(base_url).hostname or "")
