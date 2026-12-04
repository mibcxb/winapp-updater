from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from collections import deque
from datetime import UTC, datetime, timedelta

from starlette.requests import Request

_SCRYPT_DKLEN = 32
_SESSION_TTL = timedelta(hours=12)


def _b64encode(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.b64decode(value, validate=True)


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(
    password: str,
    *,
    n: int = 2**14,
    r: int = 8,
    p: int = 1,
    salt: bytes | None = None,
) -> str:
    if salt is None:
        salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=_SCRYPT_DKLEN
    )
    return f"scrypt${n}${r}${p}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = encoded.split("$")
        if scheme != "scrypt":
            return False
        salt = _b64decode(salt_b64)
        expected = _b64decode(hash_b64)
        if not expected:
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError, binascii.Error):
        return False
    return hmac.compare_digest(actual, expected)


def sign_session(claims: dict, secret: str) -> str:
    payload = dict(claims)
    now = datetime.now(UTC)
    if "iat" not in payload:
        payload["iat"] = int(now.timestamp())
    if "exp" not in payload:
        payload["exp"] = int((now + _SESSION_TTL).timestamp())
    body = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    payload_b64 = _b64url_encode(body)
    signature = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{payload_b64}.{_b64url_encode(signature)}"


def verify_session(
    token: str, secret: str, *, now: datetime | None = None
) -> dict | None:
    if not isinstance(token, str):
        return None
    try:
        payload_b64, signature_b64 = token.split(".")
        expected = hmac.new(
            secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
        ).digest()
        actual = _b64url_decode(signature_b64)
        if not hmac.compare_digest(actual, expected):
            return None
        claims = json.loads(_b64url_decode(payload_b64))
    except (ValueError, TypeError, binascii.Error):
        return None
    if not isinstance(claims, dict):
        return None
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        return None
    if exp <= current.timestamp():
        return None
    return claims


def new_csrf() -> str:
    return secrets.token_urlsafe(32)


class LoginLimiter:
    def __init__(
        self, max_failures: int = 5, window_s: float = 300, lock_s: float = 300
    ) -> None:
        self.max_failures = max_failures
        self.window_s = window_s
        self.lock_s = lock_s
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}

    def _prune(self, ip: str, now: float) -> None:
        failures = self._failures.get(ip)
        if failures is None:
            return
        cutoff = now - self.window_s
        while failures and failures[0] <= cutoff:
            failures.popleft()
        if not failures:
            self._failures.pop(ip, None)

    def allow(self, ip: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        locked_until = self._locked_until.get(ip)
        if locked_until is not None:
            if current < locked_until:
                return False
            self._locked_until.pop(ip, None)
            self._failures.pop(ip, None)
            return True
        self._prune(ip, current)
        failures = self._failures.get(ip)
        return failures is None or len(failures) < self.max_failures

    def record_failure(self, ip: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        locked_until = self._locked_until.get(ip)
        if locked_until is not None and current >= locked_until:
            self._locked_until.pop(ip, None)
            self._failures.pop(ip, None)
        self._prune(ip, current)
        failures = self._failures.setdefault(ip, deque())
        failures.append(current)
        if len(failures) >= self.max_failures:
            self._locked_until[ip] = current + self.lock_s

    def record_success(self, ip: str) -> None:
        self._failures.pop(ip, None)
        self._locked_until.pop(ip, None)


def client_ip(request: Request) -> str:
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else ""
