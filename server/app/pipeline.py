from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.crawl import Crawler, RobotsDisallowed
from app.discovery import discover
from app.evidence import record_evidence
from app.extract import extract_release
from app.gates import evaluate
from app.jobs import MAX_ATTEMPTS, claim, complete, fail
from app.llm import LlmClient
from app.models import (
    AnalysisRow,
    AppRow,
    JobRow,
    OverrideRow,
    ReleaseRow,
    SiteRequestRow,
    utcnow,
)
from app.publish import LocalStorage, publish_catalog
from app.quarantine import StaticCrawler
from app.releases import upsert_release
from app.search import SearchProvider
from app.urlguard import DEFAULT_HASH_MAX_BYTES, UrlRejected, head_check, validate_url

logger = structlog.get_logger("pipeline")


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
    hash_check: object | None = None
    hash_max_bytes: int = DEFAULT_HASH_MAX_BYTES
    evidence_dir: Path = Path("evidence")
    quarantine_factory: object | None = None
    quarantine_max_bytes: int = 2 * 1024 * 1024
    quarantine_timeout_s: float = 10.0
    trust_download_hash: bool = False
    binary_probe: object | None = None
    probe_max_bytes: int = 500 * 1024 * 1024
    manual_probe_max_bytes: int = 2 * 1024 * 1024 * 1024


def _refresh_app(session: Session, app: AppRow, deps: Deps, job_id: int) -> dict:
    override = session.get(OverrideRow, app.key)
    patch = (override.patch or {}) if override else {}
    patch_hosts = {
        host.lower().rstrip(".")
        for host in (patch.get("allowed_hosts") or [])
        if isinstance(host, str) and host
    }
    known = set(app.official_hosts or []) | patch_hosts
    site = patch.get("official_site") or app.official_site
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
            return {
                "outcome": "unresolved",
                "message": "没有找到官网，应用保持未解析",
                "site": None,
            }
        discovered = True
    elif patch.get("official_site") and not app.official_hosts:
        host = urlsplit(site).hostname or ""
        if host:
            # Explicit adoption of a site for a previously unresolved app.
            app.official_site = site
            if not patch.get("download_page"):
                app.download_page = site
            app.official_hosts = sorted({registrable_domain(host), *patch_hosts})
            app.status = "landing"

    try:
        deps.validate_url(site, [urlsplit(site).hostname or ""])
    except UrlRejected as exc:
        app.status = "unresolved"
        app.last_run_at = utcnow()
        session.commit()
        return {
            "outcome": "rejected",
            "message": "官网 URL 未通过安全校验",
            "site": site,
            "reasons": [str(exc)],
        }

    if discovered:
        app.official_site = site
        app.download_page = site
        app.official_hosts = [registrable_domain(urlsplit(site).hostname or "")]
        app.status = "landing"
    if patch_hosts:
        app.official_hosts = sorted(set(app.official_hosts or []) | patch_hosts)

    candidate = extract_release(
        {"display_name": app.display_name, "key": app.key, "aliases": app.aliases},
        site,
        deps.crawler,
        deps.llm,
    )
    try:
        record_evidence(session, job_id, app.key, deps.evidence_dir, candidate.evidence)
    except Exception as exc:  # noqa: BLE001
        logger.warning("evidence.record_failed", error=str(exc), app_key=app.key)
    previous_published = session.scalar(
        select(ReleaseRow)
        .where(ReleaseRow.key == app.key, ReleaseRow.published.is_(True))
        .order_by(ReleaseRow.id.desc())
        .limit(1)
    )
    latest_any = session.scalar(
        select(ReleaseRow).where(ReleaseRow.key == app.key).order_by(ReleaseRow.id.desc()).limit(1)
    )
    hits = (
        latest_any.consecutive_hits + 1
        if latest_any and latest_any.version == candidate.version
        else 1
    )
    if candidate.kind is None and candidate.download_url:
        suffix = urlsplit(candidate.download_url).path.lower()
        if suffix.endswith(".exe"):
            candidate.kind = "exe"
        elif suffix.endswith(".msi"):
            candidate.kind = "msi"
    if (
        (candidate.version is None or candidate.kind is None)
        and candidate.download_url
        and hits >= deps.required_hits
        and deps.binary_probe is not None
    ):
        try:
            meta = deps.binary_probe(
                candidate.download_url,
                app.official_hosts or [],
                max_bytes=deps.probe_max_bytes,
            )
        except Exception as exc:  # noqa: BLE001 - probing is best effort
            logger.warning(
                "binary.probe_failed", error=str(exc), app_key=app.key
            )
        else:
            if meta.kind and candidate.kind is None:
                candidate.kind = meta.kind
            if meta.version and candidate.version is None:
                candidate.version = meta.version
                logger.info(
                    "binary.version_found",
                    app_key=app.key,
                    version=meta.version,
                    source=meta.source,
                )
            if meta.kind:
                candidate.sha256 = meta.sha256
                candidate.size = meta.size
    outcome = evaluate(
        candidate,
        previous_published.version if previous_published else None,
        app.official_hosts or [],
        deps.required_hits,
        hits,
        validate=deps.validate_url,
        head=deps.head_check,
        digest=deps.hash_check,
        max_hash_bytes=deps.hash_max_bytes,
        trust_hash=deps.trust_download_hash,
    )
    status = patch["status"] if patch.get("status") else outcome.status
    app.last_run_at = utcnow()
    app.fail_streak = 0

    if not outcome.persist:
        app.status = status
        session.commit()
        return {
            "outcome": "gated",
            "message": "提取结果被门控拒绝，未写入版本记录",
            "site": site,
            "version": candidate.version,
            "status": status,
            "hits": hits,
            "required_hits": deps.required_hits,
            "reasons": outcome.reasons,
        }
    row = upsert_release(
        session,
        app.key,
        candidate,
        download_type=outcome.download_type,
        size=outcome.size,
        sha256=outcome.sha256,
    )
    if outcome.publish:
        row.published = True
    app.status = status
    result = {
        "outcome": "published" if outcome.publish else "persisted",
        "message": (
            f"已发布版本 {candidate.version}"
            if outcome.publish and candidate.version
            else "已发布落地页（未识别版本）"
            if outcome.publish
            else f"已写入版本 {candidate.version or '（未识别）'}，等待连续命中"
        ),
        "site": site,
        "version": candidate.version,
        "status": status,
        "hits": hits,
        "required_hits": deps.required_hits,
        "published": outcome.publish,
        "download": {
            "type": outcome.download_type,
            "url": candidate.download_url,
            "size": outcome.size,
            "sha256": outcome.sha256,
        },
        "reasons": outcome.reasons,
    }
    if outcome.publish:
        try:
            version = publish_catalog(session, deps.signing_key, deps.key_id, deps.storage)
            session.commit()
        except Exception:
            session.rollback()
            raise
        result["catalog_version"] = version
        logger.info("catalog.published", catalog_version=version, app_key=app.key)
    else:
        session.commit()
    return result


