from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urljoin, urlsplit

from app.crawl import Crawler, Link, Page
from app.evidence import EvidenceItem
from app.llm import LlmClient, LlmOutputError, build_extract_prompt, build_pick_page_prompt

DOWNLOAD_WORDS = ("下载", "download", "安装包", "setup")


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
    sha256: str | None = None
    evidence: list[EvidenceItem] = field(default_factory=list)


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


def _resolved_links(page: Page) -> set[str]:
    return {urljoin(page.url, link.href) for link in page.links}


def _is_grounded(page: Page, url: str, raw_url: str | None) -> bool:
    if url in _resolved_links(page):
        return True
    text = page.text or ""
    html = page.html or ""
    if url in text or url in html:
        return True
    return raw_url is not None and (raw_url in text or raw_url in html)


def _is_windows_installer(url: str | None) -> bool:
    if not url:
        return False
    return urlsplit(url).path.lower().endswith((".exe", ".msi"))


def _windows_installer_from_page(page: Page) -> str | None:
    best_url: str | None = None
    best_score = -100
    for link in page.links:
        url = urljoin(page.url, link.href)
        path = urlsplit(url).path.lower()
        if not path.endswith((".exe", ".msi")):
            continue
        text = (link.text or "").lower()
        score = 0
        if "windows" in text or "/win" in path or "win64" in path:
            score += 3
        if "64" in text or "x64" in path or "amd64" in path:
            score += 2
        if "arm" in text or "arm" in path:
            score -= 4
        if score > best_score:
            best_score = score
            best_url = url
    return best_url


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


def _page_evidence(page: Page) -> list[EvidenceItem]:
    items = [EvidenceItem(kind="html", url=page.url, content=page.html.encode("utf-8"))]
    if page.screenshot_path:
        items.append(EvidenceItem(kind="screenshot", url=page.url, path=page.screenshot_path))
    return items


def _llm_evidence(page: Page, step: str, attempt: int, payload: dict) -> EvidenceItem:
    body = {"step": step, "attempt": attempt, **payload}
    return EvidenceItem(
        kind="llm",
        url=page.url,
        content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
    )


def _is_download_start_error(exc: Exception) -> bool:
    return "Download is starting" in str(exc)


def extract_release(app: dict, site_url: str, crawler: Crawler, llm: LlmClient) -> Candidate:
    evidence: list[EvidenceItem] = []
    page = crawler.fetch(site_url)
    evidence.extend(_page_evidence(page))
    direct_download_url: str | None = None
    download_page = pick_download_page(page)
    if download_page and not _is_windows_installer(download_page):
        system, user = build_pick_page_prompt(app, page)
        try:
            choice = llm.complete_json(system, user, {})
        except LlmOutputError as exc:
            evidence.append(_llm_evidence(page, "pick_page", 0, {"error": str(exc)}))
            choice = {}
        else:
            evidence.append(_llm_evidence(page, "pick_page", 0, {"choice": choice}))
        picked = _resolve_url(choice.get("download_page_url"), page.url)
        if picked and picked in _resolved_links(page):
            download_page = picked
    if download_page:
        if _is_windows_installer(download_page):
            direct_download_url = download_page
        else:
            try:
                page = crawler.fetch(download_page)
            except Exception as exc:  # Playwright reports downloads as navigation errors
                if not _is_download_start_error(exc):
                    raise
                direct_download_url = download_page
            else:
                evidence.extend(_page_evidence(page))

    system, user = build_extract_prompt(app, page)
    data: dict = {}
    for attempt in range(2):
        try:
            data = llm.complete_json(system, user, {})
            evidence.append(_llm_evidence(page, "extract", attempt, {"data": data}))
            break
        except LlmOutputError as exc:
            evidence.append(_llm_evidence(page, "extract", attempt, {"error": str(exc)}))
            if attempt == 1:
                raise
    raw_quote = data.get("evidence_quote")
    quote = raw_quote if isinstance(raw_quote, str) else ""
    version = data.get("version")
    version = version.strip() if isinstance(version, str) and version.strip() else None
    if version is not None and version not in quote:
        version = None
    raw_url = data.get("download_url") if isinstance(data.get("download_url"), str) else None
    download_url = _resolve_url(raw_url, page.url)
    if download_url is not None and not _is_grounded(page, download_url, raw_url):
        download_url = None
    if not _is_windows_installer(download_url):
        windows_link = _windows_installer_from_page(page)
        if windows_link:
            download_url = windows_link
    if direct_download_url and not _is_windows_installer(download_url):
        download_url = direct_download_url
    size = data.get("size_bytes")
    if isinstance(size, bool) or not isinstance(size, int) or not (0 < size < 2 * 1024**3):
        size = None
    confidence = data.get("confidence", 0.0)
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        confidence = 0.0
    confidence = float(confidence)
    release_date = data.get("release_date")
    if isinstance(release_date, str) and release_date:
        try:
            date.fromisoformat(release_date)
        except ValueError:
            release_date = None
    else:
        release_date = None
    arch = data.get("arch")
    arch = arch if isinstance(arch, str) and arch in {"x64", "x86", "arm64"} else None
    return Candidate(
        version=version,
        release_date=release_date,
        download_url=download_url,
        arch=arch,
        kind=_kind_from_url(download_url, data.get("file_kind")),
        size=size,
        confidence=max(0.0, min(confidence, 1.0)),
        source_url=page.url,
        evidence_quote=quote[:500],
        evidence=evidence,
    )
