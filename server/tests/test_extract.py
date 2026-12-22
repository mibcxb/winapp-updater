import pytest

from app.crawl import FakeCrawler, Link, Page
from app.extract import extract_release, pick_download_page
from app.llm import FakeLlm, LlmOutputError

APP = {"display_name": "Demo", "key": "demo/app", "aliases": []}

LANDING = Page(
    url="https://demo.com/",
    html="",
    text="欢迎使用 Demo",
    links=[
        Link(href="https://demo.com/about", text="关于我们"),
        Link(href="https://demo.com/download/", text="下载最新版本"),
        Link(href="https://other.com/download", text="下载"),
    ],
)

DOWNLOAD = Page(
    url="https://demo.com/download/",
    html="",
    text="最新版本 2.5.1，大小 30MB，Windows 64 位",
    links=[Link(href="/files/demo-2.5.1-x64.exe", text="Download for Windows x64")],
)


def test_pick_download_page_prefers_same_host_download_link():
    assert pick_download_page(LANDING) == "https://demo.com/download/"


def test_direct_installer_link_is_not_fetched_as_html():
    home = Page(
        url="https://demo.com/",
        html="<html>Demo 2.0 下载</html>",
        text="Demo 2.0 下载",
        links=[Link(href="https://cdn.demo.com/Demo-2.0-x64.exe", text="下载")],
    )
    crawler = FakeCrawler({home.url: home})
    llm = FakeLlm(
        [
            {
                "version": "2.0",
                "download_url": "https://cdn.demo.com/Demo-2.0-x64.exe",
                "file_kind": "exe",
                "confidence": 0.9,
                "evidence_quote": "Demo 2.0",
            }
        ]
    )

    cand = extract_release(APP, home.url, crawler, llm)

    assert cand.version == "2.0"
    assert cand.download_url == "https://cdn.demo.com/Demo-2.0-x64.exe"
    assert cand.kind == "exe"
    assert cand.source_url == home.url


def test_download_redirect_from_crawler_is_treated_as_direct_download():
    home = Page(
        url="https://demo.com/",
        html="<html>Demo 1.0</html>",
        text="Demo 1.0",
        links=[Link(href="https://demo.com/download", text="下载")],
    )

    class DownloadingCrawler:
        def fetch(self, url):
            if url == home.url:
                return home
            raise RuntimeError("Page.goto: Download is starting")

    llm = FakeLlm(
        [
            {"download_page_url": "https://demo.com/download"},
            {
                "version": "1.0",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "Demo 1.0",
            },
        ]
    )

    cand = extract_release(APP, home.url, DownloadingCrawler(), llm)

    assert cand.download_url == "https://demo.com/download"
    assert cand.kind is None
    assert cand.source_url == home.url


def test_download_page_fetch_error_is_not_masked():
    home = Page(
        url="https://demo.com/",
        html="<html>Demo 1.0</html>",
        text="Demo 1.0",
        links=[Link(href="https://demo.com/download", text="下载")],
    )

    class BrokenCrawler:
        def fetch(self, url):
            if url == home.url:
                return home
            raise RuntimeError("network exploded")

    llm = FakeLlm([{"download_page_url": "https://demo.com/download"}])

    with pytest.raises(RuntimeError, match="network exploded"):
        extract_release(APP, home.url, BrokenCrawler(), llm)


def test_extract_direct_case_resolves_relative_url():
    crawler = FakeCrawler({LANDING.url: LANDING, DOWNLOAD.url: DOWNLOAD})
    llm = FakeLlm(
        [
            {"download_page_url": "https://demo.com/download/"},
            {
                "version": "2.5.1",
                "download_url": "/files/demo-2.5.1-x64.exe",
                "arch": "x64",
                "file_kind": "exe",
                "size_bytes": 31457280,
                "confidence": 0.9,
                "evidence_quote": "最新版本 2.5.1",
            },
        ]
    )
    cand = extract_release(APP, LANDING.url, crawler, llm)
    assert cand.version == "2.5.1"
    assert cand.download_url == "https://demo.com/files/demo-2.5.1-x64.exe"
    assert cand.kind == "exe"
    assert cand.source_url == DOWNLOAD.url


