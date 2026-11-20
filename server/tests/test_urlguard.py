import hashlib
import socket

import httpx
import pytest

from app.urlguard import (
    UrlRejected,
    hash_download,
    head_check,
    host_allowed,
    pin_url,
    validate_url,
)


def _addrinfo(addr: str):
    if ":" in addr:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (addr, 443, 0, 0))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 443))


def resolver_for(addr: str):
    def resolver(host, port, *args, **kwargs):
        return [_addrinfo(addr)]

    return resolver


public_resolver = resolver_for("93.184.216.34")
private_resolver = resolver_for("192.168.1.10")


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


@pytest.mark.parametrize(
    "addr",
    ["::ffff:127.0.0.1", "::ffff:169.254.169.254", "::", "2002:7f00:1::"],
)
def test_rejects_ipv6_private_and_embedded_variants(addr):
    with pytest.raises(UrlRejected):
        validate_url("https://example.com/a.exe", ["example.com"], resolver=resolver_for(addr))


def test_pin_url_uses_resolved_ip_and_original_host():
    pinned, headers, extensions = pin_url(
        "https://dl.example.com/a.exe?x=1", ["example.com"], resolver=public_resolver
    )
    assert pinned == "https://93.184.216.34/a.exe?x=1"
    assert headers["host"] == "dl.example.com"
    assert extensions["sni_hostname"] == "dl.example.com"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:abc/x",
        "https://[::1/x",
    ],
)
def test_url_parse_errors_become_url_rejected(url):
    with pytest.raises(UrlRejected):
        validate_url(url, ["example.com"], resolver=public_resolver)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:8443/a.exe",
        "https://user:pass@example.com/a.exe",
        "https://[2001:db8::1]/a.exe",
    ],
)
def test_rejects_port_userinfo_and_ipv6_literals(url):
    with pytest.raises(UrlRejected):
        validate_url(url, ["example.com"], resolver=public_resolver)


def test_accepts_explicit_default_port():
    url = "https://example.com:443/a.exe"
    assert validate_url(url, ["example.com"], resolver=public_resolver) == url


def test_host_allowlist_normalizes_case_and_trailing_dot():
    assert host_allowed("DL.Example.COM.", ["Example.Com."])
    url = "https://DL.Example.COM/a.exe"
    assert validate_url(url, ["EXAMPLE.COM"], resolver=public_resolver) == url


def test_rejects_lookalike_domain():
    assert not host_allowed("evilgoogle.com", ["google.com"])
    with pytest.raises(UrlRejected):
        validate_url("https://evilgoogle.com/a.exe", ["google.com"], resolver=public_resolver)


def test_head_check_follows_and_validates_redirects():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "HEAD"
        assert request.url.host == "93.184.216.34"
        if request.headers["host"] == "dl.example.com":
            assert request.extensions["sni_hostname"] == "dl.example.com"
            return httpx.Response(
                200,
                headers={"content-type": "application/octet-stream", "content-length": "1000"},
            )
        assert request.headers["host"] == "example.com"
        assert request.extensions["sni_hostname"] == "example.com"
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
    assert len(seen) == 2


def test_head_check_rejects_redirect_outside_allowed_hosts():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers["host"] == "evil.com":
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
    assert len(seen) == 1


def test_head_check_rejects_bad_content_length():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "not-a-number"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )


def test_head_check_wraps_transport_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )


def test_head_check_rejects_missing_location():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )


def test_head_check_rejects_non_200():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )


