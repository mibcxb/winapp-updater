from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from app.crawl import Crawler, Link, Page
from app.llm import LlmClient, LlmOutputError, build_extract_prompt, build_pick_page_prompt

DOWNLOAD_WORDS = ("下载", "download", "安装包", "setup")
ARCH_HINTS = {"x64": ("x64", "64-bit", "64位", "win64"), "x86": ("x86", "32-bit", "32位", "win32")}


@dataclass
class Candidate:
    version: str | None
    release_date: str | None
    download_url: str | None
    arch: str | None
    kind: str | None
    size: int | None
    confidence: float
    source_url: str
    evidence_quote: str


def _score_link(link: Link, base_url: str) -> int:
    text = link.text.lower()
    score = 0
    if (urlsplit(link.href).hostname or "") == (urlsplit(base_url).hostname or ""):
        score += 2
    if any(word in text for word in DOWNLOAD_WORDS):
        score += 3
    if "64" in text:
        score += 1
    return score


def pick_download_page(page: Page, max_depth_links: int = 200) -> str | None:
    candidates = [link for link in page.links[:max_depth_links]]
    same_host = [l for l in candidates if _score_link(l, page.url) >= 2]
    same_host.sort(key=lambda l: _score_link(l, page.url), reverse=True)
    if same_host and _score_link(same_host[0], page.url) >= 3:
        return same_host[0].href
    return None


def _resolve_url(raw: str | None, base_url: str) -> str | None:
    if not raw:
        return None
    url = urljoin(base_url, raw)
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    return url


def _kind_from_url(url: str | None, hint: str | None) -> str | None:
    if hint in ("exe", "msi"):
        return hint
    if not url:
        return None
    path = urlsplit(url).path.lower()
    if path.endswith(".msi"):
        return "msi"
    if path.endswith(".exe"):
        return "exe"
    return None


def extract_release(app: dict, site_url: str, crawler: Crawler, llm: LlmClient) -> Candidate:
    page = crawler.fetch(site_url)
    download_page = pick_download_page(page)
    if download_page:
        system, user = build_pick_page_prompt(app, page)
        try:
            choice = llm.complete_json(system, user, {})
        except LlmOutputError:
            choice = {}
        picked = _resolve_url(choice.get("download_page_url"), page.url)
        if picked:
            download_page = picked
        page = crawler.fetch(download_page)

    system, user = build_extract_prompt(app, page)
    data: dict = {}
    for attempt in range(2):
        try:
            data = llm.complete_json(system, user, {})
            break
        except LlmOutputError:
            if attempt == 1:
                raise
    version = data.get("version")
    version = version.strip() if isinstance(version, str) and version.strip() else None
    raw_url = data.get("download_url") if isinstance(data.get("download_url"), str) else None
    download_url = _resolve_url(raw_url, page.url)
    size = data.get("size_bytes")
    size = int(size) if isinstance(size, int) and 0 < size < 2 * 1024**3 else None
    confidence = data.get("confidence", 0.0)
    confidence = float(confidence) if isinstance(confidence, (int, float)) else 0.0
    return Candidate(
        version=version,
        release_date=(data.get("release_date") or None),
        download_url=download_url,
        arch=(data.get("arch") or None),
        kind=_kind_from_url(download_url, data.get("file_kind")),
        size=size,
        confidence=max(0.0, min(confidence, 1.0)),
        source_url=page.url,
        evidence_quote=str(data.get("evidence_quote") or "")[:500],
    )
