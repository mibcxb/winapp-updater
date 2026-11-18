import pytest

from app.crawl import Link, Page
from app.llm import (
    MAX_PROMPT_LINKS,
    FakeLlm,
    LlmOutputError,
    build_extract_prompt,
    build_pick_page_prompt,
)

APP = {"display_name": "Google Chrome", "key": "google/chrome", "aliases": ["Chrome"]}


def make_page(link_count=3):
    return Page(
        url="https://example.com/",
        html="<html/>",
        text="最新版本 1.2.3 下载",
        links=[Link(href=f"https://example.com/l{i}", text=f"下载{i}") for i in range(link_count)],
    )


def test_prompts_include_app_name_and_links():
    system, user = build_extract_prompt(APP, make_page())
    assert "JSON" in system
    assert "Google Chrome" in user
    assert "https://example.com/l0" in user


def test_prompt_links_are_capped():
    _, user = build_pick_page_prompt(APP, make_page(link_count=MAX_PROMPT_LINKS + 50))
    assert user.count("https://example.com/l") == MAX_PROMPT_LINKS


def test_fake_llm_returns_queued_responses():
    fake = FakeLlm([{"version": "1.2.3"}, LlmOutputError("bad")])
    assert fake.complete_json("s", "u", {}) == {"version": "1.2.3"}
    with pytest.raises(LlmOutputError):
        fake.complete_json("s", "u", {})
