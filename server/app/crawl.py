from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

MAX_TEXT_CHARS = 12000
MAX_LINKS = 200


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
            parser = RobotFileParser()
            try:
                text = httpx.get(f"{origin}/robots.txt", timeout=10).text
                parser.parse(text.splitlines())
            except Exception:  # noqa: BLE001
                parser = None
            self._robots[origin] = parser
        parser = self._robots[origin]
        if parser is not None and not parser.can_fetch("winapp-updater-bot", url):
            raise PermissionError(f"robots.txt disallows {url}")

    def fetch(self, url: str) -> Page:
        from playwright.sync_api import sync_playwright

        self._check_robots(url)
        host = urlsplit(url).hostname or ""
        self.rate_limiter.wait(host)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(
                    locale="zh-CN",
                    user_agent="winapp-updater-bot/0.1 (+https://example.invalid/bot)",
                )
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except Exception:  # noqa: BLE001, S110
                    pass
                html = page.content()
                text = page.inner_text("body")[:MAX_TEXT_CHARS]
                links = page.eval_on_selector_all(
                    "a[href]",
                    "els => els.slice(0, 200).map(e => ({href: e.href, text: (e.innerText || '').trim()}))",
                )
                final_url = page.url
                shot = self.screenshot_dir / f"page-{abs(hash(final_url))}.png"
                try:
                    page.screenshot(path=str(shot), full_page=True)
                    screenshot = str(shot)
                except Exception:  # noqa: BLE001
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
