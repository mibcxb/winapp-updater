from datetime import UTC, datetime, timedelta

from starlette.requests import Request

from app.management.auth import (
    LoginLimiter,
    client_ip,
    hash_password,
    new_csrf,
    sign_session,
    verify_password,
    verify_session,
)


def test_password_roundtrip_and_reject():
    encoded = hash_password("correct horse", salt=b"0123456789abcdef")
    assert verify_password("correct horse", encoded)
    assert not verify_password("wrong", encoded)


def test_session_tamper_and_expiry():
    token = sign_session({"sub": "management", "csrf": "abc"}, "s" * 32)
    assert verify_session(token, "s" * 32)["csrf"] == "abc"
    assert verify_session(token + "x", "s" * 32) is None
    expired = sign_session(
        {
            "sub": "management",
            "csrf": "abc",
            "exp": int((datetime.now(UTC) - timedelta(seconds=1)).timestamp()),
        },
        "s" * 32,
    )
    assert verify_session(expired, "s" * 32) is None


def test_login_limiter_locks_by_ip_only():
    limiter = LoginLimiter(max_failures=2, window_s=300, lock_s=300)
    limiter.record_failure("1.1.1.1", now=0)
    limiter.record_failure("1.1.1.1", now=1)
    assert not limiter.allow("1.1.1.1", now=2)
    assert limiter.allow("2.2.2.2", now=2)
    limiter.record_success("1.1.1.1")
    assert limiter.allow("1.1.1.1", now=3)


def test_new_csrf_is_unique_urlsafe_token():
    first = new_csrf()
    second = new_csrf()
    assert first != second
    assert len(first) >= 32
    assert all(char.isalnum() or char in "-_" for char in first)


def test_client_ip_prefers_forwarded_header():
    scope = {"type": "http", "headers": [(b"x-real-ip", b"3.3.3.3")], "client": ("10.0.0.1", 1)}
    assert client_ip(Request(scope)) == "3.3.3.3"
