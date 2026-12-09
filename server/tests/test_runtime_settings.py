from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import init_db, session_factory
from app.models import AppRow, RuntimeSettingsRow, utcnow
from app.runtime_settings import (
    RuntimeSettingsCache,
    RuntimeSettingsError,
    encrypt_secret,
    ensure_runtime_settings,
    get_runtime_version,
    load_effective_settings,
    masked_settings,
    save_runtime_settings,
)


def make_env(**overrides) -> Settings:
    defaults = {
        "llm_base_url": "https://env.example/v1",
        "llm_api_key": "",
        "llm_model": "env-model",
        "llm_timeout_s": 30.0,
        "search_provider": "fake",
        "search_api_key": "",
        "discovery_threshold": 0.6,
        "consecutive_hits_required": 2,
        "max_jobs_per_minute": 60,
        "domain_rate_limit_s": 2.0,
        "compute_download_hash": True,
        "download_hash_max_bytes": 200 * 1024 * 1024,
        "trust_download_hash": True,
        "evidence_retention_days": 30,
        "site_request_rate_limit": 5,
        "site_request_max_pending": 100,
        "quarantine_max_bytes": 2 * 1024 * 1024,
        "quarantine_timeout_s": 10.0,
        "config_secret": "unit-test-config-secret",
    }
    defaults.update(overrides)
    return replace(Settings.from_env(), **defaults)


@pytest.fixture()
def engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def session(engine):
    factory = session_factory(engine)
    with factory() as session:
        yield session


def test_ensure_runtime_settings_seeds_from_env(session):
    env = make_env()

    row = ensure_runtime_settings(session, env)
    again = ensure_runtime_settings(session, env)

    assert row.id == 1
    assert row.version == 0
    assert row.updated_by == "management"
    assert row.data["llm_model"] == "env-model"
    assert row.data["consecutive_hits_required"] == 2
    assert again.id == row.id
    assert len(session.scalars(select(RuntimeSettingsRow)).all()) == 1


def test_ensure_backfills_missing_fields_from_env(session):
    env = make_env()
    session.add(
        RuntimeSettingsRow(
            id=1,
            data={"llm_model": "legacy-model"},
            version=1,
            updated_at=utcnow(),
            updated_by="api",
        )
    )
    session.commit()

    row = ensure_runtime_settings(session, env)

    assert row.version == 2
    assert row.data["llm_model"] == "legacy-model"
    assert row.data["keyword_research_hour"] == 3
    assert row.data["keyword_research_max_keywords"] == 50


def test_save_and_load_effective_settings(session):
    env = make_env()
    ensure_runtime_settings(session, env)

    row = save_runtime_settings(
        session, {"llm_model": "deepseek-chat"}, updated_by="tester", env=env
    )
    effective = load_effective_settings(session, env)

    assert row.version == 1
    assert get_runtime_version(session) == 1
    assert effective.llm_model == "deepseek-chat"
    # Non-overridden fields still fall back to env defaults.
    assert effective.llm_base_url == "https://env.example/v1"


def test_secret_is_encrypted_and_masked(session):
    env = make_env()
    ensure_runtime_settings(session, env)

    save_runtime_settings(
        session,
        {"llm_api_key": "sk-super-secret-abcd"},
        updated_by="tester",
        env=env,
    )
    row = ensure_runtime_settings(session, env)
    stored = row.data["llm_api_key"]

    assert stored != "sk-super-secret-abcd"
    assert stored.startswith("enc:")
    assert load_effective_settings(session, env).llm_api_key == "sk-super-secret-abcd"
    assert masked_settings(session, env)["llm_api_key"] == {
        "configured": True,
        "last4": "abcd",
    }


def test_invalid_and_wrongly_typed_fields_raise(session):
    env = make_env()

    with pytest.raises(RuntimeSettingsError):
        save_runtime_settings(
            session, {"database_url": "sqlite:///other.db"}, updated_by="tester", env=env
        )
    with pytest.raises(RuntimeSettingsError):
        save_runtime_settings(
            session, {"consecutive_hits_required": "2"}, updated_by="tester", env=env
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_jobs_per_minute", 0),
        ("consecutive_hits_required", 0),
        ("search_provider", "google"),
        ("search_provider", "bing"),
        ("discovery_threshold", -0.1),
        ("discovery_threshold", 1.1),
        ("llm_timeout_s", 0),
        ("domain_rate_limit_s", -1),
        ("quarantine_timeout_s", 0),
        ("download_hash_max_bytes", -1),
        ("quarantine_max_bytes", -1),
        ("evidence_retention_days", 0),
        ("site_request_rate_limit", -1),
        ("site_request_max_pending", -1),
    ],
)
def test_out_of_range_values_are_rejected(session, field, value):
    env = make_env()
    ensure_runtime_settings(session, env)

    with pytest.raises(RuntimeSettingsError):
        save_runtime_settings(
            session, {field: value}, updated_by="tester", env=env
        )

    assert get_runtime_version(session) == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_jobs_per_minute", 1),
        ("consecutive_hits_required", 1),
        ("search_provider", "deepseek"),
        ("search_provider", "brave"),
        ("search_provider", "auto"),
        ("discovery_threshold", 0),
        ("discovery_threshold", 1),
        ("domain_rate_limit_s", 0),
        ("download_hash_max_bytes", 0),
        ("quarantine_max_bytes", 0),
        ("evidence_retention_days", 1),
        ("site_request_rate_limit", 0),
        ("site_request_max_pending", 0),
    ],
)
def test_boundary_values_are_accepted(session, field, value):
    env = make_env()

    row = save_runtime_settings(
        session, {field: value}, updated_by="tester", env=env
    )

    assert row.version == 1
    assert load_effective_settings(session, env).__dict__[field] == value


