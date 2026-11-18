from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import init_db
from app.models import AppRow, OverrideRow
from app.seed_loader import apply_overrides, load_seeds


def _engine():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return engine


def _write(path: Path, name: str, items: list[dict]) -> None:
    (path / name).write_text(yaml.safe_dump(items), encoding="utf-8")


def _seed(**overrides) -> dict:
    seed = {
        "key": "google/chrome",
        "display_name": "Google Chrome",
        "publisher_names": ["Google LLC"],
        "product_names": ["Google Chrome"],
        "exe_names": ["chrome.exe"],
        "official_site": "https://www.google.com/chrome/",
    }
    seed.update(overrides)
    return seed


def _count(session: Session, row_type) -> int:
    return session.scalar(select(func.count()).select_from(row_type))


def test_settings_from_env_includes_documented_keys(monkeypatch):
    monkeypatch.delenv("SIGNING_KEY_PATH", raising=False)
    monkeypatch.delenv("MAX_JOBS_PER_MINUTE", raising=False)
    monkeypatch.delenv("EVIDENCE_RETENTION_DAYS", raising=False)

    settings = Settings.from_env()

    assert settings.signing_key_path == ""
    assert settings.max_jobs_per_minute == 60
    assert settings.evidence_retention_days == 30


def test_load_seeds_inserts_and_updates(tmp_path):
    _write(tmp_path, "top.yaml", [_seed()])
    engine = _engine()
    with Session(engine) as s:
        assert load_seeds(s, tmp_path) == 1
        row = s.get(AppRow, "google/chrome")
        assert row.display_name == "Google Chrome"
        assert row.official_site == "https://www.google.com/chrome/"
        assert row.official_hosts == ["google.com"]
        assert row.status == "unresolved"
        assert row.tier == "normal"
        assert row.next_run_at is not None

    _write(tmp_path, "top.yaml", [_seed(display_name="Chrome")])
    with Session(engine) as s:
        assert load_seeds(s, tmp_path) == 1
        assert s.get(AppRow, "google/chrome").display_name == "Chrome"
        assert _count(s, AppRow) == 1


def test_load_seeds_absent_site_key_preserves_trust_data(tmp_path):
    _write(tmp_path, "top.yaml", [_seed()])
    engine = _engine()
    with Session(engine) as s:
        load_seeds(s, tmp_path)
        row = s.get(AppRow, "google/chrome")
        row.official_site = "https://ai.example.net/chrome"
        row.official_hosts = ["example.net"]
        row.download_page = "https://ai.example.net/chrome/download"
        s.commit()

    seed = _seed()
    del seed["official_site"]
    _write(tmp_path, "top.yaml", [seed])
    with Session(engine) as s:
        assert load_seeds(s, tmp_path) == 1
        row = s.get(AppRow, "google/chrome")
        assert row.official_site == "https://ai.example.net/chrome"
        assert row.official_hosts == ["example.net"]
        assert row.download_page == "https://ai.example.net/chrome/download"


def test_load_seeds_explicit_null_site_clears_trust_data(tmp_path):
    _write(
        tmp_path,
        "top.yaml",
        [_seed(download_page="https://www.google.com/chrome/download")],
    )
    engine = _engine()
    with Session(engine) as s:
        load_seeds(s, tmp_path)
        assert s.get(AppRow, "google/chrome").download_page is not None

    _write(tmp_path, "top.yaml", [_seed(official_site=None, download_page=None)])
    with Session(engine) as s:
        assert load_seeds(s, tmp_path) == 1
        row = s.get(AppRow, "google/chrome")
        assert row.official_site is None
        assert row.official_hosts == []
        assert row.download_page is None


def test_load_seeds_honors_download_page_and_site_fallback(tmp_path):
    _write(tmp_path, "top.yaml", [_seed(download_page="https://example.org/dl")])
    engine = _engine()
    with Session(engine) as s:
        load_seeds(s, tmp_path)
        assert s.get(AppRow, "google/chrome").download_page == "https://example.org/dl"

    _write(tmp_path, "top.yaml", [_seed(download_page=None)])
    with Session(engine) as s:
        load_seeds(s, tmp_path)
        row = s.get(AppRow, "google/chrome")
        assert row.download_page == "https://www.google.com/chrome/"


def test_load_seeds_rejects_schemeless_site(tmp_path):
    _write(tmp_path, "bad.yaml", [_seed(key="bad/app", official_site="www.example.com")])
    engine = _engine()
    with Session(engine) as s, pytest.raises(ValueError) as excinfo:
        load_seeds(s, tmp_path)

    assert "bad/app" in str(excinfo.value)
    assert "bad.yaml" in str(excinfo.value)


def test_apply_overrides_stores_patch_and_note(tmp_path):
    _write(
        tmp_path,
        "o.yaml",
        [
            {
                "key": "google/chrome",
                "patch": {"official_site": "https://www.google.com/chrome/"},
                "note": "seed check",
            }
        ],
    )
    engine = _engine()
    with Session(engine) as s:
        s.add(
            AppRow(
                key="google/chrome",
                display_name="Chrome",
                publisher_names=[],
                product_names=[],
                aliases=[],
                exe_names=[],
                official_hosts=[],
                status="unresolved",
                tier="normal",
                next_run_at=datetime.now(UTC),
                fail_streak=0,
            )
        )
        s.commit()
        assert apply_overrides(s, tmp_path) == 1
        row = s.scalar(select(OverrideRow))
        assert row.patch["official_site"] == "https://www.google.com/chrome/"
        assert row.note == "seed check"
        assert row.updated_by == "file"


def test_apply_overrides_upserts_existing_row(tmp_path):
    engine = _engine()
    with Session(engine) as s:
        _write(
            tmp_path,
            "o.yaml",
            [
                {
                    "key": "google/chrome",
                    "patch": {"official_site": "https://a.example"},
                    "note": "one",
                }
            ],
        )
        assert apply_overrides(s, tmp_path) == 1

        _write(
            tmp_path,
            "o.yaml",
            [
                {
                    "key": "google/chrome",
                    "patch": {"official_site": "https://b.example"},
                    "note": "two",
                }
            ],
        )
        assert apply_overrides(s, tmp_path) == 1

        assert _count(s, OverrideRow) == 1
        row = s.scalar(select(OverrideRow))
        assert row.patch["official_site"] == "https://b.example"
        assert row.note == "two"
        assert row.updated_by == "file"
