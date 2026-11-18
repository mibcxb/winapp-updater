from datetime import UTC, datetime

import yaml
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import init_db
from app.models import AppRow, OverrideRow
from app.seed_loader import apply_overrides, load_seeds


def _engine():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return engine


def test_load_seeds_inserts_and_updates(tmp_path):
    seed = [
        {
            "key": "google/chrome",
            "display_name": "Google Chrome",
            "publisher_names": ["Google LLC"],
            "product_names": ["Google Chrome"],
            "exe_names": ["chrome.exe"],
            "official_site": "https://www.google.com/chrome/",
        }
    ]
    (tmp_path / "top.yaml").write_text(yaml.safe_dump(seed), encoding="utf-8")
    engine = _engine()
    with Session(engine) as s:
        assert load_seeds(s, tmp_path) == 1
        row = s.get(AppRow, "google/chrome")
        assert row.display_name == "Google Chrome"
        assert row.official_hosts == ["google.com"]
        assert row.status == "unresolved"
        assert row.tier == "normal"
        assert row.next_run_at is not None

    seed[0]["display_name"] = "Chrome"
    (tmp_path / "top.yaml").write_text(yaml.safe_dump(seed), encoding="utf-8")
    with Session(engine) as s:
        assert load_seeds(s, tmp_path) == 1
        assert s.get(AppRow, "google/chrome").display_name == "Chrome"


def test_apply_overrides_stores_patch_and_note(tmp_path):
    override = [
        {
            "key": "google/chrome",
            "patch": {"official_site": "https://www.google.com/chrome/"},
            "note": "seed check",
        }
    ]
    (tmp_path / "o.yaml").write_text(yaml.safe_dump(override), encoding="utf-8")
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
