from app.discovery import discover, pick_official_site, score_candidate
from app.search import FakeSearch, SearchHit

APP = {
    "display_name": "Google Chrome",
    "aliases": ["Chrome", "谷歌浏览器"],
    "publisher_names": ["Google LLC"],
}
KNOWN = {"google.com"}
CHINESE_APP = {
    "display_name": "网易云音乐",
    "aliases": [],
    "publisher_names": [],
}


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


def test_known_domain_bonus():
    plain = score_candidate(hit("https://google.com/", "搜索", ""), APP, KNOWN)
    unknown = score_candidate(hit("https://google.com/", "搜索", ""), APP, set())
    assert plain > unknown


def test_reverse_containment_does_not_earn_brand_bonus():
    score = score_candidate(hit("https://goo.com/", "Google Chrome", "下载"), APP, KNOWN)
    assert score < 0.60


def test_chinese_brand_resolves_through_pinyin_domain():
    score = score_candidate(
        hit("https://music.163.com/", "网易云音乐官方下载", "下载最新版本"),
        CHINESE_APP,
        set(),
    )
    assert score >= 0.60


def test_chinese_brand_stays_low_on_unrelated_domain():
    score = score_candidate(
        hit("https://www.foo-soft.com/download", "下载", "免费下载"),
        CHINESE_APP,
        set(),
    )
    assert score < 0.60


def test_shared_parent_brand_resolves_on_official_domain():
    app = {"display_name": "微信", "aliases": [], "publisher_names": []}
    score = score_candidate(
        hit("https://weixin.qq.com/", "微信官方下载", "下载最新版本"), app, set()
    )
    assert score >= 0.60


def test_ip_literal_is_rejected():
    score = score_candidate(
        hit("https://93.184.216.34/download", "Google Chrome 下载", "下载"),
        APP,
        KNOWN,
    )
    assert score == 0.0


def test_non_default_port_is_rejected():
    score = score_candidate(
        hit("https://www.google.com:8443/chrome/", "Google Chrome 下载", "下载"),
        APP,
        KNOWN,
    )
    assert score == 0.0


def test_userinfo_is_rejected():
    score = score_candidate(
        hit("https://user:pass@www.google.com/chrome/", "Google Chrome 下载", "下载"),
        APP,
        KNOWN,
    )
    assert score == 0.0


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


def test_discover_constructs_queries_and_deduplicates():
    calls = []

    class RecordingSearch:
        def search(self, query, limit=10):
            calls.append((query, limit))
            return [
                hit("https://www.google.com/chrome/", "Google Chrome 官方", "下载"),
                hit("https://www.google.com/chrome/", "Google Chrome 官方", "下载"),
            ]

    site, scored = discover(APP, RecordingSearch(), KNOWN)
    assert calls == [
        ("Google Chrome 官网", 10),
        ("Google Chrome official site", 10),
        ("Google LLC Google Chrome", 10),
    ]
    assert len(scored) == 1
    assert site == "https://www.google.com/chrome/"


def test_fake_search_matches_substring_and_applies_limit():
    search = FakeSearch(
        {
            "官网": [
                hit("https://www.google.com/chrome/"),
                hit("https://www.google.com/"),
            ]
        }
    )
    assert [h.url for h in search.search("Chrome 官网")] == [
        "https://www.google.com/chrome/",
        "https://www.google.com/",
    ]
    assert [h.url for h in search.search("Chrome 官网", limit=1)] == [
        "https://www.google.com/chrome/"
    ]
    assert search.search("其他") == []
