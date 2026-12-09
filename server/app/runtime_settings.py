from __future__ import annotations

import base64
import binascii
import hashlib
import time
from dataclasses import replace
from typing import Any

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import RuntimeSettingsRow, utcnow

SECRET_FIELDS: frozenset[str] = frozenset({"llm_api_key", "search_api_key"})

EDITABLE_FIELDS: dict[str, type] = {
    "llm_base_url": str,
    "llm_api_key": str,
    "llm_model": str,
    "llm_timeout_s": float,
    "search_provider": str,
    "search_api_key": str,
    "discovery_threshold": float,
    "consecutive_hits_required": int,
    "max_jobs_per_minute": int,
    "domain_rate_limit_s": float,
    "compute_download_hash": bool,
    "download_hash_max_bytes": int,
    "trust_download_hash": bool,
    "evidence_retention_days": int,
    "site_request_rate_limit": int,
    "site_request_max_pending": int,
    "quarantine_max_bytes": int,
    "quarantine_timeout_s": float,
    "keyword_research_enabled": bool,
    "keyword_research_hour": int,
    "keyword_research_max_keywords": int,
    "keyword_research_queries_per_keyword": int,
    "keyword_research_cooldown_days": int,
    "keyword_retention_days": int,
    "keyword_report_rate_limit": int,
    "keyword_report_daily_limit": int,
}

_ENCRYPTED_PREFIX = "enc:"
_UNCHANGED = "__unchanged__"
_SEARCH_PROVIDERS = frozenset({"fake", "deepseek", "brave", "auto"})


class RuntimeSettingsError(Exception):
    """Raised when runtime settings cannot be validated or saved."""


def _secret_key(config_secret: str) -> bytes:
    return hashlib.sha256(config_secret.encode("utf-8")).digest()


def encrypt_secret(value: str, config_secret: str) -> str:
    if not config_secret:
        raise RuntimeSettingsError("CONFIG_SECRET is required to encrypt secrets")
    box = SecretBox(_secret_key(config_secret))
    encrypted = box.encrypt(value.encode("utf-8"))
    return _ENCRYPTED_PREFIX + base64.b64encode(encrypted).decode("ascii")


def decrypt_secret(value: str, config_secret: str) -> str:
    if not value:
        return ""
    if not value.startswith(_ENCRYPTED_PREFIX):
        raise RuntimeSettingsError("stored secret has an invalid format")
    if not config_secret:
        raise RuntimeSettingsError("CONFIG_SECRET is required to decrypt secrets")
    box = SecretBox(_secret_key(config_secret))
    try:
        payload = base64.b64decode(value[len(_ENCRYPTED_PREFIX) :], validate=True)
        return box.decrypt(payload).decode("utf-8")
    except (binascii.Error, ValueError, CryptoError, UnicodeDecodeError) as exc:
        raise RuntimeSettingsError("failed to decrypt secret") from exc


def _coerce_value(name: str, expected: type, value: Any) -> Any:
    if expected is bool:
        if not isinstance(value, bool):
            raise RuntimeSettingsError(f"{name} must be a bool")
        return value
    if expected is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise RuntimeSettingsError(f"{name} must be an int")
        return value
    if expected is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RuntimeSettingsError(f"{name} must be a float")
        return float(value)
    if expected is str:
        if not isinstance(value, str):
            raise RuntimeSettingsError(f"{name} must be a str")
        return value
    raise RuntimeSettingsError(f"{name} has an unsupported type")


def _validate_range(
    name: str, value: Any, *, minimum: float, maximum: float | None = None
) -> None:
    if value < minimum:
        raise RuntimeSettingsError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise RuntimeSettingsError(f"{name} must be <= {maximum}")


def _validate_value(name: str, value: Any) -> None:
    if name in {"max_jobs_per_minute", "consecutive_hits_required"}:
        _validate_range(name, value, minimum=1)
    elif name == "search_provider":
        if value not in _SEARCH_PROVIDERS:
            raise RuntimeSettingsError(
                "search_provider must be one of fake, deepseek, brave, auto"
            )
    elif name == "discovery_threshold":
        _validate_range(name, value, minimum=0, maximum=1)
    elif name == "llm_timeout_s":
        if value <= 0:
            raise RuntimeSettingsError("llm_timeout_s must be > 0")
    elif name == "domain_rate_limit_s":
        _validate_range(name, value, minimum=0)
    elif name == "quarantine_timeout_s":
        if value <= 0:
            raise RuntimeSettingsError("quarantine_timeout_s must be > 0")
    elif name in {"download_hash_max_bytes", "quarantine_max_bytes"}:
        _validate_range(name, value, minimum=0)
    elif name == "evidence_retention_days":
        _validate_range(name, value, minimum=1)
    elif name in {"site_request_rate_limit", "site_request_max_pending"}:
        _validate_range(name, value, minimum=0)
    elif name == "keyword_research_hour":
        _validate_range(name, value, minimum=0, maximum=23)
    elif name == "keyword_research_max_keywords":
        _validate_range(name, value, minimum=1, maximum=200)
    elif name == "keyword_research_queries_per_keyword":
        _validate_range(name, value, minimum=1, maximum=5)
    elif name == "keyword_research_cooldown_days":
        _validate_range(name, value, minimum=1, maximum=365)
    elif name == "keyword_retention_days":
        _validate_range(name, value, minimum=1, maximum=3650)
    elif name == "keyword_report_rate_limit":
        _validate_range(name, value, minimum=1, maximum=1000)
    elif name == "keyword_report_daily_limit":
        _validate_range(name, value, minimum=0, maximum=10000)


