from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.main import create_app


def test_healthz_returns_ok(tmp_path):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    client = TestClient(create_app(engine=engine, storage_root=str(tmp_path)))
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["version"]
    assert resp.json()["database"] == "ok"
    assert resp.json()["storage"] == "ok"


def test_healthz_reports_missing_storage(tmp_path):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    client = TestClient(create_app(engine=engine, storage_root=str(tmp_path / "missing")))
    resp = client.get("/healthz")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "storage unavailable"


def test_healthz_reports_database_failure(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    client = TestClient(create_app(engine=engine, storage_root=str(tmp_path)))

    def fail_connect():
        raise RuntimeError("database is down")

    monkeypatch.setattr(engine, "connect", fail_connect)
    resp = client.get("/healthz")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "database unavailable"
