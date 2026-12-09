from __future__ import annotations

from app.search import DeepSeekSearch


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


def test_deepseek_search_clamps_count(monkeypatch):
    captured: dict = {}

    def fake_post(_url, **kwargs):
        captured.update(kwargs)
        return _Response({"results": []})

    monkeypatch.setattr("app.search.httpx.post", fake_post)

    DeepSeekSearch("secret").search("query", 99)

    assert captured["json"]["count"] == 10
