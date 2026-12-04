from __future__ import annotations

import base64
import secrets
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import init_db
from app.gates import GateOutcome
from app.management import analysis as analysis_service
from app.models import (
    AnalysisRow,
    AppRow,
    AuditRow,
    JobRow,
    OverrideRow,
    PublishRunRow,
    ReleaseRow,
    utcnow,
)

CANDIDATE = {
    "version": "2.0",
    "release_date": "2026-01-01",
    "download_url": "https://demo.com/a.exe",
    "arch": "x64",
    "kind": "exe",
    "size": 123,
    "confidence": 0.9,
    "source_url": "https://demo.com/download",
    "evidence_quote": "Version 2.0",
}


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    with Session(engine) as db:
        yield db


@pytest.fixture()
def settings(tmp_path):
    return replace(
        Settings.from_env(),
        signing_key_b64=base64.b64encode(bytes([7]) * 32).decode("ascii"),
        signing_key_id="test",
        storage_root=str(tmp_path / "public"),
        consecutive_hits_required=2,
    )


def _app(session: Session, key: str = "demo", **overrides) -> AppRow:
    values = {
        "key": key,
        "display_name": "Demo",
        "aliases": [],
        "publisher_names": ["Demo Inc."],
        "product_names": ["Demo"],
        "exe_names": ["demo.exe"],
        "official_site": "https://demo.com/",
        "official_hosts": ["demo.com"],
        "download_page": None,
        "status": "landing",
        "tier": "normal",
        "next_run_at": utcnow(),
        "fail_streak": 0,
    }
    values.update(overrides)
    row = AppRow(**values)
    session.add(row)
    session.commit()
    return row


def _analysis(
    session: Session,
    *,
    result: dict | None = None,
    app_key: str | None = "demo",
    target_type: str = "app",
    url: str = "https://demo.com/",
    status: str = "parsed",
) -> AnalysisRow:
    row = AnalysisRow(
        id=secrets.token_hex(16),
        target_type=target_type,
        app_key=app_key,
        url=url,
        status=status,
        result=dict(result or CANDIDATE),
    )
    session.add(row)
    session.commit()
    return row


def _gate(
    *,
    publish: bool = True,
    persist: bool = True,
    status: str = "active",
    download_type: str = "direct",
    reasons: list[str] | None = None,
    size: int | None = None,
    sha256: str | None = None,
) -> GateOutcome:
    return GateOutcome(
        publish=publish,
        status=status,
        download_type=download_type,
        reasons=list(reasons or []),
        persist=persist,
        size=size,
        sha256=sha256,
    )


def _patch_evaluate(monkeypatch, outcome: GateOutcome) -> dict:
    calls: dict = {}

    def fake(candidate, previous_version, official_hosts, required_hits, hits, **kwargs):
        calls.update(
            candidate=candidate,
            previous_version=previous_version,
            official_hosts=list(official_hosts),
            required_hits=required_hits,
            hits=hits,
            **kwargs,
        )
        return outcome

    monkeypatch.setattr(analysis_service, "evaluate", fake)
    return calls


def _latest_release(session: Session, key: str = "demo") -> ReleaseRow | None:
    return (
        session.query(ReleaseRow)
        .filter(ReleaseRow.key == key)
        .order_by(ReleaseRow.id.desc())
        .first()
    )


def _actions(session: Session) -> list[str]:
    return [row.action for row in session.query(AuditRow).all()]


# ---------------------------------------------------------------------------
# create_analysis
# ---------------------------------------------------------------------------


def test_create_analysis_app_uses_official_site_and_enqueues(session):
    _app(session)

    row = analysis_service.create_analysis(
        session, target_type="app", app_key="demo", url=None
    )

    assert row.id and len(row.id) == 32
    assert row.target_type == "app"
    assert row.app_key == "demo"
    assert row.url == "https://demo.com/"
    assert row.status == "queued"
    assert row.result == {}
    assert row.created_by == "management"
    assert row.job_id is not None

    job = session.get(JobRow, row.job_id)
    assert job is not None
    assert job.type == "analyze_site"
    assert job.key == f"analysis/{row.id}"
    audits = [a for a in session.query(AuditRow).all() if a.action == "analysis.create"]
    assert len(audits) == 1
    assert audits[0].actor == "management"
    assert audits[0].key == row.id


