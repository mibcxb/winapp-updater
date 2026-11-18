from __future__ import annotations

import base64
import os
import time
import uuid
from collections import deque

from nacl.signing import SigningKey

from app.config import Settings
from app.crawl import DomainRateLimiter, PlaywrightCrawler
from app.db import make_engine, session_factory
from app.llm import OpenAiCompatibleClient
from app.log import configure_logging
from app.pipeline import Deps, run_once
from app.publish import LocalStorage
from app.search import BingSearch, FakeSearch

WINDOW_S = 60.0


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
    if settings.search_provider == "bing":
        search = BingSearch(settings.search_api_key)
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
    )


def main() -> None:
    configure_logging()
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    factory = session_factory(engine)
    deps = build_deps(settings)
    worker_id = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"
    limiter = JobRateLimiter(settings.max_jobs_per_minute)
    # In-process threading is intentionally not used: PlaywrightCrawler, DomainRateLimiter
    # and SQLAlchemy sessions are not thread-safe. WORKER_CONCURRENCY is handled by
    # running more worker containers (horizontal scaling).
    while True:
        with factory() as session:
            limiter.acquire()
            if not run_once(session, deps, worker_id):
                time.sleep(3)


if __name__ == "__main__":
    main()
