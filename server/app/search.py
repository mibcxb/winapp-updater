from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass
class SearchHit:
    url: str
    title: str = ""
    snippet: str = ""
    matched_queries: int = 1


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


class FallbackSearch:
    """Try each provider in order until one returns results."""

    def __init__(self, providers: list[SearchProvider]):
        self.providers = providers

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        last_error: Exception | None = None
        succeeded = False
        for provider in self.providers:
            try:
                hits = provider.search(query, limit)
                succeeded = True
                if hits:
                    return hits
            except Exception as exc:  # noqa: BLE001 - fall through to the next provider
                last_error = exc
        if not succeeded and last_error is not None:
            raise last_error
        return []


class BraveSearch:
    """Brave's independent web index.

    $5 per 1,000 requests with $5 monthly credit; 50 QPS on the search plan.
    Used as the stable fallback for DeepSeek Search.
    """

    endpoint = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        resp = httpx.get(
            self.endpoint,
            params={
                "q": query,
                "count": max(1, min(limit, 10)),
                "country": "HK",
                "search_lang": "zh-hans",
            },
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": self.api_key,
            },
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json().get("web", {}).get("results", [])
        hits: list[SearchHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            hits.append(
                SearchHit(
                    url=url,
                    title=str(item.get("title") or ""),
                    snippet=str(item.get("description") or ""),
                )
            )
        return hits[:limit]
