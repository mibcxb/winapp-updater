from __future__ import annotations

import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura

from app.crawl import BOT_NAME, BOT_USER_AGENT, Link, Page, RobotsDisallowed
from app.urlguard import (
    MAX_REDIRECTS,
    REDIRECT_STATUSES,
    UrlRejected,
    pin_url,
    validate_url,
)

MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 12000
MAX_LINKS = 200


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.text: list[str] = []
        self._href: str | None = None
        self._buffer: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if tag == "a" and self._skip == 0:
            href = dict(attrs).get("href")
            if href:
                self._href = href
                self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._buffer).split())))
            self._href = None
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.text.append(data)
        if self._href is not None:
            self._buffer.append(data)


class StaticCrawler:
    """Fetch untrusted pages without JavaScript, cookies or credentials."""

    def __init__(
        self,
        allowed_hosts: list[str],
        max_bytes: int = MAX_HTML_BYTES,
        timeout: float = 10,
        max_pages: int = 2,
        client_factory=httpx.Client,
        resolver=socket.getaddrinfo,
    ) -> None:
        self.allowed_hosts = allowed_hosts
        self.max_bytes = max_bytes
        self.timeout = timeout
        self.max_pages = max_pages
        self.client_factory = client_factory
        self.resolver = resolver
        self._robots: dict[str, RobotFileParser | None] = {}
        self._pages = 0

    def fetch(self, url: str) -> Page:
        if self._pages >= self.max_pages:
            raise UrlRejected("quarantine page limit reached")
        self._pages += 1
        self._check_robots(url)
        html, final_url = self._request(url, self.max_bytes, require_html=True)
        parser = _LinkParser()
        parser.feed(html)
        extracted = trafilatura.extract(html) or " ".join(parser.text)
        links = [
            Link(href=urljoin(final_url, href), text=text)
            for href, text in parser.links[:MAX_LINKS]
        ]
        return Page(
            url=final_url,
            html=html[:500_000],
            text=(extracted or "")[:MAX_TEXT_CHARS],
            links=links,
        )

    def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                text, _ = self._request(f"{origin}/robots.txt", 64 * 1024, require_html=False)
            except (UrlRejected, OSError, httpx.HTTPError):
                self._robots[origin] = None
            else:
                parser = RobotFileParser()
                parser.parse(text.splitlines())
                self._robots[origin] = parser
        parser = self._robots[origin]
        if parser is not None and not parser.can_fetch(BOT_NAME, url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")

    def _request(self, url: str, max_bytes: int, *, require_html: bool) -> tuple[str, str]:
        current = url
        redirects = 0
        client = self.client_factory()
        try:
            while True:
                pinned, headers, extensions = pin_url(current, self.allowed_hosts, self.resolver)
                headers = {
                    **headers,
                    "accept-encoding": "identity",
                    "user-agent": BOT_USER_AGENT,
                }
                try:
                    with client.stream(
                        "GET",
                        pinned,
                        headers=headers,
                        extensions=extensions,
                        follow_redirects=False,
                        timeout=self.timeout,
                    ) as response:
                        if response.status_code in REDIRECT_STATUSES:
                            if redirects >= MAX_REDIRECTS:
                                raise UrlRejected("too many redirects")
                            location = response.headers.get("location")
                            if not location:
                                raise UrlRejected("redirect without location")
                            try:
                                next_url = str(httpx.URL(current).join(location))
                            except httpx.InvalidURL as exc:
                                raise UrlRejected(f"invalid redirect: {location}") from exc
                            next_url = validate_url(next_url, self.allowed_hosts, self.resolver)
                            current = next_url
                            redirects += 1
                            continue
                        if response.status_code != 200:
                            raise UrlRejected(f"status {response.status_code}")
                        content_type = (
                            response.headers.get("content-type", "").split(";")[0].strip().lower()
                        )
                        if require_html and content_type not in (
                            "text/html",
                            "application/xhtml+xml",
                        ):
                            raise UrlRejected(f"content-type not html: {content_type}")
                        chunks = bytearray()
                        for chunk in response.iter_bytes():
                            chunks.extend(chunk)
                            if len(chunks) > max_bytes:
                                raise UrlRejected("response too large")
                        encoding = response.encoding or "utf-8"
                        return chunks.decode(encoding, errors="replace"), current
                except (httpx.HTTPError, httpx.InvalidURL) as exc:
                    raise UrlRejected(f"request failed: {exc}") from exc
        finally:
            client.close()