def _seed_data(env: Settings) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for name in EDITABLE_FIELDS:
        value = getattr(env, name)
        if name in SECRET_FIELDS:
            if value and env.config_secret:
                data[name] = encrypt_secret(value, env.config_secret)
            elif not value:
                data[name] = ""
            # A secret from env that cannot be encrypted is left absent so the
            # env value remains the effective default.
            continue
        data[name] = value
    return data


def ensure_runtime_settings(session: Session, env: Settings) -> RuntimeSettingsRow:
    row = session.get(RuntimeSettingsRow, 1)
    if row is not None:
        seeded = _seed_data(env)
        data = dict(row.data or {})
        missing = {key: value for key, value in seeded.items() if key not in data}
        changed = bool(missing)
        if missing:
            data.update(missing)
        if data.get("search_provider") == "bing":
            # Bing Search API was retired on 2025-08-11; migrate to automatic
            # DeepSeek -> Brave fallback.
            data["search_provider"] = "auto"
            changed = True
        if changed:
            row.data = data
            row.version += 1
            row.updated_at = utcnow()
            row.updated_by = "management"
            session.commit()
            session.refresh(row)
        return row
    row = RuntimeSettingsRow(
        id=1,
        data=_seed_data(env),
        version=0,
        updated_at=utcnow(),
        updated_by="management",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def get_runtime_version(session: Session) -> int:
    row = session.get(RuntimeSettingsRow, 1)
    if row is None:
        return 0
    return row.version


def _merge(row_data: dict[str, Any] | None, env: Settings) -> Settings:
    data = row_data or {}
    overrides: dict[str, Any] = {}
    for name in EDITABLE_FIELDS:
        if name not in data:
            continue
        value = data[name]
        if name in SECRET_FIELDS:
            if not value:
                overrides[name] = ""
                continue
            if not env.config_secret:
                overrides[name] = ""
                continue
            try:
                overrides[name] = decrypt_secret(value, env.config_secret)
            except RuntimeSettingsError:
                overrides[name] = ""
            continue
        overrides[name] = value
    return replace(env, **overrides)


def load_effective_settings(session: Session, env: Settings | None = None) -> Settings:
    resolved = Settings.from_env() if env is None else env
    row = session.get(RuntimeSettingsRow, 1)
    return _merge(row.data if row is not None else None, resolved)


def save_runtime_settings(
    session: Session,
    patch: dict,
    *,
    updated_by: str,
    env: Settings,
) -> RuntimeSettingsRow:
    if not isinstance(patch, dict):
        raise RuntimeSettingsError("settings patch must be a dict")

    cleaned: dict[str, Any] = {}
    for name, value in patch.items():
        if name not in EDITABLE_FIELDS:
            raise RuntimeSettingsError(f"{name} is not an editable setting")
        expected = EDITABLE_FIELDS[name]
        coerced = _coerce_value(name, expected, value)
        if name not in SECRET_FIELDS:
            _validate_value(name, coerced)
        if (
            name in SECRET_FIELDS
            and coerced
            and coerced != _UNCHANGED
            and not env.config_secret
        ):
            raise RuntimeSettingsError("CONFIG_SECRET is required to save secrets")
        cleaned[name] = coerced

    row = ensure_runtime_settings(session, env)
    data = dict(row.data or {})
    for name, value in cleaned.items():
        if name in SECRET_FIELDS:
            if value == _UNCHANGED:
                continue
            if not value:
                data[name] = ""
                continue
            data[name] = encrypt_secret(value, env.config_secret)
            continue
        data[name] = value

    row.data = data
    row.version = (row.version or 0) + 1
    row.updated_by = updated_by
    session.commit()
    session.refresh(row)
    return row


def _last4(value: str) -> str:
    # Never echo the whole secret: values of 4 characters or fewer stay hidden.
    return value[-4:] if len(value) > 4 else ""


def _mask_env_secret(value: str) -> dict[str, Any]:
    if not value:
        return {"configured": False, "last4": ""}
    return {"configured": True, "last4": _last4(value)}


def _mask_stored_secret(value: Any, env: Settings) -> dict[str, Any]:
    if not value:
        return {"configured": False, "last4": ""}
    if not isinstance(value, str) or not value.startswith(_ENCRYPTED_PREFIX):
        return {"configured": True, "decryption_failed": True}
    if not env.config_secret:
        return {"configured": True, "decryption_failed": True}
    try:
        plaintext = decrypt_secret(value, env.config_secret)
    except RuntimeSettingsError:
        return {"configured": True, "decryption_failed": True}
    if not plaintext:
        return {"configured": False, "last4": ""}
    return {"configured": True, "last4": _last4(plaintext)}


def masked_settings(session: Session, env: Settings) -> dict[str, Any]:
    row = session.get(RuntimeSettingsRow, 1)
    data = row.data if row is not None and row.data else {}
    effective = _merge(data, env)
    masked: dict[str, Any] = {}
    for name in EDITABLE_FIELDS:
        if name in SECRET_FIELDS:
            if name in data:
                masked[name] = _mask_stored_secret(data[name], env)
            else:
                masked[name] = _mask_env_secret(getattr(env, name))
            continue
        masked[name] = getattr(effective, name)
    return masked


class RuntimeSettingsCache:
    def __init__(self, ttl_s: float = 5.0) -> None:
        self.ttl_s = ttl_s
        self._entries: dict[tuple[int, int], tuple[float, Settings]] = {}

    def _prune(self, now: float) -> None:
        for key, (expires_at, _) in list(self._entries.items()):
            if expires_at <= now:
                del self._entries[key]

    def get(self, session: Session, env: Settings) -> Settings:
        version = get_runtime_version(session)
        key = (id(session.bind), version)
        now = time.monotonic()
        cached = self._entries.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]
        settings = load_effective_settings(session, env)
        self._prune(now)
        self._entries[key] = (now + self.ttl_s, settings)
        return settings