def test_create_analysis_app_falls_back_to_download_page(session):
    _app(session, official_site=None, download_page="https://demo.com/download")

    row = analysis_service.create_analysis(
        session, target_type="app", app_key="demo", url=None
    )

    assert row.url == "https://demo.com/download"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_type": "app", "app_key": None, "url": None},
        {"target_type": "app", "app_key": "missing", "url": None},
        {"target_type": "site", "app_key": "demo", "url": None},
        {"target_type": "url", "app_key": None, "url": ""},
        {"target_type": "url", "app_key": None, "url": "http://demo.com/"},
    ],
)
def test_create_analysis_rejects_invalid_inputs(session, kwargs):
    _app(session)
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.create_analysis(session, **kwargs)


def test_create_analysis_app_without_any_site_conflicts(session):
    _app(session, official_site=None, download_page=None)
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.create_analysis(
            session, target_type="app", app_key="demo", url=None
        )


def test_create_analysis_url_validates_host(session, monkeypatch):
    seen: dict = {}

    def fake_validate(url, hosts):
        seen["url"] = url
        seen["hosts"] = hosts
        return url

    monkeypatch.setattr(analysis_service, "validate_url", fake_validate)

    row = analysis_service.create_analysis(
        session,
        target_type="url",
        app_key=None,
        url="https://demo.com/download",
        created_by="operator",
    )

    assert seen == {"url": "https://demo.com/download", "hosts": ["demo.com"]}
    assert row.target_type == "url"
    assert row.app_key is None
    assert row.url == "https://demo.com/download"
    assert row.status == "queued"
    assert row.created_by == "operator"
    assert row.job_id is not None


# ---------------------------------------------------------------------------
# adopt_analysis: publish
# ---------------------------------------------------------------------------


def test_publish_writes_published_release_and_catalog(session, settings, monkeypatch):
    _app(session)
    session.add(
        ReleaseRow(
            key="demo",
            version="1.0",
            download={"type": "landing"},
            source_url="https://demo.com/old",
            published=True,
        )
    )
    session.commit()
    row = _analysis(session)
    calls = _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="publish",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert result["app_key"] == "demo"
    assert result["status"] == "adopted"
    assert result["adopted_mode"] == "publish"
    assert result["catalog_version"]
    assert calls["previous_version"] == "1.0"
    assert calls["required_hits"] == 2
    assert calls["hits"] == 1
    assert calls["digest"] is not None
    assert calls["trust_hash"] is True
    assert calls["candidate"].version == "2.0"

    release = _latest_release(session)
    assert release is not None
    assert release.version == "2.0"
    assert release.published is True
    assert release.consecutive_hits == 1

    refreshed = session.get(AnalysisRow, row.id)
    assert refreshed.status == "adopted"
    assert refreshed.adopted_mode == "publish"

    publish_run = session.query(PublishRunRow).one()
    assert publish_run.catalog_version == result["catalog_version"]
    assert (Path(settings.storage_root) / "current" / "index.json").exists()

    audits = [a for a in session.query(AuditRow).all() if a.action == "analysis.adopt"]
    assert len(audits) == 1
    assert audits[0].actor == "management"
    assert audits[0].detail["mode"] == "publish"
    assert audits[0].detail["app_key"] == "demo"


def test_publish_conflicts_when_gate_does_not_publish(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None
    assert session.get(AnalysisRow, row.id).status == "parsed"


def test_adopt_missing_analysis_conflicts(session, settings):
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            "0" * 32,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )


def test_adopt_requires_parsed_status(session, settings):
    _app(session)
    row = _analysis(session, status="queued")
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="save",
            note="",
            allow_host=False,
            settings=settings,
        )


def test_url_analysis_requires_app_key(session, settings):
    row = _analysis(session, app_key=None, target_type="url")
    with pytest.raises(analysis_service.AnalysisConflict, match="app_key required"):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="save",
            note="",
            allow_host=False,
            settings=settings,
        )


