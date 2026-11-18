import pytest

from app.crawl import DomainRateLimiter, FakeCrawler, Link, Page


def test_fake_crawler_returns_registered_page():
    page = Page(
        url="https://example.com/",
        html="<html></html>",
        text="hi",
        links=[Link(href="https://example.com/download", text="下载")],
    )
    crawler = FakeCrawler({"https://example.com/": page})
    assert crawler.fetch("https://example.com/").links[0].text == "下载"
    with pytest.raises(KeyError):
        crawler.fetch("https://example.com/missing")


def test_rate_limiter_spaces_per_domain_but_not_across_domains():
    now = [0.0]
    sleeps = []

    def clock():
        return now[0]

    def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    limiter = DomainRateLimiter(interval_s=2.0, clock=clock, sleep=fake_sleep)
    limiter.wait("a.com")
    limiter.wait("a.com")
    limiter.wait("b.com")
    assert sleeps == [2.0]
