from app.discovery import pick_official_site, score_candidate
from app.search import SearchHit

APP = {
    "display_name": "Google Chrome",
    "aliases": ["Chrome", "谷歌浏览器"],
    "publisher_names": ["Google LLC"],
}
KNOWN = {"google.com"}


def hit(url, title="", snippet=""):
    return SearchHit(url=url, title=title, snippet=snippet)


def test_official_site_scores_above_threshold():
    score = score_candidate(
        hit("https://www.google.com/chrome/", "Google Chrome 官方下载", "下载最新版本"),
        APP,
        KNOWN,
    )
    assert score >= 0.60


def test_aggregator_is_rejected():
    score = score_candidate(
        hit("https://www.onlinedown.net/soft/123.htm", "Chrome下载", "高速下载"),
        APP,
        KNOWN,
    )
    assert score == 0.0


def test_brand_mismatch_scores_low():
    score = score_candidate(
        hit("https://www.foo-soft.com/download", "下载", "免费下载"), APP, KNOWN
    )
    assert score < 0.60


def test_publisher_domain_bonus():
    plain = score_candidate(hit("https://google.com/", "搜索", ""), APP, KNOWN)
    unknown = score_candidate(hit("https://google.com/", "搜索", ""), APP, set())
    assert plain > unknown


def test_pick_official_site_returns_none_when_all_low():
    site, scored = pick_official_site(
        [hit("https://www.foo-soft.com/download", "下载", "免费下载")], APP, KNOWN
    )
    assert site is None
    assert scored


def test_pick_official_site_prefers_highest():
    site, _ = pick_official_site(
        [
            hit("https://www.foo-soft.com/download", "下载", "免费下载"),
            hit("https://www.google.com/chrome/", "Google Chrome 官方", "下载"),
            hit("https://www.onlinedown.net/soft/1.htm", "Chrome", "下载"),
        ],
        APP,
        KNOWN,
    )
    assert site == "https://www.google.com/chrome/"