def test_url_analysis_persists_app_key_on_adoption(
    session, settings, monkeypatch
):
    _app(session, key="vendor/product")
    row = _analysis(session, app_key=None, target_type="url")
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
        app_key="vendor/product",
    )

    assert result["app_key"] == "vendor/product"
    refreshed = analysis_service.get_analysis(session, row.id)
    assert refreshed is not None
    assert refreshed.app_key == "vendor/product"
    assert refreshed.status == "saved"


def test_adopt_unknown_app_conflicts(session, settings):
    row = _analysis(session)
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="save",
            note="",
            allow_host=False,
            settings=settings,
        )


# ---------------------------------------------------------------------------
# download host policy
# ---------------------------------------------------------------------------


def test_off_domain_download_conflicts_without_allow_host(
    session, settings, monkeypatch
):
    app = _app(session)
    row = _analysis(
        session,
        result={**CANDIDATE, "download_url": "https://cdn.other.com/a.exe"},
    )
    _patch_evaluate(monkeypatch, _gate())

    with pytest.raises(analysis_service.AnalysisConflict, match="download host not allowed"):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None
    refreshed = session.get(AppRow, app.key)
    assert refreshed.official_hosts == ["demo.com"]
    assert refreshed.download_page is None


def test_allow_host_adds_domain_and_writes_release(session, settings, monkeypatch):
    app = _app(session)
    row = _analysis(
        session,
        result={**CANDIDATE, "download_url": "https://cdn.other.com/a.exe"},
    )
    calls = _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="publish",
        note="",
        allow_host=True,
        settings=settings,
    )

    assert "other.com" in calls["official_hosts"]
    refreshed = session.get(AppRow, app.key)
    # The explicitly allowed download domain lives on the override, not on the
    # app's official hosts.
    assert "other.com" not in refreshed.official_hosts
    assert refreshed.download_page == "https://demo.com/download"
    override = session.get(OverrideRow, app.key)
    assert override is not None
    assert "other.com" in override.patch["allowed_hosts"]
    assert _latest_release(session).published is True
    assert result["status"] == "adopted"

    audit = next(
        a for a in session.query(AuditRow).all() if a.action == "analysis.adopt"
    )
    assert audit.detail["allowed_host"] == "other.com"


def test_source_domain_is_added_to_official_hosts(session, settings, monkeypatch):
    app = _app(session)
    row = _analysis(
        session,
        result={**CANDIDATE, "source_url": "https://downloads.other.com/page"},
    )
    calls = _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert "other.com" in calls["official_hosts"]
    refreshed = session.get(AppRow, app.key)
    assert "other.com" in refreshed.official_hosts
    assert session.get(OverrideRow, app.key) is None


def test_allowed_download_host_is_reused_from_existing_override(
    session, settings, monkeypatch
):
    app = _app(session)
    session.add(
        OverrideRow(
            key=app.key,
            patch={"allowed_hosts": ["other.com"]},
            note="",
        )
    )
    session.commit()
    row = _analysis(
        session,
        result={**CANDIDATE, "download_url": "https://cdn.other.com/a.exe"},
    )
    calls = _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert "other.com" in calls["official_hosts"]
    assert "other.com" not in session.get(AppRow, app.key).official_hosts
    override = session.get(OverrideRow, app.key)
    assert "other.com" in override.patch["allowed_hosts"]


# ---------------------------------------------------------------------------
# force
# ---------------------------------------------------------------------------


def test_force_requires_persist(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=False))

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="force",
            note="manual override",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None
    assert session.get(AnalysisRow, row.id).status == "parsed"


