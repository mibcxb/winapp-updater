from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import init_db
from app.keyword_research import (
    _pick_candidates,
    _search,
    run_keyword_research,
    schedule_keyword_research,
)
from app.llm import FakeLlm
from app.models import (
    JobRow,
    KeywordResearchRow,
    KeywordResearchRunRow,
    KeywordSearchRow,
    utcnow,
)
from app.pipeline import Deps
from app.search import FakeSearch, SearchHit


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


def _deps(tmp_path: Path, responses, hits) -> Deps:
    return Deps(
        search=FakeSearch(hits),
        crawler=object(),
        llm=FakeLlm(responses),
        storage=object(),
        signing_key=object(),
        key_id="test",
        evidence_dir=tmp_path,
    )


def _seed_keyword(session: Session, text: str = "demo") -> None:
    now = utcnow()
    session.add(
        KeywordSearchRow(
            keyword=text,
            normalized=text,
            count=3,
            first_seen_at=now,
            last_seen_at=now,
        )
    )
    session.commit()


def _configured(monkeypatch) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("SEARCH_PROVIDER", "fake")


def test_skips_without_llm_configuration(session, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_MODEL", "")
    _seed_keyword(session)

    run_keyword_research(session, _deps(tmp_path, [], {}))

    run = session.scalar(select(KeywordResearchRunRow))
    assert run is not None
    assert run.status == "skipped"
    assert session.scalar(select(func.count()).select_from(KeywordResearchRow)) == 0


def test_produces_pending_review_candidate(session, tmp_path, monkeypatch):
    _configured(monkeypatch)
    _seed_keyword(session)
    hits = {
        "demo 官网": [
            SearchHit(url="https://demo.example/", title="Demo", snippet="download"),
        ]
    }
    responses = [
        {
            "items": [
                {
                    "keyword": "demo",
                    "normalized": "demo",
                    "should_search": True,
                    "reason": "software",
                    "queries": ["demo 官网"],
                }
            ]
        },
        {
            "software_exists": True,
            "candidates": [
                {
                    "name": "Demo",
                    "official_site": "https://demo.example/",
                    "download_page": "https://demo.example/download",
                    "confidence": 0.9,
                    "reason": "official site",
                }
            ],
        },
    ]

    run_keyword_research(session, _deps(tmp_path, responses, hits))

    research = session.scalar(select(KeywordResearchRow))
    assert research is not None
    assert research.status == "pending_review"
    assert research.candidates[0]["official_site"] == "https://demo.example/"
    run = session.scalar(select(KeywordResearchRunRow))
    assert run.status == "completed"
    keyword = session.scalar(select(KeywordSearchRow))
    assert keyword.last_analyzed_at is not None


def test_drops_candidate_url_not_in_search_hits(session, tmp_path, monkeypatch):
    _configured(monkeypatch)
    _seed_keyword(session)
    hits = {"demo 官网": [SearchHit(url="https://demo.example/", title="Demo")]}
    responses = [
        {
            "items": [
                {
                    "keyword": "demo",
                    "normalized": "demo",
                    "should_search": True,
                    "reason": "software",
                    "queries": ["demo 官网"],
                }
            ]
        },
        {
            "software_exists": True,
            "candidates": [
                {
                    "name": "Fake",
                    "official_site": "https://evil.example/",
                    "confidence": 1.0,
                    "reason": "invented",
                }
            ],
        },
    ]

    run_keyword_research(session, _deps(tmp_path, responses, hits))

    research = session.scalar(select(KeywordResearchRow))
    assert research.candidates == []
    assert research.decision == "no_match"


def test_same_day_run_is_not_repeated(session, tmp_path, monkeypatch):
    _configured(monkeypatch)
    _seed_keyword(session)
    session.add(
        KeywordResearchRunRow(
            run_date=datetime.now().astimezone().date().isoformat(),
            status="completed",
            stats={"keywords": 0},
        )
    )
    session.commit()

    run_keyword_research(session, _deps(tmp_path, [], {}))

    assert session.scalar(select(func.count()).select_from(KeywordResearchRunRow)) == 1
    assert session.scalar(select(func.count()).select_from(KeywordResearchRow)) == 0


def test_failure_marks_run_failed_and_retry_works(session, tmp_path, monkeypatch):
    _configured(monkeypatch)
    _seed_keyword(session)
    calls = {"n": 0}

    def plan(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient failure")
        return []

    monkeypatch.setattr("app.keyword_research._plan_keywords", plan)

    with pytest.raises(RuntimeError):
        run_keyword_research(session, _deps(tmp_path, [], {}))
    run = session.scalar(select(KeywordResearchRunRow))
    assert run.status == "failed"
    assert "transient failure" in (run.error or "")

    run_keyword_research(session, _deps(tmp_path, [], {}))
    session.refresh(run)
    assert run.status == "completed"
    assert run.error is None


def test_purges_keywords_past_retention(session, tmp_path, monkeypatch):
    _configured(monkeypatch)
    monkeypatch.setenv("KEYWORD_RETENTION_DAYS", "180")
    monkeypatch.setenv("KEYWORD_RESEARCH_MAX_KEYWORDS", "0")
    old = utcnow() - timedelta(days=200)
    recent = utcnow()
    session.add(
        KeywordSearchRow(
            keyword="old",
            normalized="old",
            count=1,
            first_seen_at=old,
            last_seen_at=old,
        )
    )
    session.add(
        KeywordSearchRow(
            keyword="recent",
            normalized="recent",
            count=1,
            first_seen_at=recent,
            last_seen_at=recent,
        )
    )
    session.commit()

    run_keyword_research(session, _deps(tmp_path, [], {}))

    remaining = session.scalars(select(KeywordSearchRow)).all()
    assert [row.normalized for row in remaining] == ["recent"]
    run = session.scalar(select(KeywordResearchRunRow))
    assert run.stats["purged"] == 1


def test_scheduler_only_enqueues_after_configured_hour(session, monkeypatch):
    monkeypatch.setenv("KEYWORD_RESEARCH_ENABLED", "true")
    monkeypatch.setenv("KEYWORD_RESEARCH_HOUR", "3")

    before = datetime(2026, 12, 7, 2, 0).astimezone()
    after = datetime(2026, 12, 7, 3, 0).astimezone()

    assert schedule_keyword_research(session, before) is None
    job_id = schedule_keyword_research(session, after)
    assert job_id is not None
    assert session.scalar(select(JobRow).where(JobRow.id == job_id)) is not None

    session.add(
        KeywordResearchRunRow(
            run_date=after.date().isoformat(),
            status="completed",
            stats={"keywords": 0},
        )
    )
    session.commit()
    assert schedule_keyword_research(session, after) is None


def test_search_counts_repeated_urls_across_queries(tmp_path):
    deps = _deps(
        tmp_path,
        [],
        {
            "demo 官网": [
                SearchHit(url="https://demo.example/", title="Demo"),
                SearchHit(url="https://other.example/", title="Other"),
            ],
            "demo download": [
                SearchHit(url="https://demo.example/", title="Demo"),
            ],
        },
    )

    hits = _search(deps, ["demo 官网", "demo download"])
    by_url = {hit.url: hit for hit in hits}

    assert by_url["https://demo.example/"].matched_queries == 2
    assert by_url["https://other.example/"].matched_queries == 1


def test_pick_candidates_rejects_download_aggregators(tmp_path):
    hits = [
        SearchHit(url="https://softonic.com/demo", title="Demo download"),
        SearchHit(url="https://demo.example/", title="Demo official"),
    ]
    deps = _deps(
        tmp_path,
        [
            {
                "candidates": [
                    {
                        "name": "Demo",
                        "official_site": "https://softonic.com/demo",
                        "confidence": 0.99,
                    },
                    {
                        "name": "Demo",
                        "official_site": "https://demo.example/",
                        "confidence": 0.55,
                    },
                ]
            }
        ],
        {},
    )

    candidates, reason = _pick_candidates(deps, "demo", hits)

    assert reason == "candidate found"
    assert [candidate["official_site"] for candidate in candidates] == [
        "https://demo.example/"
    ]


def test_pick_candidates_boosts_domain_match_and_sorts(tmp_path):
    hits = [
        SearchHit(url="https://unrelated.example/", title="Unrelated"),
        SearchHit(url="https://demo.example/", title="Demo official"),
    ]
    deps = _deps(
        tmp_path,
        [
            {
                "candidates": [
                    {
                        "name": "Demo",
                        "official_site": "https://unrelated.example/",
                        "confidence": 0.6,
                    },
                    {
                        "name": "Demo",
                        "official_site": "https://demo.example/",
                        "confidence": 0.5,
                    },
                ]
            }
        ],
        {},
    )

    candidates, _ = _pick_candidates(deps, "demo", hits)

    assert candidates[0]["official_site"] == "https://demo.example/"
    assert "域名匹配" in candidates[0]["signals"]


def test_pick_candidates_boosts_known_catalog_hosts(tmp_path):
    hits = [SearchHit(url="https://catalog.example/", title="Catalog")]
    deps = _deps(
        tmp_path,
        [
            {
                "candidates": [
                    {
                        "name": "Tool",
                        "official_site": "https://catalog.example/",
                        "confidence": 0.4,
                    }
                ]
            }
        ],
        {},
    )

    candidates, _ = _pick_candidates(
        deps, "tool", hits, known_hosts={"catalog.example"}
    )

    assert candidates[0]["confidence"] == pytest.approx(0.6)
    assert "目录已收录" in candidates[0]["signals"]


def test_search_strips_tracking_and_fragments(tmp_path):
    deps = _deps(
        tmp_path,
        [],
        {
            "demo 官网": [
                SearchHit(url="https://demo.example/?utm_source=x#1", title="Demo"),
            ],
            "demo download": [
                SearchHit(url="https://demo.example/?vm=r", title="Demo"),
            ],
        },
    )

    hits = _search(deps, ["demo 官网", "demo download"])

    assert [hit.url for hit in hits] == ["https://demo.example/"]
    assert hits[0].matched_queries == 2


def test_pick_candidates_matches_model_normalized_url(tmp_path):
    hits = [SearchHit(url="https://7-zip.org/", title="7-Zip")]
    deps = _deps(
        tmp_path,
        [
            {
                "candidates": [
                    {
                        "name": "7-Zip",
                        "official_site": "https://7-zip.org",
                        "download_page": "https://7-zip.org/download.html?utm_source=x",
                        "confidence": 0.9,
                    }
                ]
            }
        ],
        {},
    )
    hits.append(SearchHit(url="https://7-zip.org/download.html", title="Download"))

    candidates, reason = _pick_candidates(deps, "7-Zip", hits)

    assert reason == "candidate found"
    assert candidates[0]["official_site"] == "https://7-zip.org/"
    assert candidates[0]["download_page"] == "https://7-zip.org/download.html"


def test_pick_candidates_falls_back_to_same_host_hits(tmp_path):
    hits = [
        SearchHit(url="https://www.voidtools.com/zh-cn/", title="Everything"),
        SearchHit(
            url="https://www.voidtools.com/zh-cn/downloads/", title="下载"
        ),
    ]
    deps = _deps(
        tmp_path,
        [
            {
                "candidates": [
                    {
                        "name": "Everything",
                        "official_site": "https://www.voidtools.com/",
                        "download_page": "https://www.voidtools.com/downloads/",
                        "confidence": 0.8,
                    }
                ]
            }
        ],
        {},
    )

    candidates, reason = _pick_candidates(deps, "Everything", hits)

    assert reason == "candidate found"
    assert candidates[0]["official_site"] == "https://www.voidtools.com/"
    assert (
        candidates[0]["download_page"]
        == "https://www.voidtools.com/zh-cn/downloads/"
    )
    assert "同域匹配" in candidates[0]["signals"]


def test_pick_candidates_rejects_unknown_host(tmp_path):
    hits = [SearchHit(url="https://demo.example/", title="Demo")]
    deps = _deps(
        tmp_path,
        [
            {
                "candidates": [
                    {
                        "name": "Demo",
                        "official_site": "https://fabricated.example/",
                        "confidence": 0.99,
                    }
                ]
            }
        ],
        {},
    )

    candidates, reason = _pick_candidates(deps, "demo", hits)

    assert candidates == []
    assert reason == "no matching software"

