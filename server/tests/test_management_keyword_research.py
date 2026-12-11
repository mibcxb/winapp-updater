from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import init_db
from app.main import create_app
from app.management.auth import hash_password
from app.models import (
    AppRow,
    JobRow,
    KeywordResearchRow,
    KeywordResearchRunRow,
)


def _seed(engine) -> int:
    with Session(engine) as session:
        run = KeywordResearchRunRow(
            run_date="2026-12-07",
            status="completed",
            stats={"keywords": 1, "candidates": 1},
        )
        session.add(run)
        session.commit()
        row = KeywordResearchRow(
            run_id=run.id,
            keyword="demo",
            normalized="demo",
            decision="search",
            reason="official site",
            queries=["demo 官网"],
            candidates=[
                {
                    "name": "Demo",
                    "official_site": "https://demo.example/",
                    "download_page": "https://demo.example/download",
                    "confidence": 0.9,
                    "reason": "official",
                }
            ],
            status="pending_review",
        )
        session.add(row)
        session.commit()
        return row.id


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    monkeypatch.setenv("SIGNING_KEY_ID", "test-2026-11")
    monkeypatch.setenv("MANAGEMENT_UI_PASSWORD_HASH", hash_password("pw"))
    monkeypatch.setenv("SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("CONFIG_SECRET", "c" * 32)
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    app = create_app(engine=engine, admin_token="secret", storage_root=str(tmp_path))
    test_client = TestClient(app)
    assert test_client.post("/management/api/login", json={"password": "pw"}).status_code == 200
    csrf = test_client.get("/management/api/session").json()["csrf_token"]
    return test_client, engine, csrf


def test_lists_and_gets_pending_research(client):
    test_client, engine, _ = client
    research_id = _seed(engine)

    listing = test_client.get("/management/api/keyword-research")
    assert listing.status_code == 200
    assert listing.json()["items"][0]["id"] == research_id
    assert listing.json()["items"][0]["candidates"][0]["official_site"] == ("https://demo.example/")

    detail = test_client.get(f"/management/api/keyword-research/{research_id}")
    assert detail.status_code == 200
    assert detail.json()["keyword"] == "demo"


def test_approve_creates_app_and_refresh_job(client, monkeypatch):
    test_client, engine, csrf = client
    research_id = _seed(engine)
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)

    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/approve",
        json={"candidate_index": 0, "note": "looks official"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    key = response.json()["key"]

    with Session(engine) as session:
        app = session.get(AppRow, key)
        assert app is not None
        assert app.official_site == "https://demo.example/"
        assert app.official_hosts == ["demo.example"]
        assert session.get(KeywordResearchRow, research_id).status == "approved"
        assert (
            session.scalar(select(JobRow).where(JobRow.type == "refresh_app", JobRow.key == key))
            is not None
        )


def test_reject_marks_research(client):
    test_client, engine, csrf = client
    research_id = _seed(engine)

    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/reject",
        json={"note": "not a software"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    with Session(engine) as session:
        assert session.get(KeywordResearchRow, research_id).status == "rejected"


def test_rejects_invalid_candidate_index_and_non_pending(client):
    test_client, engine, csrf = client
    research_id = _seed(engine)

    bad = test_client.post(
        f"/management/api/keyword-research/{research_id}/approve",
        json={"candidate_index": 5},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad.status_code == 400

    with Session(engine) as session:
        row = session.get(KeywordResearchRow, research_id)
        row.status = "approved"
        session.commit()

    again = test_client.post(
        f"/management/api/keyword-research/{research_id}/approve",
        json={"candidate_index": 0},
        headers={"X-CSRF-Token": csrf},
    )
    assert again.status_code == 409


def test_chinese_candidates_get_distinct_keys(client, monkeypatch):
    test_client, engine, csrf = client
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    with Session(engine) as session:
        run = KeywordResearchRunRow(
            run_date="2026-12-08",
            status="completed",
            stats={"keywords": 2, "candidates": 2},
        )
        session.add(run)
        session.commit()
        rows = [
            ("微信", "微信", "https://weixin.qq.com/"),
            ("QQ", "QQ", "https://im.qq.com/"),
        ]
        ids = []
        for keyword, name, site in rows:
            row = KeywordResearchRow(
                run_id=run.id,
                keyword=keyword,
                normalized=keyword.lower(),
                decision="search",
                reason="",
                queries=[],
                candidates=[
                    {
                        "name": name,
                        "official_site": site,
                        "download_page": None,
                        "confidence": 0.9,
                        "reason": "official",
                    }
                ],
                status="pending_review",
            )
            session.add(row)
            session.commit()
            ids.append(row.id)

    keys = []
    for research_id in ids:
        response = test_client.post(
            f"/management/api/keyword-research/{research_id}/approve",
            json={"candidate_index": 0},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 200
        keys.append(response.json()["key"])

    assert keys[0] != keys[1]
    with Session(engine) as session:
        first = session.get(AppRow, keys[0])
        second = session.get(AppRow, keys[1])
        assert first is not None and second is not None
        assert first.official_site == "https://weixin.qq.com/"
        assert second.official_site == "https://im.qq.com/"


def test_requires_csrf_for_mutations(client):
    test_client, engine, _ = client
    research_id = _seed(engine)
    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/reject",
        json={"note": "no"},
    )
    assert response.status_code == 403


def test_keyword_research_detail_and_mutations_return_404(client):
    test_client, _, csrf = client
    missing = 999999
    assert test_client.get(f"/management/api/keyword-research/{missing}").status_code == 404
    assert (
        test_client.post(
            f"/management/api/keyword-research/{missing}/approve",
            json={"candidate_index": 0},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 404
    )
    assert (
        test_client.post(
            f"/management/api/keyword-research/{missing}/reject",
            json={"note": "no"},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 404
    )


def test_reject_non_pending_research_returns_409(client):
    test_client, engine, csrf = client
    research_id = _seed(engine)
    with Session(engine) as session:
        session.get(KeywordResearchRow, research_id).status = "approved"
        session.commit()
    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/reject",
        json={"note": "no"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "candidates",
    [
        [None],
        [{"name": "Demo"}],
        [{"name": "Demo", "official_site": "http://demo.example/"}],
    ],
)
def test_approve_rejects_invalid_candidates(client, candidates):
    test_client, engine, csrf = client
    research_id = _seed(engine)
    with Session(engine) as session:
        session.get(KeywordResearchRow, research_id).candidates = candidates
        session.commit()
    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/approve",
        json={"candidate_index": 0},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_approve_reports_approval_http_error(client, monkeypatch):
    test_client, engine, csrf = client
    research_id = _seed(engine)

    def reject(*args, **kwargs):
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="host not allowed")

    monkeypatch.setattr("app.management.router.approve_request", reject)
    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/approve",
        json={"candidate_index": 0},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "host not allowed"


def test_approve_wraps_unexpected_approval_error(client, monkeypatch):
    test_client, engine, csrf = client
    research_id = _seed(engine)

    def reject(*args, **kwargs):
        raise RuntimeError("database exploded")

    monkeypatch.setattr("app.management.router.approve_request", reject)
    response = test_client.post(
        f"/management/api/keyword-research/{research_id}/approve",
        json={"candidate_index": 0},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400
    assert "approval failed" in response.json()["detail"]