def test_force_requires_note(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    with pytest.raises(analysis_service.AnalysisConflict, match="force requires a note"):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="force",
            note="   ",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None


def test_force_publishes_when_persist_without_publish(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="force",
        note="manual override",
        allow_host=False,
        settings=settings,
    )

    assert result["status"] == "adopted"
    assert result["adopted_mode"] == "force"
    assert result["catalog_version"]
    release = _latest_release(session)
    assert release is not None and release.published is True
    assert session.get(AnalysisRow, row.id).adopted_mode == "force"

    audit = next(
        a for a in session.query(AuditRow).all() if a.action == "analysis.adopt"
    )
    assert audit.detail["note"] == "manual override"


def test_force_conflicts_when_gate_would_publish(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="force",
            note="manual override",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None


# ---------------------------------------------------------------------------
# manual_verify
# ---------------------------------------------------------------------------


def test_manual_verify_requires_note(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="manual_verify",
            note="   ",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None


def test_manual_verify_uses_required_hits_and_publishes(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    calls = _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="manual_verify",
        note="checked by hand",
        allow_host=False,
        settings=settings,
    )

    assert calls["hits"] == settings.consecutive_hits_required == 2
    assert result["status"] == "adopted"
    assert result["adopted_mode"] == "manual_verify"
    assert result["catalog_version"]
    assert _latest_release(session).published is True

    audit = next(
        a for a in session.query(AuditRow).all() if a.action == "analysis.adopt"
    )
    assert audit.detail["note"] == "checked by hand"


def test_manual_verify_requires_persist(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=False))

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="manual_verify",
            note="checked by hand",
            allow_host=False,
            settings=settings,
        )


# ---------------------------------------------------------------------------
# save
# ---------------------------------------------------------------------------


def test_save_writes_unpublished_release(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert result["status"] == "saved"
    assert result["adopted_mode"] == "save"
    assert result["catalog_version"] is None
    release = _latest_release(session)
    assert release is not None
    assert release.published is False
    assert session.get(AnalysisRow, row.id).status == "saved"
    assert session.query(PublishRunRow).count() == 0


def test_save_conflicts_when_not_persistable(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=False))

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="save",
            note="",
            allow_host=False,
            settings=settings,
        )


def test_save_keeps_existing_published_release_published(
    session, settings, monkeypatch
):
    _app(session)
    existing = ReleaseRow(
        key="demo",
        version="2.0",
        download={"type": "direct"},
        source_url="https://demo.com/old",
        published=True,
    )
    session.add(existing)
    session.commit()
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    result = analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert result["status"] == "saved"
    session.expire_all()
    refreshed = session.get(ReleaseRow, existing.id)
    assert refreshed.published is True


def test_publish_sets_active_status_for_unresolved_app(
    session, settings, monkeypatch
):
    app = _app(session, status="unresolved")
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True, status="active"))

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="publish",
        note="",
        allow_host=False,
        settings=settings,
    )

    refreshed = session.get(AppRow, app.key)
    assert refreshed.status == "active"
    assert refreshed.last_run_at is not None


def test_publish_sets_landing_status_for_unresolved_app(
    session, settings, monkeypatch
):
    app = _app(session, status="unresolved")
    row = _analysis(session)
    _patch_evaluate(
        monkeypatch,
        _gate(publish=True, persist=True, status="landing", download_type="landing"),
    )

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="publish",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert session.get(AppRow, app.key).status == "landing"


def test_save_keeps_active_app_status(session, settings, monkeypatch):
    app = _app(session, status="active")
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
    )

    refreshed = session.get(AppRow, app.key)
    assert refreshed.status == "active"
    assert refreshed.last_run_at is not None


def test_adopt_merges_existing_override(session, settings, monkeypatch):
    app = _app(session)
    session.add(
        OverrideRow(
            key="demo",
            patch={
                "download_page": "https://old.example.com/",
                "allowed_hosts": ["legacy.com"],
                "display_name": "Custom Demo",
                "official_site": "https://custom.example.com/",
            },
            note="keep this note",
        )
    )
    session.commit()
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="publish",
        note="",
        allow_host=False,
        settings=settings,
    )

    override = session.get(OverrideRow, app.key)
    assert override.note == "keep this note"
    assert override.patch["download_page"] == "https://demo.com/download"
    assert override.patch["allowed_hosts"] == ["demo.com", "legacy.com"]
    assert override.patch["display_name"] == "Custom Demo"
    assert override.patch["official_site"] == "https://custom.example.com/"

    audit = next(
        a for a in session.query(AuditRow).all() if a.action == "analysis.adopt"
    )
    assert audit.detail["override"]["before"]["download_page"] == (
        "https://old.example.com/"
    )
    assert audit.detail["override"]["after"]["download_page"] == (
        "https://demo.com/download"
    )


