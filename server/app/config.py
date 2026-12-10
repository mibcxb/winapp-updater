from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout_s: float
    search_provider: str
    search_api_key: str
    signing_key_id: str
    signing_key_b64: str
    signing_key_path: str
    storage_backend: str
    storage_root: str
    public_base_url: str
    admin_token: str
    management_ui_password_hash: str
    session_secret: str
    config_secret: str
    evidence_dir: str
    evidence_retention_days: int
    discovery_threshold: float
    consecutive_hits_required: int
    worker_concurrency: int
    max_jobs_per_minute: int
    domain_rate_limit_s: float
    compute_download_hash: bool
    download_hash_max_bytes: int
    binary_probe_max_bytes: int
    binary_probe_manual_max_bytes: int
    trust_download_hash: bool
    site_request_rate_limit: int
    site_request_max_pending: int
    quarantine_max_bytes: int
    quarantine_timeout_s: float
    keyword_research_enabled: bool
    keyword_research_hour: int
    keyword_research_max_keywords: int
    keyword_research_queries_per_keyword: int
    keyword_research_cooldown_days: int
    keyword_retention_days: int
    keyword_report_rate_limit: int
    keyword_report_daily_limit: int

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.getenv("DATABASE_URL", "sqlite+pysqlite:///./dev.db"),
            llm_base_url=os.getenv("LLM_BASE_URL", ""),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_model=os.getenv("LLM_MODEL", ""),
            llm_timeout_s=float(os.getenv("LLM_TIMEOUT_S", "60")),
            search_provider=os.getenv("SEARCH_PROVIDER", "fake"),
            search_api_key=os.getenv("SEARCH_API_KEY", ""),
            signing_key_id=os.getenv("SIGNING_KEY_ID", "dev"),
            signing_key_b64=os.getenv("SIGNING_KEY_B64", ""),
            signing_key_path=os.getenv("SIGNING_KEY_PATH", ""),
            storage_backend=os.getenv("STORAGE_BACKEND", "local"),
            storage_root=os.getenv("STORAGE_ROOT", "./build/public"),
            public_base_url=os.getenv("PUBLIC_BASE_URL", ""),
            admin_token=os.getenv("ADMIN_TOKEN", ""),
            management_ui_password_hash=os.getenv("MANAGEMENT_UI_PASSWORD_HASH", ""),
            session_secret=os.getenv("SESSION_SECRET", ""),
            config_secret=os.getenv("CONFIG_SECRET", ""),
            evidence_dir=os.getenv("EVIDENCE_DIR", "./evidence"),
            evidence_retention_days=int(os.getenv("EVIDENCE_RETENTION_DAYS", "30")),
            discovery_threshold=float(os.getenv("DISCOVERY_THRESHOLD", "0.60")),
            consecutive_hits_required=int(os.getenv("CONSECUTIVE_HITS_REQUIRED", "2")),
            worker_concurrency=int(os.getenv("WORKER_CONCURRENCY", "8")),
            max_jobs_per_minute=int(os.getenv("MAX_JOBS_PER_MINUTE", "60")),
            domain_rate_limit_s=float(os.getenv("DOMAIN_RATE_LIMIT_S", "2")),
            compute_download_hash=os.getenv("COMPUTE_DOWNLOAD_HASH", "true").lower()
            not in ("0", "false", "no"),
            download_hash_max_bytes=int(
                os.getenv("DOWNLOAD_HASH_MAX_BYTES", str(200 * 1024 * 1024))
            ),
            binary_probe_max_bytes=int(
                os.getenv("BINARY_PROBE_MAX_BYTES", str(500 * 1024 * 1024))
            ),
            binary_probe_manual_max_bytes=int(
                os.getenv("BINARY_PROBE_MANUAL_MAX_BYTES", str(2 * 1024 * 1024 * 1024))
            ),
            trust_download_hash=os.getenv("TRUST_DOWNLOAD_HASH", "true").lower()
            not in ("0", "false", "no"),
            site_request_rate_limit=int(os.getenv("SITE_REQUEST_RATE_LIMIT", "5")),
            site_request_max_pending=int(os.getenv("SITE_REQUEST_MAX_PENDING", "100")),
            quarantine_max_bytes=int(os.getenv("QUARANTINE_MAX_BYTES", str(2 * 1024 * 1024))),
            quarantine_timeout_s=float(os.getenv("QUARANTINE_TIMEOUT_S", "10")),
            keyword_research_enabled=os.getenv("KEYWORD_RESEARCH_ENABLED", "true").lower()
            not in ("0", "false", "no"),
            keyword_research_hour=int(os.getenv("KEYWORD_RESEARCH_HOUR", "3")),
            keyword_research_max_keywords=int(
                os.getenv("KEYWORD_RESEARCH_MAX_KEYWORDS", "50")
            ),
            keyword_research_queries_per_keyword=int(
                os.getenv("KEYWORD_RESEARCH_QUERIES_PER_KEYWORD", "2")
            ),
            keyword_research_cooldown_days=int(
                os.getenv("KEYWORD_RESEARCH_COOLDOWN_DAYS", "30")
            ),
            keyword_retention_days=int(os.getenv("KEYWORD_RETENTION_DAYS", "180")),
            keyword_report_rate_limit=int(os.getenv("KEYWORD_REPORT_RATE_LIMIT", "20")),
            keyword_report_daily_limit=int(os.getenv("KEYWORD_REPORT_DAILY_LIMIT", "100")),
        )
