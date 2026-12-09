from __future__ import annotations

import pytest

from app.search import BraveSearch, DeepSeekSearch, FallbackSearch, SearchHit


class _Response:
    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


def test_deepseek_search_maps_results(monkeypatch):
    captured: dict = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return _Response(
            {
                "results": [
                    {
                        "title": "Notion",
                        "url": "https://www.notion.so",
                        "snippet": "Notion official site",
                        "summary": "Notion is a workspace tool.",
                    },
                    {
                        "title": "Obsidian",
                        "url": "https://obsidian.md",
                        "snippet": "",
                        "summary": "Obsidian official site",
                    },
                ]
            }
        )

    monkeypatch.setattr("app.search.httpx.post", fake_post)

    hits = DeepSeekSearch("secret").search("notion 官网", 3)

    assert captured["url"] == "https://api.deepseek.com/v1/tools/search"
    assert captured["headers"]["Authorization"] == "Bearer secret"
    assert captured["json"]["query"] == "notion 官网"
    assert captured["json"]["count"] == 3
    assert captured["json"]["need_content"] is False
    assert [hit.url for hit in hits] == [
        "https://www.notion.so",
        "https://obsidian.md",
    ]
    assert hits[0].snippet == "Notion official site"
    assert hits[1].snippet == "Obsidian official site"


def test_brave_search_maps_results(monkeypatch):
    captured: dict = {}

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return _Response(
            {
                "web": {
                    "results": [
                        {
                            "title": "Notion",
                            "url": "https://www.notion.so",
                            "description": "Notion official site",
                        }
                    ]
                }
            }
        )

    monkeypatch.setattr("app.search.httpx.get", fake_get)

    hits = BraveSearch("brave-key").search("notion 官网", 5)

    assert captured["url"] == "https://api.search.brave.com/res/v1/web/search"
    assert captured["headers"]["X-Subscription-Token"] == "brave-key"
    assert captured["params"]["q"] == "notion 官网"
    assert captured["params"]["count"] == 5
    assert captured["params"]["country"] == "HK"
    assert hits[0].url == "https://www.notion.so"
    assert hits[0].snippet == "Notion official site"


class _FakeProvider:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def search(self, query: str, limit: int = 10):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return list(self.result)


def test_fallback_uses_primary_when_it_has_results():
    primary = _FakeProvider([SearchHit(url="https://primary.example")])
    fallback = _FakeProvider([SearchHit(url="https://fallback.example")])

    hits = FallbackSearch([primary, fallback]).search("query")

    assert [hit.url for hit in hits] == ["https://primary.example"]
    assert fallback.calls == 0


def test_fallback_retries_with_next_provider_when_primary_is_empty():
    primary = _FakeProvider([])
    fallback = _FakeProvider([SearchHit(url="https://fallback.example")])

    hits = FallbackSearch([primary, fallback]).search("query")

    assert [hit.url for hit in hits] == ["https://fallback.example"]
    assert primary.calls == 1
    assert fallback.calls == 1


def test_fallback_retries_when_primary_raises():
    primary = _FakeProvider(RuntimeError("deepseek down"))
    fallback = _FakeProvider([SearchHit(url="https://fallback.example")])

    hits = FallbackSearch([primary, fallback]).search("query")

    assert [hit.url for hit in hits] == ["https://fallback.example"]


def test_fallback_raises_only_when_every_provider_fails():
    primary = _FakeProvider(RuntimeError("deepseek down"))
    fallback = _FakeProvider(RuntimeError("brave down"))

    with pytest.raises(RuntimeError, match="brave down"):
        FallbackSearch([primary, fallback]).search("query")


def test_deepseek_search_clamps_count(monkeypatch):
    captured: dict = {}

    def fake_post(_url, **kwargs):
        captured.update(kwargs)
        return _Response({"results": []})

    monkeypatch.setattr("app.search.httpx.post", fake_post)

    DeepSeekSearch("secret").search("query", 99)

    assert captured["json"]["count"] == 10
