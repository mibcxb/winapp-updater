from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.urlguard import MAX_REDIRECTS, REDIRECT_STATUSES, UrlRejected, pin_url, validate_url


def _robots_get(url: str, headers: dict[str, str], extensions: dict[str, str]) -> httpx.Response:
    with httpx.Client(follow_redirects=False, timeout=10) as client:
        return client.get(url, headers=headers, extensions=extensions)


MAX_TEXT_CHARS = 12000
MAX_HTML_CHARS = 500_000
MAX_LINKS = 200
BOT_NAME = "winapp-updater-bot"
BOT_USER_AGENT = f"{BOT_NAME}/0.1 (+https://example.invalid/bot)"
PLAYWRIGHT_TEMP_PREFIXES = (
    "playwright-artifacts-",
    "playwright_chromiumdev_profile-",
)


def cleanup_playwright_temp(
    root: Path | None = None,
    *,
    min_age_seconds: float = 0.0,
    include_profiles: bool = True,
    now: float | None = None,
) -> int:
    """Remove stale Playwright temp directories from a worker's temp dir."""
    base = Path(root) if root is not None else Path(tempfile.gettempdir())
    prefixes = PLAYWRIGHT_TEMP_PREFIXES if include_profiles else (PLAYWRIGHT_TEMP_PREFIXES[0],)
    cutoff = (time.time() if now is None else now) - min_age_seconds
    try:
        entries = list(base.iterdir())
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        if not entry.name.startswith(prefixes):
            continue
        try:
            if entry.lstat().st_mtime > cutoff:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink(missing_ok=True)
        except OSError:
            continue
        removed += 1
    return removed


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


def _request_host(url: str) -> str:
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError as exc:
        raise UrlRejected(f"invalid url: {url!r}") from exc
    if parts.scheme != "https":
        raise UrlRejected(f"scheme not allowed: {parts.scheme}")
    if parts.username or parts.password:
        raise UrlRejected("userinfo not allowed")
    if port not in (None, 443):
        raise UrlRejected(f"port not allowed: {port}")
    if not host:
        raise UrlRejected("missing host")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UrlRejected("ip literal not allowed")
    return host


def _guard_request(
    url: str,
    validated_hosts: set[str],
    validator: Callable[[str, list[str]], str] | None = None,
) -> str:
    validator = validator or validate_url
    host = _request_host(url)
    if host not in validated_hosts:
        validator(url, [host])
        validated_hosts.add(host)
    return host


def _guard_robots_hop(url: str, validator: Callable[[str, list[str]], str] | None = None) -> str:
    validator = validator or validate_url
    host = _request_host(url)
    return validator(url, [host])


class PlaywrightCrawler:
    def __init__(self, rate_limiter: DomainRateLimiter, screenshot_dir: Path):
        self.rate_limiter = rate_limiter
        self.screenshot_dir = Path(screenshot_dir)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        self._robots: dict[str, RobotFileParser | None] = {}
        self._playwright = None
        self._browser = None
        self._context = None
        self.validator = validate_url

    def _ensure_context(self):
        if self._context is not None and self._browser is not None and self._browser.is_connected():
            return self._context

        from playwright.sync_api import sync_playwright

        self.close()
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=True)
        self._context = self._browser.new_context(
            locale="zh-CN",
            user_agent=BOT_USER_AGENT,
            extra_http_headers={"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
            accept_downloads=False,
        )
        return self._context

    def close(self) -> None:
        if self._context is not None:
            with contextlib.suppress(Exception):
                self._context.close()
        if self._browser is not None:
            with contextlib.suppress(Exception):
                self._browser.close()
        if self._playwright is not None:
            with contextlib.suppress(Exception):
                self._playwright.stop()
        self._context = None
        self._browser = None
        self._playwright = None

    def _fetch_robots(self, origin: str) -> RobotFileParser | None:
        current = f"{origin}/robots.txt"
        redirects = 0
        while True:
            host = urlsplit(current).hostname or ""
            try:
                pinned, headers, extensions = pin_url(current, [host])
                headers = {**headers, "User-Agent": BOT_USER_AGENT}
                response = _robots_get(pinned, headers, extensions)
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, UrlRejected):
                return None
            if response.status_code in REDIRECT_STATUSES:
                if redirects >= MAX_REDIRECTS:
                    return None
                location = response.headers.get("location")
                if not location:
                    return None
                try:
                    next_url = str(httpx.URL(current).join(location))
                except httpx.InvalidURL:
                    return None
                try:
                    next_url = _guard_robots_hop(next_url, validator=self.validator)
                except UrlRejected:
                    return None
                current = next_url
                redirects += 1
                continue
            if 200 <= response.status_code < 300:
                parser = RobotFileParser()
                parser.parse(response.text.splitlines())
                return parser
            return None

    def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self.validator(origin, [parts.hostname or ""])
            self._robots[origin] = self._fetch_robots(origin)
        parser = self._robots[origin]
        if parser is not None and not parser.can_fetch(BOT_NAME, url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")

    def fetch(self, url: str) -> Page:
        host = urlsplit(url).hostname or ""
        self.validator(url, [host])
        from playwright.sync_api import Error as PlaywrightError

        self._check_robots(url)
        self.rate_limiter.wait(host)
        context = self._ensure_context()
        page = context.new_page()
        try:
            document_requests = 0
            validated_hosts: set[str] = set()

            def _on_route(route) -> None:
                nonlocal document_requests
                request = route.request
                try:
                    if request.resource_type == "document":
                        document_requests = _guard_navigation(
                            request.url, host, document_requests, validator=self.validator
                        )
                    else:
                        # DNS rebinding after this validation is a residual risk:
                        # Playwright cannot pin Chromium's DNS without extra machinery.
                        _guard_request(request.url, validated_hosts, validator=self.validator)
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
            with contextlib.suppress(PlaywrightError):
                page.close()


def same_host(url: str, base_url: str) -> bool:
    return (urlsplit(url).hostname or "") == (urlsplit(base_url).hostname or "")
