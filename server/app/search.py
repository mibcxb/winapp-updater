from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass
class SearchHit:
    url: str
    title: str = ""
    snippet: str = ""


class SearchProvider(Protocol):
    def search(self, query: str, limit: int = 10) -> list[SearchHit]: ...


class FakeSearch:
    def __init__(self, results: dict[str, list[SearchHit]] | None = None):
        self.results = results or {}

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        for needle, hits in self.results.items():
            if needle in query:
                return hits[:limit]
        return []


class DeepSeekSearch:
    """DeepSeek's official web search endpoint (OpenAI-style bearer auth)."""

    endpoint = "https://api.deepseek.com/v1/tools/search"

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        resp = httpx.post(
            self.endpoint,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "query": query,
                "count": max(1, min(limit, 10)),
                "need_content": False,
            },
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        hits: list[SearchHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            snippet = item.get("snippet") or item.get("summary") or item.get("content") or ""
            hits.append(
                SearchHit(
                    url=url,
                    title=str(item.get("title") or ""),
                    snippet=str(snippet),
                )
            )
        return hits[:limit]


class BingSearch:
    endpoint = "https://api.bing.microsoft.com/v7.0/search"

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        resp = httpx.get(
            self.endpoint,
            params={"q": query, "count": limit, "mkt": "zh-CN"},
            headers={"Ocp-Apim-Subscription-Key": self.api_key},
            timeout=20,
        )
        resp.raise_for_status()
        pages = resp.json().get("webPages", {}).get("value", [])
        return [
            SearchHit(url=p["url"], title=p.get("name", ""), snippet=p.get("snippet", ""))
            for p in pages
        ]
