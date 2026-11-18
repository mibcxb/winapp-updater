import httpx
import pytest

from app.urlguard import UrlRejected, head_check, host_allowed, validate_url


def public_resolver(host, port, *args, **kwargs):
    return [(2, 1, 6, "", ("93.184.216.34", 443))]


def private_resolver(host, port, *args, **kwargs):
    return [(2, 1, 6, "", ("192.168.1.10", 443))]


def test_host_allowed_includes_subdomains():
    assert host_allowed("dl.google.com", ["google.com"])
    assert host_allowed("google.com", ["google.com"])
    assert not host_allowed("google.com.evil.com", ["google.com"])


def test_rejects_http_and_ip_literals():
    with pytest.raises(UrlRejected):
        validate_url("http://example.com/a.exe", ["example.com"], resolver=public_resolver)
    with pytest.raises(UrlRejected):
        validate_url("https://1.2.3.4/a.exe", ["1.2.3.4"], resolver=public_resolver)


def test_rejects_private_resolution_and_unknown_host():
    with pytest.raises(UrlRejected):
        validate_url("https://example.com/a.exe", ["example.com"], resolver=private_resolver)
    with pytest.raises(UrlRejected):
        validate_url("https://evil.com/a.exe", ["example.com"], resolver=public_resolver)


def test_accepts_allowed_https():
    url = "https://dl.google.com/chrome/setup.exe"
    assert validate_url(url, ["google.com"], resolver=public_resolver) == url


def test_head_check_follows_and_validates_redirects():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "dl.example.com":
            return httpx.Response(
                200,
                headers={"content-type": "application/octet-stream", "content-length": "1000"},
            )
        return httpx.Response(302, headers={"location": "https://dl.example.com/a.exe"})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    info = head_check(
        "https://example.com/a.exe",
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: client,
    )
    assert info.content_type == "application/octet-stream"
    assert info.content_length == 1000
    assert info.final_url == "https://dl.example.com/a.exe"


def test_head_check_rejects_redirect_outside_allowed_hosts():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "evil.com":
            return httpx.Response(200, headers={"content-type": "application/octet-stream"})
        return httpx.Response(302, headers={"location": "https://evil.com/a.exe"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )
