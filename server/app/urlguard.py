from __future__ import annotations

import hashlib
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

import httpx


class UrlRejected(Exception):
    pass


BLOCKED_NETWORKS = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "::ffff:0:0/96",
        "64:ff9b::/96",
        "2002::/16",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
]

REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5


def host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    for allowed in allowed_hosts:
        allowed = allowed.lower().rstrip(".")
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


def _normalize_address(addr: ipaddress.IPv4Address | ipaddress.IPv6Address):
    mapped = getattr(addr, "ipv4_mapped", None)
    return mapped if mapped is not None else addr


def _is_blocked(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    candidates = [addr, _normalize_address(addr)]
    return any(candidate in network for candidate in candidates for network in BLOCKED_NETWORKS)


def _resolve_public(
    host: str, port: int | None, resolver
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = resolver(host, port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UrlRejected(f"dns failure: {host}") from exc
    if not infos:
        raise UrlRejected(f"no addresses: {host}")
    addresses = []
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError as exc:
            raise UrlRejected(f"invalid address: {info[4][0]}") from exc
        if _is_blocked(addr):
            raise UrlRejected(f"private address: {addr}")
        addresses.append(_normalize_address(addr))
    return addresses


def _validated(
    url: str, allowed_hosts: list[str], resolver
) -> tuple[SplitResult, str, int | None, list]:
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError as exc:
        raise UrlRejected(f"invalid url: {url!r}") from exc
    if parts.scheme != "https":
        raise UrlRejected(f"scheme not allowed: {parts.scheme}")
    if parts.username or parts.password:
        raise UrlRejected("userinfo not allowed")
    if port not in (None, 443):
        raise UrlRejected(f"port not allowed: {port}")
    if not host:
        raise UrlRejected("missing host")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UrlRejected("ip literal not allowed")
    if not host_allowed(host, allowed_hosts):
        raise UrlRejected(f"host not allowed: {host}")
    addresses = _resolve_public(host, port, resolver)
    return parts, host, port, addresses


def validate_url(url: str, allowed_hosts: list[str], resolver=socket.getaddrinfo) -> str:
    _validated(url, allowed_hosts, resolver)
    return url


def pin_url(
    url: str, allowed_hosts: list[str], resolver=socket.getaddrinfo
) -> tuple[str, dict[str, str], dict[str, str]]:
    _, host, port, addresses = _validated(url, allowed_hosts, resolver)
    host_header = host if port in (None, 443) else f"{host}:{port}"
    try:
        pinned = str(httpx.URL(url).copy_with(host=str(addresses[0])))
    except httpx.InvalidURL as exc:
        raise UrlRejected(f"invalid url: {url!r}") from exc
    return pinned, {"host": host_header}, {"sni_hostname": host}


DEFAULT_HASH_MAX_BYTES = 200 * 1024 * 1024


@dataclass
class HeadInfo:
    content_type: str
    content_length: int | None
    final_url: str


@dataclass
class HashInfo:
    sha256: str
    size: int
    content_type: str
    final_url: str


def head_check(
    url: str,
    allowed_hosts: list[str],
    resolver=socket.getaddrinfo,
    client_factory=httpx.Client,
) -> HeadInfo:
    current = url
    client = client_factory()
    redirects = 0
    try:
        while True:
            pinned, headers, extensions = pin_url(current, allowed_hosts, resolver)
            headers = {**headers, "accept-encoding": "identity"}
            try:
                resp = client.request(
                    "HEAD",
                    pinned,
                    headers=headers,
                    extensions=extensions,
                    follow_redirects=False,
                    timeout=20,
                )
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                raise UrlRejected(f"request failed: {exc}") from exc
            if resp.status_code in REDIRECT_STATUSES:
                if redirects >= MAX_REDIRECTS:
                    raise UrlRejected("too many redirects")
                location = resp.headers.get("location")
                if not location:
                    raise UrlRejected("redirect without location")
                try:
                    next_url = str(httpx.URL(current).join(location))
                except httpx.InvalidURL as exc:
                    raise UrlRejected(f"invalid redirect: {location}") from exc
                current = validate_url(next_url, allowed_hosts, resolver)
                redirects += 1
                continue
            if resp.status_code != 200:
                raise UrlRejected(f"head status {resp.status_code}")
            length = resp.headers.get("content-length")
            content_length = None
            if length:
                try:
                    content_length = int(length)
                except ValueError as exc:
                    raise UrlRejected(f"invalid content-length: {length}") from exc
            return HeadInfo(
                content_type=resp.headers.get("content-type", "").split(";")[0].strip(),
                content_length=content_length,
                final_url=current,
            )
    finally:
        client.close()


def hash_download(
    url: str,
    allowed_hosts: list[str],
    max_bytes: int = DEFAULT_HASH_MAX_BYTES,
    resolver=socket.getaddrinfo,
    client_factory=httpx.Client,
) -> HashInfo:
    """Stream a file through the URL guard and return its SHA-256 and size."""
    current = url
    redirects = 0
    client = client_factory()
    try:
        while True:
            pinned, headers, extensions = pin_url(current, allowed_hosts, resolver)
            headers = {**headers, "accept-encoding": "identity"}
            with client.stream(
                "GET",
                pinned,
                headers=headers,
                extensions=extensions,
                follow_redirects=False,
                timeout=60,
            ) as resp:
                if resp.status_code in REDIRECT_STATUSES:
                    if redirects >= MAX_REDIRECTS:
                        raise UrlRejected("too many redirects")
                    location = resp.headers.get("location")
                    if not location:
                        raise UrlRejected("redirect without location")
                    try:
                        next_url = str(httpx.URL(current).join(location))
                    except httpx.InvalidURL as exc:
                        raise UrlRejected(f"invalid redirect: {location}") from exc
                    current = validate_url(next_url, allowed_hosts, resolver)
                    redirects += 1
                    continue
                if resp.status_code != 200:
                    raise UrlRejected(f"download status {resp.status_code}")
                content_type = resp.headers.get("content-type", "").split(";")[0].strip()
                hasher = hashlib.sha256()
                size = 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise UrlRejected("file too large to hash")
                    hasher.update(chunk)
                if size == 0:
                    raise UrlRejected("empty download")
                return HashInfo(
                    sha256=hasher.hexdigest(),
                    size=size,
                    content_type=content_type,
                    final_url=current,
                )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise UrlRejected(f"request failed: {exc}") from exc
    finally:
        client.close()
