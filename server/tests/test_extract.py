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
    crawler = FakeCrawler({LANDING.url: LANDING, DOWNLOAD.url: DOWNLOAD})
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
