from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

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
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
]


def host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    for allowed in allowed_hosts:
        allowed = allowed.lower().rstrip(".")
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


def validate_url(url: str, allowed_hosts: list[str], resolver=socket.getaddrinfo) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise UrlRejected(f"scheme not allowed: {parts.scheme}")
    if parts.username or parts.password:
        raise UrlRejected("userinfo not allowed")
    if parts.port not in (None, 443):
        raise UrlRejected(f"port not allowed: {parts.port}")
    host = parts.hostname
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
    try:
        infos = resolver(host, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UrlRejected(f"dns failure: {host}") from exc
    if not infos:
        raise UrlRejected(f"no addresses: {host}")
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if any(addr in net for net in BLOCKED_NETWORKS):
            raise UrlRejected(f"private address: {addr}")
    return url


@dataclass
class HeadInfo:
    content_type: str
    content_length: int | None
    final_url: str


def head_check(
    url: str,
    allowed_hosts: list[str],
    resolver=socket.getaddrinfo,
    client_factory=httpx.Client,
) -> HeadInfo:
    current = validate_url(url, allowed_hosts, resolver)
    client = client_factory()
    try:
        for _ in range(5):
            resp = client.request("HEAD", current, follow_redirects=False, timeout=20)
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("location")
                if not location:
                    raise UrlRejected("redirect without location")
                current = validate_url(
                    str(httpx.URL(current).join(location)), allowed_hosts, resolver
                )
                continue
            if resp.status_code != 200:
                raise UrlRejected(f"head status {resp.status_code}")
            length = resp.headers.get("content-length")
            return HeadInfo(
                content_type=resp.headers.get("content-type", "").split(";")[0].strip(),
                content_length=int(length) if length else None,
                final_url=current,
            )
        raise UrlRejected("too many redirects")
    finally:
        client.close()
