from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

import structlog
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.crawl import Crawler, RobotsDisallowed
from app.discovery import discover
from app.extract import extract_release
from app.gates import evaluate
from app.jobs import claim, complete, fail
from app.llm import LlmClient
from app.models import AppRow, JobRow, ReleaseRow, utcnow
from app.publish import LocalStorage, publish_catalog
from app.releases import upsert_release
from app.search import SearchProvider
from app.urlguard import UrlRejected, head_check, validate_url


@dataclass
class Deps:
    search: SearchProvider
    crawler: Crawler
    llm: LlmClient
    storage: LocalStorage
    signing_key: object
    key_id: str
    threshold: float = 0.60
    required_hits: int = 2
    validate_url: object = validate_url
    head_check: object = head_check
    overrides: dict = field(default_factory=dict)


def _refresh_app(session: Session, app: AppRow, deps: Deps) -> None:
    known = {d for d in app.official_hosts}
    site = app.official_site
    discovered = False
    if not site:
        site, _scored = discover(
            {
                "display_name": app.display_name,
                "aliases": app.aliases,
                "publisher_names": app.publisher_names,
            },
            deps.search,
            known,
            deps.threshold,
        )
        if not site:
            app.status = "unresolved"
            app.last_run_at = utcnow()
            session.commit()
            return
        discovered = True

    try:
        deps.validate_url(site, [urlsplit(site).hostname or ""])
    except UrlRejected:
        app.status = "unresolved"
        app.last_run_at = utcnow()
        session.commit()
        return

    if discovered:
        app.official_site = site
        app.download_page = site
        app.official_hosts = [registrable_domain(urlsplit(site).hostname or "")]
        app.status = "landing"

    try:
        deps.validate_url(site, [urlsplit(site).hostname or ""])
    except UrlRejected:
        app.status = "unresolved"
        app.last_run_at = utcnow()
        session.commit()
        return

    candidate = extract_release(
        {"display_name": app.display_name, "key": app.key, "aliases": app.aliases},
        site,
        deps.crawler,
        deps.llm,
    )
    release = (
        session.query(ReleaseRow)
        .filter(ReleaseRow.key == app.key)
        .order_by(ReleaseRow.id.desc())
        .first()
    )
    hits = (release.consecutive_hits + 1) if release and release.version == candidate.version else 1
    outcome = evaluate(
        candidate,
        release.version if release else None,
        app.official_hosts,
        deps.required_hits,
        hits,
        validate=deps.validate_url,
        head=deps.head_check,
    )
    upsert_release(session, app.key, candidate, download_type=outcome.download_type)
    app.status = outcome.status
    app.last_run_at = utcnow()
    app.fail_streak = 0
    session.commit()
    if outcome.publish:
        publish_catalog(session, deps.signing_key, deps.key_id, deps.storage)


def handle_job(session: Session, job: JobRow, deps: Deps) -> None:
    structlog.contextvars.bind_contextvars(job_id=job.id, app_key=job.key)
    try:
        if job.type in ("refresh_app", "discover_site", "extract_release"):
            app = session.get(AppRow, job.key)
            if app is not None:
                _refresh_app(session, app, deps)
        elif job.type == "publish":
            publish_catalog(session, deps.signing_key, deps.key_id, deps.storage)
        else:
            raise ValueError(f"unknown job type: {job.type}")
    except RobotsDisallowed:
        complete(session, job.id)
    except Exception as exc:  # noqa: BLE001
        app = session.get(AppRow, job.key)
        if app is not None:
            app.fail_streak = (app.fail_streak or 0) + 1
            if app.fail_streak >= 5:
                app.status = "stale"
            session.commit()
        fail(session, job.id, str(exc))
    else:
        complete(session, job.id)
    finally:
        structlog.contextvars.clear_contextvars()


def run_once(session: Session, deps: Deps, worker_id: str = "w1") -> bool:
    job = claim(session, worker_id)
    if job is None:
        return False
    handle_job(session, job, deps)
    return True