def test_head_check_supports_relative_redirects():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/final"})
        return httpx.Response(200, headers={"content-type": "application/octet-stream"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    info = head_check(
        "https://example.com/start",
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: client,
    )
    assert info.final_url == "https://example.com/final"


def _redirecting_client(redirects: int):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "HEAD"
        assert request.url.host == "93.184.216.34"
        if len(calls) <= redirects:
            return httpx.Response(302, headers={"location": f"/hop{len(calls)}"})
        return httpx.Response(200, headers={"content-type": "application/octet-stream"})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_head_check_allows_five_redirects():
    client, calls = _redirecting_client(5)
    info = head_check(
        "https://example.com/start",
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: client,
    )
    assert info.final_url == "https://example.com/hop5"
    assert len(calls) == 6


def test_head_check_rejects_six_redirects():
    client, calls = _redirecting_client(6)
    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/start",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )
    assert len(calls) == 6


def test_head_check_parses_content_type_and_missing_length():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "application/octet-stream; charset=binary"}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    info = head_check(
        "https://example.com/a.exe",
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: client,
    )
    assert info.content_type == "application/octet-stream"
    assert info.content_length is None


def test_head_check_allows_public_cdn_redirect_when_enabled():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "example.com":
            return httpx.Response(302, headers={"location": "https://cdn.example.net/a.exe"})
        assert request.headers["host"] == "cdn.example.net"
        return httpx.Response(
            200, headers={"content-type": "application/octet-stream", "content-length": "10"}
        )

    factory = lambda: httpx.Client(transport=httpx.MockTransport(handler))
    info = head_check(
        "https://example.com/a.exe",
        ["example.com"],
        resolver=public_resolver,
        client_factory=factory,
        allow_public_redirects=True,
    )
    assert info.final_url == "https://cdn.example.net/a.exe"

    with pytest.raises(UrlRejected):
        head_check(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=factory,
            allow_public_redirects=False,
        )


def test_hash_download_allows_public_cdn_redirect_when_enabled():
    payload = b"cdn-payload"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "example.com":
            return httpx.Response(302, headers={"location": "https://cdn.example.net/a.exe"})
        return httpx.Response(200, content=payload)

    factory = lambda: httpx.Client(transport=httpx.MockTransport(handler))
    info = hash_download(
        "https://example.com/a.exe",
        ["example.com"],
        resolver=public_resolver,
        client_factory=factory,
        allow_public_redirects=True,
    )
    assert info.sha256 == hashlib.sha256(payload).hexdigest()
    assert info.final_url == "https://cdn.example.net/a.exe"

    with pytest.raises(UrlRejected):
        hash_download(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=factory,
        )


def test_validate_public_url_still_rejects_private_resolution():
    with pytest.raises(UrlRejected):
        from app.urlguard import validate_public_url

        validate_public_url("https://cdn.example.net/a.exe", resolver=private_resolver)


def test_hash_download_streams_and_hashes():
    payload = b"installer-bytes" * 32

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "example.com"
        return httpx.Response(
            200,
            headers={"content-type": "application/octet-stream; charset=binary"},
            content=payload,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    info = hash_download(
        "https://example.com/a.exe",
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: client,
    )
    assert info.sha256 == hashlib.sha256(payload).hexdigest()
    assert info.size == len(payload)
    assert info.content_type == "application/octet-stream"
    assert info.final_url == "https://example.com/a.exe"


def test_hash_download_follows_and_validates_redirects():
    payload = b"redirected"
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["host"])
        if request.headers["host"] == "example.com":
            return httpx.Response(302, headers={"location": "https://dl.example.com/a.exe"})
        return httpx.Response(200, content=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    info = hash_download(
        "https://example.com/a.exe",
        ["example.com"],
        resolver=public_resolver,
        client_factory=lambda: client,
    )
    assert info.final_url == "https://dl.example.com/a.exe"
    assert info.sha256 == hashlib.sha256(payload).hexdigest()
    assert seen == ["example.com", "dl.example.com"]


def test_hash_download_rejects_oversized_file():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 100)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlRejected, match="too large"):
        hash_download(
            "https://example.com/a.exe",
            ["example.com"],
            max_bytes=10,
            resolver=public_resolver,
            client_factory=lambda: client,
        )


def test_hash_download_rejects_non_200_and_transport_errors():
    def not_found(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(not_found))
    with pytest.raises(UrlRejected):
        hash_download(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(UrlRejected):
        hash_download(
            "https://example.com/a.exe",
            ["example.com"],
            resolver=public_resolver,
            client_factory=lambda: client,
        )
