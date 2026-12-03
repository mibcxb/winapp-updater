import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import init_db
from app.main import create_app
from app.models import AppRow, OverrideRow


@pytest.mark.integration
def test_postgres_api_admin_roundtrip(tmp_path):
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("set DATABASE_URL to a postgres database")

    engine = create_engine(url)
    init_db(engine)
    key = f"pg/{uuid.uuid4().hex}"
    with Session(engine) as session:
        session.add(
            AppRow(
                key=key,
                display_name="PG Demo",
                aliases=[],
                publisher_names=["PG Inc."],
                product_names=["PG Demo"],
                exe_names=[],
                official_hosts=["demo.com"],
                official_site="https://demo.com/",
                download_page="https://demo.com/",
                status="active",
                tier="normal",
                fail_streak=0,
            )
        )
        session.commit()

    try:
        app = create_app(engine=engine, admin_token="secret", storage_root=str(tmp_path))
        with TestClient(app) as client:
            health = client.get("/healthz")
            assert health.status_code == 200
            assert health.json()["database"] == "ok"

            headers = {"X-Admin-Token": "secret"}
            response = client.put(
                f"/api/apps/{key}/override",
                headers=headers,
                json={"patch": {"status": "landing"}, "note": "postgres"},
            )
            assert response.status_code == 200
            detail = client.get(f"/api/apps/{key}", headers=headers).json()
            assert detail["override"]["patch"]["status"] == "landing"
    finally:
        with Session(engine) as session:
            session.query(OverrideRow).filter_by(key=key).delete()
            session.query(AppRow).filter_by(key=key).delete()
            session.commit()