def test_adopt_reconstructs_candidate_sha256(session, settings, monkeypatch):
    _app(session)
    digest = "a" * 64
    row = _analysis(session, result={**CANDIDATE, "sha256": digest})
    calls = _patch_evaluate(monkeypatch, _gate(publish=False, persist=True))

    analysis_service.adopt_analysis(
        session,
        row.id,
        mode="save",
        note="",
        allow_host=False,
        settings=settings,
    )

    assert calls["candidate"].sha256 == digest
    assert _latest_release(session).download["sha256"] == digest


def test_catalog_failure_rolls_back_published_state(session, settings, monkeypatch):
    app = _app(session, status="unresolved")
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(analysis_service, "publish_catalog", boom)

    with pytest.raises(
        analysis_service.AnalysisConflict, match="catalog publish failed"
    ):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )

    session.expire_all()
    release = _latest_release(session)
    assert release is not None
    assert release.published is False
    assert session.get(AnalysisRow, row.id).status == "parsed"
    assert session.get(AppRow, app.key).status == "unresolved"


def test_adopt_rejects_unknown_mode(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate())

    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="yolo",
            note="",
            allow_host=False,
            settings=settings,
        )


def test_publish_conflicts_without_signing_key(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))
    settings = replace(settings, signing_key_b64="")

    with pytest.raises(
        analysis_service.AnalysisConflict, match="SIGNING_KEY_B64 not configured"
    ):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None


def test_publish_conflicts_with_malformed_signing_key(session, settings, monkeypatch):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))
    settings = replace(settings, signing_key_b64="not-base64")

    with pytest.raises(
        analysis_service.AnalysisConflict, match="SIGNING_KEY_B64 invalid"
    ):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None


def test_publish_conflicts_with_wrong_length_signing_key(
    session, settings, monkeypatch
):
    _app(session)
    row = _analysis(session)
    _patch_evaluate(monkeypatch, _gate(publish=True, persist=True))
    settings = replace(
        settings, signing_key_b64=base64.b64encode(b"short").decode("ascii")
    )

    with pytest.raises(
        analysis_service.AnalysisConflict, match="SIGNING_KEY_B64 invalid"
    ):
        analysis_service.adopt_analysis(
            session,
            row.id,
            mode="publish",
            note="",
            allow_host=False,
            settings=settings,
        )

    assert _latest_release(session) is None


# ---------------------------------------------------------------------------
# reject / read helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["parsed", "saved"])
def test_reject_sets_rejected_and_audits(session, status):
    row = _analysis(session, status=status)

    analysis_service.reject_analysis(session, row.id, "not this release")

    refreshed = session.get(AnalysisRow, row.id)
    assert refreshed.status == "rejected"
    audits = [a for a in session.query(AuditRow).all() if a.action == "analysis.reject"]
    assert len(audits) == 1
    assert audits[0].actor == "management"
    assert audits[0].key == row.id
    assert audits[0].detail["note"] == "not this release"


@pytest.mark.parametrize("status", ["adopted", "rejected", "queued"])
def test_reject_finalized_analysis_conflicts(session, status):
    row = _analysis(session, status=status)
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.reject_analysis(session, row.id, "too late")
    assert session.get(AnalysisRow, row.id).status == status


def test_reject_missing_analysis_conflicts(session):
    with pytest.raises(analysis_service.AnalysisConflict):
        analysis_service.reject_analysis(session, "0" * 32, "nope")


def test_get_and_list_analyses(session):
    first = _analysis(session, status="parsed")
    second = _analysis(session, status="saved")
    third = _analysis(session, status="parsed")

    assert analysis_service.get_analysis(session, first.id).id == first.id
    assert analysis_service.get_analysis(session, "0" * 32) is None

    parsed = analysis_service.list_analyses(session, status="parsed")
    assert {row.id for row in parsed} == {first.id, third.id}

    everything = analysis_service.list_analyses(session, limit=2)
    assert len(everything) == 2
    assert {row.id for row in everything} <= {first.id, second.id, third.id}


def test_list_analyses_clamps_limits(session):
    session.add_all(
        [
            AnalysisRow(
                id=secrets.token_hex(16),
                target_type="url",
                app_key=None,
                url=f"https://demo.com/{index}",
                status="parsed",
                result={},
            )
            for index in range(205)
        ]
    )
    session.commit()

    assert len(analysis_service.list_analyses(session, limit=-1)) == 1
    assert len(analysis_service.list_analyses(session, limit=1000)) == 200
