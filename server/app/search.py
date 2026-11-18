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
