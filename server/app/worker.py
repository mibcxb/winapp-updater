from __future__ import annotations

import atexit
import base64
import os
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

import structlog
from nacl.signing import SigningKey

from app.binary_meta import probe_installer
from app.config import Settings
from app.crawl import DomainRateLimiter, PlaywrightCrawler, cleanup_playwright_temp
from app.db import make_engine, session_factory
from app.evidence import purge_evidence
from app.jobs import recover_stale_jobs
from app.llm import OpenAiCompatibleClient
from app.log import configure_logging
from app.pipeline import Deps, run_once
from app.publish import LocalStorage
from app.runtime_settings import get_runtime_version, load_effective_settings
from app.search import BraveSearch, DeepSeekSearch, FakeSearch, FallbackSearch
from app.urlguard import hash_download

WINDOW_S = 60.0
logger = structlog.get_logger("worker")


class JobRateLimiter:
    def __init__(self, max_per_window: int, clock=time.monotonic, sleep=time.sleep):
        if max_per_window < 1:
            raise ValueError("max_per_window must be >= 1")
        self.max_per_window = max_per_window
        self.clock = clock
        self.sleep = sleep
        self._claimed: deque[float] = deque()

    def acquire(self) -> None:
        while True:
            now = self.clock()
            while self._claimed and now - self._claimed[0] >= WINDOW_S:
                self._claimed.popleft()
            if len(self._claimed) < self.max_per_window:
                self._claimed.append(now)
                return
            wait = WINDOW_S - (now - self._claimed[0])
            if wait > 0:
                self.sleep(wait)


def build_deps(settings: Settings) -> Deps:
    if not settings.signing_key_b64:
        raise SystemExit("SIGNING_KEY_B64 is required")
    signing_key = SigningKey(base64.b64decode(settings.signing_key_b64))
    if settings.search_provider == "auto":
        providers = []
        if settings.llm_api_key:
            providers.append(DeepSeekSearch(settings.llm_api_key))
        if settings.search_api_key:
            providers.append(BraveSearch(settings.search_api_key))
        if not providers:
            # No search key configured yet. Keep the worker alive: keyword
            # research is gated separately on configuration, and crashing here
            # would take the whole queue down.
            logger.warning("search.auto_unconfigured")
            search = FakeSearch()
        else:
            search = FallbackSearch(providers)
    elif settings.search_provider == "deepseek":
        search = DeepSeekSearch(settings.llm_api_key)
    elif settings.search_provider == "brave":
        search = BraveSearch(settings.search_api_key)
    elif settings.search_provider == "fake":
        search = FakeSearch()
    else:
        raise SystemExit(f"unsupported SEARCH_PROVIDER: {settings.search_provider}")
    return Deps(
        search=search,
        crawler=PlaywrightCrawler(
            DomainRateLimiter(settings.domain_rate_limit_s), settings.evidence_dir
        ),
        llm=OpenAiCompatibleClient(
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_s,
        ),
        storage=LocalStorage(settings.storage_root),
        signing_key=signing_key,
        key_id=settings.signing_key_id,
        threshold=settings.discovery_threshold,
        required_hits=settings.consecutive_hits_required,
        hash_check=hash_download if settings.compute_download_hash else None,
        hash_max_bytes=settings.download_hash_max_bytes,
        trust_download_hash=settings.trust_download_hash and settings.compute_download_hash,
        binary_probe=probe_installer,
        probe_max_bytes=settings.binary_probe_max_bytes,
        manual_probe_max_bytes=settings.binary_probe_manual_max_bytes,
        evidence_dir=Path(settings.evidence_dir),
        quarantine_max_bytes=settings.quarantine_max_bytes,
        quarantine_timeout_s=settings.quarantine_timeout_s,
    )


def _reload_if_needed(
    session,
    env: Settings,
    deps: Deps,
    limiter: JobRateLimiter,
    version: int,
) -> tuple[Deps, JobRateLimiter, int]:
    current = get_runtime_version(session)
    if current == version:
        return deps, limiter, version
    try:
        settings = load_effective_settings(session, env)
        new_limiter = JobRateLimiter(settings.max_jobs_per_minute)
        new_deps = build_deps(settings)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - keep serving old config
        # Bad runtime values must not crash-loop the worker: log once and keep
        # the previous deps/limiter until the next settings version change.
        logger.error("runtime.reload_failed", error=str(exc), version=current)
        return deps, limiter, current
    close = getattr(deps.crawler, "close", None)
    if callable(close):
        close()
    return new_deps, new_limiter, current


def _initial_state(session, env: Settings) -> tuple[Deps, JobRateLimiter, int]:
    effective = load_effective_settings(session, env)
    deps = build_deps(effective)
    limiter = JobRateLimiter(effective.max_jobs_per_minute)
    version = get_runtime_version(session)
    return deps, limiter, version


def main() -> None:
    configure_logging()
    settings = Settings.from_env()
    removed_temp = cleanup_playwright_temp()
    if removed_temp:
        logger.info("playwright.temp_cleaned", removed=removed_temp)
    engine = make_engine(settings.database_url)
    factory = session_factory(engine)
    with factory() as session:
        recovered = recover_stale_jobs(session)
        if recovered:
            logger.info("jobs.recovered_stale", count=recovered)
        deps, limiter, runtime_version = _initial_state(session, settings)
    atexit.register(deps.crawler.close)
    worker_id = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"
    # In-process threading is intentionally not used: PlaywrightCrawler, DomainRateLimiter
    # and SQLAlchemy sessions are not thread-safe. WORKER_CONCURRENCY is handled by
    # running more worker containers (horizontal scaling).
    processed = 0
    while True:
        with factory() as session:
            deps, limiter, runtime_version = _reload_if_needed(
                session, settings, deps, limiter, runtime_version
            )
            limiter.acquire()
            if run_once(session, deps, worker_id):
                processed += 1
                if processed % 20 == 0:
                    effective = load_effective_settings(session, settings)
                    removed = purge_evidence(
                        session,
                        deps.evidence_dir,
                        datetime.now(UTC),
                        effective.evidence_retention_days,
                    )
                    logger.info("evidence.purged", removed=removed)
                    removed_temp = cleanup_playwright_temp(
                        min_age_seconds=600,
                        include_profiles=False,
                    )
                    if removed_temp:
                        logger.info("playwright.temp_cleaned", removed=removed_temp)
                    recovered = recover_stale_jobs(session)
                    if recovered:
                        logger.info("jobs.recovered_stale", count=recovered)
            else:
                time.sleep(3)


if __name__ == "__main__":
    main()