def test_saving_secret_without_config_secret_fails(session):
    env = make_env(config_secret="")
    ensure_runtime_settings(session, env)

    row = save_runtime_settings(session, {"llm_model": "still-ok"}, updated_by="tester", env=env)
    assert row.version == 1
    assert load_effective_settings(session, env).llm_model == "still-ok"

    with pytest.raises(RuntimeSettingsError):
        save_runtime_settings(
            session, {"llm_api_key": "sk-should-not-save"}, updated_by="tester", env=env
        )


def test_tampered_ciphertext_loads_as_empty_without_raising(session):
    env = make_env()
    ensure_runtime_settings(session, env)
    save_runtime_settings(
        session, {"llm_api_key": "sk-original-secret"}, updated_by="tester", env=env
    )

    row = ensure_runtime_settings(session, env)
    data = dict(row.data)
    data["llm_api_key"] = encrypt_secret("tampered", "a-different-config-secret")
    row.data = data
    session.commit()

    assert load_effective_settings(session, env).llm_api_key == ""
    assert masked_settings(session, env)["llm_api_key"] == {
        "configured": True,
        "decryption_failed": True,
    }

    without_secret = replace(env, config_secret="")
    assert load_effective_settings(session, without_secret).llm_api_key == ""
    assert masked_settings(session, without_secret)["llm_api_key"] == {
        "configured": True,
        "decryption_failed": True,
    }


def test_empty_secret_clears_stored_value(session):
    env = make_env()
    save_runtime_settings(session, {"llm_api_key": "sk-to-clear"}, updated_by="tester", env=env)

    save_runtime_settings(session, {"llm_api_key": ""}, updated_by="tester", env=env)

    assert load_effective_settings(session, env).llm_api_key == ""
    assert masked_settings(session, env)["llm_api_key"] == {
        "configured": False,
        "last4": "",
    }


def test_reads_do_not_create_or_commit_runtime_row(engine, session):
    env = make_env()
    session.add(AppRow(key="pending-app", display_name="Pending"))

    effective = load_effective_settings(session, env)
    masked = masked_settings(session, env)

    assert effective.llm_model == "env-model"
    assert masked["llm_model"] == "env-model"
    assert session.get(RuntimeSettingsRow, 1) is None

    # If either read committed, this pending AppRow would survive the rollback.
    session.rollback()
    factory = session_factory(engine)
    with factory() as fresh:
        assert fresh.get(RuntimeSettingsRow, 1) is None
        assert fresh.get(AppRow, "pending-app") is None


def test_short_secrets_never_reveal_full_value(session):
    env = make_env(llm_api_key="abcd", search_api_key="xyz")

    masked = masked_settings(session, env)
    assert masked["llm_api_key"] == {"configured": True, "last4": ""}
    assert masked["search_api_key"] == {"configured": True, "last4": ""}

    save_runtime_settings(session, {"llm_api_key": "wxyz"}, updated_by="tester", env=env)
    masked = masked_settings(session, env)
    assert masked["llm_api_key"] == {"configured": True, "last4": ""}
    assert masked["search_api_key"] == {"configured": True, "last4": ""}


def test_runtime_settings_cache_reuses_until_version_changes(session, monkeypatch):
    clock = {"now": 100.0}
    monkeypatch.setattr("app.runtime_settings.time.monotonic", lambda: clock["now"])
    env = make_env()
    ensure_runtime_settings(session, env)
    cache = RuntimeSettingsCache(ttl_s=5)

    first = cache.get(session, env)
    clock["now"] = 104.0
    assert cache.get(session, env) is first

    save_runtime_settings(session, {"llm_model": "fresh-model"}, updated_by="tester", env=env)
    assert cache.get(session, env).llm_model == "fresh-model"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("keyword_research_hour", -1),
        ("keyword_research_hour", 24),
        ("keyword_research_max_keywords", 0),
        ("keyword_research_max_keywords", 201),
        ("keyword_research_queries_per_keyword", 0),
        ("keyword_research_queries_per_keyword", 6),
        ("keyword_research_cooldown_days", 0),
        ("keyword_retention_days", 0),
        ("keyword_report_rate_limit", 0),
        ("keyword_report_daily_limit", -1),
    ],
)
def test_keyword_research_out_of_range_values_are_rejected(session, field, value):
    env = make_env()
    ensure_runtime_settings(session, env)

    with pytest.raises(RuntimeSettingsError):
        save_runtime_settings(session, {field: value}, updated_by="tester", env=env)

    assert get_runtime_version(session) == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("keyword_research_hour", 0),
        ("keyword_research_hour", 23),
        ("keyword_research_max_keywords", 1),
        ("keyword_research_max_keywords", 200),
        ("keyword_research_queries_per_keyword", 1),
        ("keyword_research_queries_per_keyword", 5),
        ("keyword_research_cooldown_days", 1),
        ("keyword_retention_days", 1),
        ("keyword_report_rate_limit", 1),
        ("keyword_report_daily_limit", 0),
    ],
)
def test_keyword_research_boundary_values_are_accepted(session, field, value):
    env = make_env()
    row = save_runtime_settings(session, {field: value}, updated_by="tester", env=env)
    assert row.version == 1
    assert load_effective_settings(session, env).__dict__[field] == value


def test_legacy_bing_provider_migrates_to_auto(session):
    env = make_env()
    row = ensure_runtime_settings(session, env)
    data = dict(row.data or {})
    data["search_provider"] = "bing"
    row.data = data
    session.add(row)
    session.commit()

    migrated = ensure_runtime_settings(session, env)

    assert migrated.data["search_provider"] == "auto"