def test_extract_collects_page_and_llm_evidence():
    crawler = FakeCrawler({LANDING.url: LANDING, DOWNLOAD.url: DOWNLOAD})
    llm = FakeLlm(
        [
            {"download_page_url": "https://demo.com/download/"},
            {
                "version": "2.5.1",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "最新版本 2.5.1",
            },
        ]
    )
    cand = extract_release(APP, LANDING.url, crawler, llm)
    kinds = {item.kind for item in cand.evidence}
    assert "html" in kinds
    assert "llm" in kinds
    assert all(item.url for item in cand.evidence)
    assert any(item.content for item in cand.evidence if item.kind == "llm")


def test_extract_returns_landing_when_version_missing():
    page = Page(url="https://demo.com/", html="", text="Demo App 官网", links=[])
    crawler = FakeCrawler({page.url: page})
    llm = FakeLlm(
        [{"version": None, "download_url": None, "confidence": 0.2, "evidence_quote": ""}]
    )
    cand = extract_release(APP, page.url, crawler, llm)
    assert cand.version is None
    assert cand.download_url is None
    assert cand.source_url == page.url


def test_extract_retries_once_on_bad_output():
    crawler = FakeCrawler({LANDING.url: LANDING, DOWNLOAD.url: DOWNLOAD})
    llm = FakeLlm(
        [
            {"download_page_url": None},
            LlmOutputError("bad json"),
            {"version": "1.0", "download_url": None, "confidence": 0.5, "evidence_quote": "1.0"},
        ]
    )
    cand = extract_release(APP, LANDING.url, crawler, llm)
    assert cand.version == "1.0"


def test_extract_raises_after_two_bad_outputs():
    crawler = FakeCrawler({LANDING.url: LANDING, DOWNLOAD.url: DOWNLOAD})
    llm = FakeLlm([{"download_page_url": None}, LlmOutputError("bad"), LlmOutputError("bad again")])
    with pytest.raises(LlmOutputError):
        extract_release(APP, LANDING.url, crawler, llm)


def test_invalid_download_url_is_dropped():
    download = Page(
        url="https://demo.com/download/",
        html="",
        text="最新版本 1.0",
        links=[],
    )
    crawler = FakeCrawler({LANDING.url: LANDING, download.url: download})
    llm = FakeLlm(
        [
            {"download_page_url": None},
            {
                "version": "1.0",
                "download_url": "javascript:alert(1)",
                "confidence": 0.8,
                "evidence_quote": "1.0",
            },
        ]
    )
    cand = extract_release(APP, LANDING.url, crawler, llm)
    assert cand.download_url is None


def test_hallucinated_version_not_in_evidence_is_dropped():
    page = Page(url="https://demo.com/", html="", text="Demo App 官网", links=[])
    crawler = FakeCrawler({page.url: page})
    llm = FakeLlm(
        [
            {
                "version": "9.9.9",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "最新版本 1.0",
            }
        ]
    )
    cand = extract_release(APP, page.url, crawler, llm)
    assert cand.version is None
    assert cand.evidence_quote == "最新版本 1.0"


def test_fabricated_download_url_is_dropped():
    page = Page(url="https://demo.com/", html="", text="最新版本 1.0", links=[])
    crawler = FakeCrawler({page.url: page})
    llm = FakeLlm(
        [
            {
                "version": "1.0",
                "download_url": "https://demo.com/files/fake.exe",
                "confidence": 0.9,
                "evidence_quote": "最新版本 1.0",
            }
        ]
    )
    cand = extract_release(APP, page.url, crawler, llm)
    assert cand.download_url is None
    assert cand.kind is None


def test_llm_pick_outside_page_links_is_ignored():
    crawler = FakeCrawler({LANDING.url: LANDING, DOWNLOAD.url: DOWNLOAD})
    llm = FakeLlm(
        [
            {"download_page_url": "https://evil.com/download"},
            {
                "version": "2.5.1",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "最新版本 2.5.1",
            },
        ]
    )
    cand = extract_release(APP, LANDING.url, crawler, llm)
    assert cand.source_url == DOWNLOAD.url
    assert cand.version == "2.5.1"