def _backfill_hash(session: Session, app: AppRow, deps: Deps) -> None:
    release = session.scalar(
        select(ReleaseRow)
        .where(ReleaseRow.key == app.key, ReleaseRow.published.is_(True))
        .order_by(ReleaseRow.id.desc())
        .limit(1)
    )
    if release is None or deps.hash_check is None:
        return
    download = dict(release.download or {})
    url = download.get("url")
    if download.get("type") != "direct" or not url or download.get("sha256"):
        return
    try:
        deps.validate_url(url, app.official_hosts or [])
        info = deps.hash_check(
            url,
            app.official_hosts or [],
            allow_public_redirects=deps.trust_download_hash,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("hash_release.failed", app_key=app.key, error=str(exc))
        return
    download["sha256"] = info.sha256
    if getattr(info, "size", 0) > 0:
        download["size"] = info.size
    release.download = download
    session.commit()
    version = publish_catalog(session, deps.signing_key, deps.key_id, deps.storage)
    logger.info("hash_release.published", app_key=app.key, catalog_version=version)


def _parse_site_request(session: Session, job_id: int, request_id: str, deps: Deps) -> None:
    row = session.get(SiteRequestRow, request_id)
    if row is None or row.status not in ("pending", "failed"):
        return
    row.status = "parsing"
    row.error = None
    session.commit()

    try:
        host = urlsplit(row.url).hostname or ""
        deps.validate_url(row.url, [host])
        root = registrable_domain(host)
        crawler = (
            deps.quarantine_factory([root])
            if deps.quarantine_factory
            else StaticCrawler(
                [root],
                max_bytes=deps.quarantine_max_bytes,
                timeout=deps.quarantine_timeout_s,
            )
        )
        candidate = extract_release(
            {
                "display_name": row.display_name,
                "key": f"site-request/{row.id}",
                "aliases": [],
            },
            row.url,
            crawler,
            deps.llm,
        )
        record_evidence(
            session,
            job_id,
            f"site-request/{row.id}",
            Path(deps.evidence_dir) / "quarantine",
            candidate.evidence,
        )
        row.result = {
            "version": candidate.version,
            "release_date": candidate.release_date,
            "download_url": candidate.download_url,
            "arch": candidate.arch,
            "kind": candidate.kind,
            "size": candidate.size,
            "confidence": candidate.confidence,
            "source_url": candidate.source_url,
            "evidence_quote": candidate.evidence_quote,
        }
        row.status = "parsed"
        logger.info("site_request.parsed", request_id=request_id)

        from app.site_requests import approve_request, should_auto_approve

        if should_auto_approve(row, row.result):
            row.result = {**row.result, "auto_approved": True}
            try:
                approve_request(
                    session,
                    request_id,
                    note="github auto-approve",
                    actor="system",
                )
                logger.info("site_request.auto_approved", request_id=request_id)
            except Exception as exc:  # noqa: BLE001 - keep the parsed result
                session.rollback()
                row = session.get(SiteRequestRow, request_id)
                if row is not None:
                    row.status = "parsed"
                    row.result = {
                        **(row.result or {}),
                        "auto_approve_error": str(exc)[:300],
                    }
                    session.commit()
                logger.warning(
                    "site_request.auto_approve_failed",
                    request_id=request_id,
                    error=str(exc),
                )
    except Exception as exc:  # noqa: BLE001
        row.status = "failed"
        row.error = str(exc)[:2000]
        logger.warning("site_request.failed", request_id=request_id, error=str(exc))
    session.commit()


def _analyze_site(session: Session, job: JobRow, deps: Deps) -> None:
    analysis_id = job.key.removeprefix("analysis/")
    analysis = session.get(AnalysisRow, analysis_id)
    if analysis is None or analysis.status not in ("queued", "running"):
        return
    analysis.status = "running"
    analysis.error = None
    session.commit()

    try:
        app: AppRow | None = None
        previous_version: str | None = None
        if analysis.target_type == "app":
            app = session.get(AppRow, analysis.app_key) if analysis.app_key else None
            if app is None:
                raise ValueError(f"app not found: {analysis.app_key}")
            site = app.official_site or app.download_page
            if not site:
                site, _scored = discover(
                    {
                        "display_name": app.display_name,
                        "aliases": app.aliases,
                        "publisher_names": app.publisher_names,
                    },
                    deps.search,
                    set(app.official_hosts or []),
                    deps.threshold,
                )
                if not site:
                    analysis.status = "failed"
                    analysis.error = "no official site"
                    session.commit()
                    return
            crawler = deps.crawler
            hosts = list(app.official_hosts or [])
            previous_version = session.scalar(
                select(ReleaseRow.version)
                .where(ReleaseRow.key == app.key, ReleaseRow.published.is_(True))
                .order_by(ReleaseRow.id.desc())
                .limit(1)
            )
        elif analysis.target_type == "url":
            url = analysis.url
            if not url:
                raise ValueError("analysis has no url")
            host = urlsplit(url).hostname or ""
            deps.validate_url(url, [host])
            root = registrable_domain(host)
            site = url
            hosts = [root]
            crawler = StaticCrawler(
                [root],
                max_bytes=deps.quarantine_max_bytes,
                timeout=deps.quarantine_timeout_s,
            )
        else:
            raise ValueError(f"unknown target_type: {analysis.target_type}")

        candidate = extract_release(
            {
                "display_name": app.display_name if app else "",
                "key": app.key if app else f"analysis/{analysis.id}",
                "aliases": app.aliases if app else [],
            },
            site,
            crawler,
            deps.llm,
        )
        # Match adoption: the app's official hosts plus the candidate's source
        # registrable domain are used for the preview gate.
        source_host = urlsplit(candidate.source_url).hostname or ""
        source_domain = registrable_domain(source_host) if source_host else None
        if source_domain:
            hosts = sorted(set(hosts) | {source_domain})
        try:
            record_evidence(
                session,
                job.id,
                app.key if app else f"analysis/{analysis.id}",
                deps.evidence_dir,
                candidate.evidence,
            )
        except Exception as exc:  # noqa: BLE001 - evidence failure must not fail analysis
            logger.warning(
                "evidence.record_failed", error=str(exc), analysis_id=analysis.id
            )
        outcome = evaluate(
            candidate,
            previous_version,
            hosts,
            deps.required_hits,
            1,
            validate=deps.validate_url,
            head=deps.head_check,
            digest=deps.hash_check,
            max_hash_bytes=deps.hash_max_bytes,
            trust_hash=deps.trust_download_hash,
        )
        analysis.result = {
            "version": candidate.version,
            "release_date": candidate.release_date,
            "download_url": candidate.download_url,
            "arch": candidate.arch,
            "kind": candidate.kind,
            "size": candidate.size,
            "confidence": candidate.confidence,
            "sha256": candidate.sha256,
            "evidence_quote": candidate.evidence_quote,
            "source_url": candidate.source_url,
            "gate": {
                "publish": outcome.publish,
                "status": outcome.status,
                "reasons": outcome.reasons,
                "persist": outcome.persist,
                "download_type": outcome.download_type,
            },
            "app_key": app.key if app else None,
        }
        analysis.status = "parsed"
        logger.info("analysis.parsed", analysis_id=analysis.id)
        session.commit()
    except Exception as exc:
        analysis.error = str(exc)[:2000]
        analysis.status = "queued"
        session.commit()
        raise


def _record_result(
    session: Session, job: JobRow, result: dict, started: float
) -> None:
    payload = dict(job.payload or {})
    payload["result"] = result
    payload["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
    payload["finished_at"] = utcnow().isoformat()
    job.payload = payload
    session.commit()


def _probe_release(session: Session, app: AppRow, deps: Deps) -> dict:
    latest = session.scalar(
        select(ReleaseRow)
        .where(ReleaseRow.key == app.key)
        .order_by(ReleaseRow.id.desc())
        .limit(1)
    )
    download = (latest.download or {}) if latest is not None else {}
    url = download.get("url")
    if latest is None or not url:
        return {
            "outcome": "missing_url",
            "message": "这条应用还没有安装包下载链接，无法探测版本",
        }
    if deps.binary_probe is None:
        return {"outcome": "unsupported", "message": "当前 worker 未启用二进制探测"}
    try:
        meta = deps.binary_probe(
            url,
            app.official_hosts or [],
            max_bytes=deps.manual_probe_max_bytes,
        )
    except Exception as exc:  # noqa: BLE001 - surface the reason to the admin
        return {
            "outcome": "probe_failed",
            "message": f"探测失败：{exc}",
            "url": url,
        }
    if not meta.version:
        return {
            "outcome": "no_version",
            "message": "安装包里没有可识别的版本信息",
            "url": url,
            "kind": meta.kind,
        }

    previous = session.scalar(
        select(ReleaseRow)
        .where(ReleaseRow.key == app.key, ReleaseRow.published.is_(True))
        .order_by(ReleaseRow.id.desc())
        .limit(1)
    )
    from app.extract import Candidate

    candidate = Candidate(
        version=meta.version,
        release_date=None,
        download_url=url,
        arch=None,
        kind=meta.kind,
        size=meta.size,
        confidence=1.0,
        source_url=latest.source_url,
        evidence_quote=f"binary version {meta.version}",
        sha256=meta.sha256,
    )
    outcome = evaluate(
        candidate,
        previous.version if previous is not None else None,
        app.official_hosts or [],
        1,
        1,
        validate=deps.validate_url,
        head=deps.head_check,
        digest=deps.hash_check,
        max_hash_bytes=deps.hash_max_bytes,
        trust_hash=deps.trust_download_hash,
    )
    app.status = outcome.status
    if not outcome.persist:
        session.commit()
        return {
            "outcome": "gated",
            "message": "探测到版本，但门控拒绝写入版本记录",
            "version": meta.version,
            "reasons": outcome.reasons,
        }

    row = upsert_release(
        session,
        app.key,
        candidate,
        download_type=outcome.download_type,
        size=outcome.size,
        sha256=outcome.sha256,
    )
    row.published = outcome.publish
    app.last_run_at = utcnow()
    app.fail_streak = 0
    session.commit()
    result = {
        "outcome": "published" if outcome.publish else "persisted",
        "message": (
            f"手动探测出版本 {meta.version}"
            + ("，已发布" if outcome.publish else "，等待发布门控")
        ),
        "version": meta.version,
        "status": app.status,
        "published": outcome.publish,
        "download_type": outcome.download_type,
        "reasons": outcome.reasons,
    }
    if outcome.publish:
        version = publish_catalog(
            session, deps.signing_key, deps.key_id, deps.storage
        )
        result["catalog_version"] = version
    return result


def handle_job(session: Session, job: JobRow, deps: Deps) -> None:
    structlog.contextvars.bind_contextvars(job_id=job.id, app_key=job.key)
    started = time.monotonic()
    logger.info("job.start", job_id=job.id, job_type=job.type, app_key=job.key)
    try:
        if job.type in ("refresh_app", "discover_site", "extract_release"):
            app = session.get(AppRow, job.key)
            if app is None:
                result = {
                    "outcome": "missing_app",
                    "message": "目录里找不到这个应用，任务未执行",
                }
            else:
                result = _refresh_app(session, app, deps, job.id)
        elif job.type == "hash_release":
            app = session.get(AppRow, job.key)
            if app is not None:
                _backfill_hash(session, app, deps)
            result = {
                "outcome": "hash_updated",
                "message": "已为已发布版本补算安装包哈希",
            }
        elif job.type == "parse_site_request":
            request_id = job.key.removeprefix("site-request/")
            _parse_site_request(session, job.id, request_id, deps)
            request = session.get(SiteRequestRow, request_id)
            result = {
                "outcome": request.status if request is not None else "missing_request",
                "message": (
                    f"用户提交解析完成，状态：{request.status}"
                    if request is not None
                    else "找不到对应的用户提交"
                ),
                "request_id": request_id,
            }
        elif job.type == "analyze_site":
            _analyze_site(session, job, deps)
            analysis_id = job.key.removeprefix("analysis/")
            analysis = session.get(AnalysisRow, analysis_id)
            parsed = (analysis.result or {}) if analysis is not None else {}
            result = {
                "outcome": analysis.status if analysis is not None else "missing_analysis",
                "message": (
                    f"AI 分析完成，状态：{analysis.status}"
                    if analysis is not None
                    else "找不到对应的分析记录"
                ),
                "analysis_id": analysis_id,
                "version": parsed.get("version"),
                "gate": parsed.get("gate"),
            }
        elif job.type == "keyword_research":
            from app.keyword_research import run_keyword_research

            result = run_keyword_research(session, deps)
        elif job.type == "expire_stale":
            now = utcnow()
            cutoff = now - timedelta(days=7)
            rows = session.scalars(
                select(AppRow).where(
                    AppRow.status.in_(("active", "landing")),
                    AppRow.last_run_at < cutoff,
                )
            ).all()
            for row in rows:
                row.status = "stale"
                row.next_run_at = now + timedelta(days=7)
            session.commit()
            result = {
                "outcome": "expired",
                "message": f"已把 {len(rows)} 个长期未更新的应用标记为过期",
                "stale_marked": len(rows),
            }
        elif job.type == "probe_release":
            app = session.get(AppRow, job.key)
            result = (
                _probe_release(session, app, deps)
                if app is not None
                else {
                    "outcome": "missing_app",
                    "message": "目录里找不到这个应用",
                }
            )
        elif job.type == "publish":
            version = publish_catalog(session, deps.signing_key, deps.key_id, deps.storage)
            logger.info("catalog.published", catalog_version=version, app_key=job.key)
            result = {
                "outcome": "published",
                "message": f"目录已发布：{version}",
                "catalog_version": version,
            }
        else:
            raise ValueError(f"unknown job type: {job.type}")
    except RobotsDisallowed:
        logger.info("job.robots_disallowed", job_id=job.id)
        if job.type == "analyze_site":
            analysis = session.get(
                AnalysisRow, job.key.removeprefix("analysis/")
            )
            if analysis is not None:
                analysis.status = "failed"
                analysis.error = "robots disallowed"
                session.commit()
        _record_result(
            session,
            job,
            {
                "outcome": "robots_disallowed",
                "message": "目标站点 robots.txt 禁止抓取，任务跳过",
            },
            started,
        )
        complete(session, job.id)
        logger.info("job.complete", duration_ms=round((time.monotonic() - started) * 1000, 2))
    except Exception as exc:  # noqa: BLE001
        app = session.get(AppRow, job.key)
        if app is not None:
            app.fail_streak = (app.fail_streak or 0) + 1
            if app.fail_streak >= 5:
                app.status = "stale"
            session.commit()
        logger.warning("job.failed", error=str(exc), job_id=job.id)
        fail(session, job.id, str(exc))
        if job.type == "analyze_site" and job.attempts >= MAX_ATTEMPTS:
            analysis = session.get(
                AnalysisRow, job.key.removeprefix("analysis/")
            )
            if analysis is not None:
                analysis.status = "failed"
                session.commit()
    else:
        _record_result(session, job, result, started)
        complete(session, job.id)
        logger.info("job.complete", duration_ms=round((time.monotonic() - started) * 1000, 2))
    finally:
        structlog.contextvars.clear_contextvars()


def run_once(session: Session, deps: Deps, worker_id: str = "w1") -> bool:
    job = claim(session, worker_id)
    if job is None:
        return False
    handle_job(session, job, deps)
    return True
