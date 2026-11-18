from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from app.brand_map import BRAND_ALIASES
from app.catalog_build import registrable_domain
from app.search import SearchHit, SearchProvider

BLACKLIST_HOSTS = {
    "onlinedown.net",
    "huajun.com",
    "zol.com.cn",
    "pconline.com.cn",
    "crsky.com",
    "ddooo.com",
    "xiazaiba.com",
    "softpedia.com",
    "filehippo.com",
    "majorgeeks.com",
    "portableapps.com",
    "52pojie.cn",
    "qianp.com",
    "downxia.com",
    "greenxf.com",
}

DOWNLOAD_WORDS = ("下载", "download", "安装包", "setup", "版本", "release")


def _brand_tokens(app: dict) -> set[str]:
    names = [app.get("display_name", "")] + list(app.get("aliases") or [])
    tokens: set[str] = set()
    for name in names:
        lowered = name.lower()
        for token in re.split(r"[\s\-_/]+", lowered):
            token = token.strip()
            if len(token) >= 2:
                tokens.add(token)
        for brand, aliases in BRAND_ALIASES.items():
            if brand.lower() in lowered:
                tokens.update(aliases)
    return tokens


def score_candidate(hit: SearchHit, app: dict, known_domains: set[str]) -> float:
    try:
        parts = urlsplit(hit.url)
        port = parts.port
        host = parts.hostname
    except ValueError:
        return 0.0
    if parts.scheme != "https" or not host:
        return 0.0
    if parts.username or parts.password:
        return 0.0
    if port not in (None, 443):
        return 0.0
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return 0.0

    host = host.lower()
    root = registrable_domain(host)
    if root in BLACKLIST_HOSTS:
        return 0.0

    score = 0.0
    brand = _brand_tokens(app)
    domain_label = root.split(".")[0].replace("-", "")
    if any(token.replace("-", "") in domain_label for token in brand):
        score += 0.35
    if root in known_domains:
        score += 0.20
    score += 0.05
    text = f"{hit.title} {hit.snippet}".lower()
    if any(word in text for word in DOWNLOAD_WORDS):
        score += 0.15
    if parts.path.count("/") <= 2:
        score += 0.05
    if any(word in text for word in ("关于", "联系我们", "备案", "official")):
        score += 0.10
    return score


def pick_official_site(
    hits: list[SearchHit], app: dict, known_domains: set[str], threshold: float = 0.60
) -> tuple[str | None, list[tuple[str, float]]]:
    scored = [(h.url, score_candidate(h, app, known_domains)) for h in hits]
    scored.sort(key=lambda item: item[1], reverse=True)
    if scored and scored[0][1] >= threshold:
        return scored[0][0], scored
    return None, scored


def discover(
    app: dict,
    search: SearchProvider,
    known_domains: set[str],
    threshold: float = 0.60,
) -> tuple[str | None, list[tuple[str, float]]]:
    queries = [
        f"{app['display_name']} 官网",
        f"{app['display_name']} official site",
    ]
    if app.get("publisher_names"):
        queries.append(f"{app['publisher_names'][0]} {app['display_name']}")
    hits: list[SearchHit] = []
    seen: set[str] = set()
    for query in queries:
        for h in search.search(query, limit=10):
            if h.url not in seen:
                seen.add(h.url)
                hits.append(h)
    site, scored = pick_official_site(hits, app, known_domains, threshold)
    return site, scored