def test_size_is_bounded_and_rejects_bool():
    page = Page(url="https://demo.com/", html="", text="最新版本 1.0", links=[])
    crawler = FakeCrawler({page.url: page})
    too_big = extract_release(
        APP,
        page.url,
        crawler,
        FakeLlm(
            [
                {
                    "version": "1.0",
                    "download_url": None,
                    "size_bytes": 2 * 1024**3,
                    "confidence": 0.5,
                    "evidence_quote": "1.0",
                }
            ]
        ),
    )
    boolean = extract_release(
        APP,
        page.url,
        crawler,
        FakeLlm(
            [
                {
                    "version": "1.0",
                    "download_url": None,
                    "size_bytes": True,
                    "confidence": 0.5,
                    "evidence_quote": "1.0",
                }
            ]
        ),
    )
    kept = extract_release(
        APP,
        page.url,
        crawler,
        FakeLlm(
            [
                {
                    "version": "1.0",
                    "download_url": None,
                    "size_bytes": 1024,
                    "confidence": 0.5,
                    "evidence_quote": "1.0",
                }
            ]
        ),
    )
    assert too_big.size is None
    assert boolean.size is None
    assert kept.size == 1024


def test_confidence_is_clamped_and_rejects_bool():
    page = Page(url="https://demo.com/", html="", text="最新版本 1.0", links=[])
    crawler = FakeCrawler({page.url: page})

    def run(confidence):
        return extract_release(
            APP,
            page.url,
            crawler,
            FakeLlm(
                [
                    {
                        "version": "1.0",
                        "download_url": None,
                        "confidence": confidence,
                        "evidence_quote": "1.0",
                    }
                ]
            ),
        )

    assert run(1.7).confidence == 1.0
    assert run(-0.5).confidence == 0.0
    assert run(0.42).confidence == 0.42
    assert run(True).confidence == 0.0


def test_release_date_and_arch_require_strings():
    page = Page(url="https://demo.com/", html="", text="最新版本 1.0", links=[])
    crawler = FakeCrawler({page.url: page})
    llm = FakeLlm(
        [
            {
                "version": "1.0",
                "download_url": None,
                "confidence": 0.5,
                "evidence_quote": "1.0",
                "release_date": 20240101,
                "arch": 64,
            }
        ]
    )
    cand = extract_release(APP, page.url, crawler, llm)
    assert cand.release_date is None
    assert cand.arch is None


def test_release_date_must_be_iso_date_and_arch_must_be_known():
    page = Page(url="https://demo.com/", html="", text="最新版本 1.0", links=[])
    crawler = FakeCrawler({page.url: page})

    def run(release_date, arch):
        return extract_release(
            APP,
            page.url,
            crawler,
            FakeLlm(
                [
                    {
                        "version": "1.0",
                        "download_url": None,
                        "confidence": 0.5,
                        "evidence_quote": "1.0",
                        "release_date": release_date,
                        "arch": arch,
                    }
                ]
            ),
        )

    valid = run("2026-11-12", "arm64")
    assert valid.release_date == "2026-11-12"
    assert valid.arch == "arm64"

    invalid = run("2026/11/12", "amd64")
    assert invalid.release_date is None
    assert invalid.arch is None


def test_extract_prefers_windows_installer_over_dmg():
    home = Page(
        url="https://demo.com/",
        html="",
        text="Demo",
        links=[Link(href="https://demo.com/download/", text="下载")],
    )
    download = Page(
        url="https://demo.com/download/",
        html="",
        text="Demo 2.0 Windows macOS",
        links=[
            Link(href="https://cdn.demo.com/mac/Demo.dmg", text="Download for macOS"),
            Link(
                href="https://cdn.demo.com/win/Demo-x64.exe",
                text="Download for Windows x64",
            ),
        ],
    )
    crawler = FakeCrawler({home.url: home, download.url: download})
    llm = FakeLlm(
        [
            {"download_page_url": download.url},
            {
                "version": "2.0",
                "download_url": "https://cdn.demo.com/mac/Demo.dmg",
                "file_kind": None,
                "confidence": 0.8,
                "evidence_quote": "Demo 2.0",
            },
        ]
    )

    cand = extract_release(APP, home.url, crawler, llm)

    assert cand.download_url == "https://cdn.demo.com/win/Demo-x64.exe"
    assert cand.kind == "exe"


def test_kind_inferred_from_msi_url():
    page = Page(
        url="https://demo.com/download/",
        html="",
        text="Installer",
        links=[Link(href="/files/demo.msi", text="Installer MSI")],
    )
    crawler = FakeCrawler({page.url: page})
    llm = FakeLlm(
        [
            {
                "version": "1.0",
                "download_url": "/files/demo.msi",
                "confidence": 0.8,
                "evidence_quote": "1.0",
            }
        ]
    )
    cand = extract_release(APP, page.url, crawler, llm)
    assert cand.download_url == "https://demo.com/files/demo.msi"
    assert cand.kind == "msi"
