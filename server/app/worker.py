from __future__ import annotations

import base64
import os
import time
import uuid

from nacl.signing import SigningKey

from app.config import Settings
from app.crawl import DomainRateLimiter, PlaywrightCrawler
from app.db import make_engine, session_factory
from app.llm import OpenAiCompatibleClient
from app.log import configure_logging
from app.pipeline import Deps, run_once
from app.publish import LocalStorage
from app.search import BingSearch, FakeSearch


def build_deps(settings: Settings) -> Deps:
    signing_key = (
        SigningKey(base64.b64decode(settings.signing_key_b64)) if settings.signing_key_b64 else None
    )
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
    while True:
        with factory() as session:
            if not run_once(session, deps, worker_id):
                time.sleep(3)


if __name__ == "__main__":
    main()
