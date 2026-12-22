from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_compose_is_valid_and_wires_init_and_runtime_services():
    compose = yaml.safe_load((ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]

    init = services["init"]
    command = " ".join(init["command"])
    assert "alembic" in command
    assert "upgrade" in command
    assert "head" in command
    assert init["depends_on"]["db"]["condition"] == "service_healthy"

    for name in ("api", "worker", "scheduler"):
        service = services[name]
        assert service["depends_on"]["init"]["condition"] == "service_completed_successfully"
        assert service["depends_on"]["db"]["condition"] == "service_healthy"
        assert service["restart"] == "unless-stopped"

    assert services["worker"]["shm_size"] == "1gb"

    api_env = services["api"]["environment"]
    for key in (
        "ADMIN_TOKEN",
        "SIGNING_KEY_B64",
        "SIGNING_KEY_ID",
        "STORAGE_ROOT",
        "EVIDENCE_DIR",
        "PUBLIC_BASE_URL",
    ):
        assert key in api_env
    assert api_env["STORAGE_ROOT"] == "/srv/build/public"
    assert api_env["EVIDENCE_DIR"] == "/data/evidence"
    assert "dev-token" not in api_env["ADMIN_TOKEN"]
    assert api_env["ADMIN_TOKEN"].startswith("${ADMIN_TOKEN:?")
    assert any(
        "../build/public:/srv/build/public" in volume for volume in services["api"]["volumes"]
    )
    assert any(
        "../build/evidence:/data/evidence" in volume for volume in services["api"]["volumes"]
    )

    for key in ("MANAGEMENT_UI_PASSWORD_HASH", "SESSION_SECRET", "CONFIG_SECRET"):
        assert key in api_env
    for key in ("SITE_REQUEST_RATE_LIMIT", "SITE_REQUEST_MAX_PENDING"):
        assert key in api_env
    worker_env = services["worker"]["environment"]
    assert "CONFIG_SECRET" in worker_env
    scheduler_env = services["scheduler"]["environment"]
    assert scheduler_env["TZ"] == "Asia/Shanghai"
    for key in (
        "KEYWORD_RESEARCH_ENABLED",
        "KEYWORD_RESEARCH_HOUR",
        "KEYWORD_RESEARCH_MAX_KEYWORDS",
        "KEYWORD_RESEARCH_QUERIES_PER_KEYWORD",
        "KEYWORD_RESEARCH_COOLDOWN_DAYS",
        "KEYWORD_RETENTION_DAYS",
        "KEYWORD_REPORT_RATE_LIMIT",
        "KEYWORD_REPORT_DAILY_LIMIT",
    ):
        assert key in scheduler_env, key

    # Every runtime setting the API seeds into runtime_settings must be present
    # in both processes with the same value; otherwise the first console save
    # would overwrite worker-configured LLM/Search/gate values with empties.
    runtime_keys = (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LLM_TIMEOUT_S",
        "SEARCH_PROVIDER",
        "SEARCH_API_KEY",
        "DISCOVERY_THRESHOLD",
        "CONSECUTIVE_HITS_REQUIRED",
        "MAX_JOBS_PER_MINUTE",
        "DOMAIN_RATE_LIMIT_S",
        "COMPUTE_DOWNLOAD_HASH",
        "DOWNLOAD_HASH_MAX_BYTES",
        "TRUST_DOWNLOAD_HASH",
        "EVIDENCE_RETENTION_DAYS",
        "QUARANTINE_MAX_BYTES",
        "QUARANTINE_TIMEOUT_S",
        "KEYWORD_RESEARCH_ENABLED",
        "KEYWORD_RESEARCH_HOUR",
        "KEYWORD_RESEARCH_MAX_KEYWORDS",
        "KEYWORD_RESEARCH_QUERIES_PER_KEYWORD",
        "KEYWORD_RESEARCH_COOLDOWN_DAYS",
        "KEYWORD_RETENTION_DAYS",
        "KEYWORD_REPORT_RATE_LIMIT",
        "KEYWORD_REPORT_DAILY_LIMIT",
    )
    for key in runtime_keys:
        assert key in api_env, key
        assert key in worker_env, key
        assert api_env[key] == worker_env[key], key

    env_example = (ROOT / "deploy" / ".env.example").read_text(encoding="utf-8")
    for key in runtime_keys:
        if key in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
            continue
        assert f"{key}=" in env_example, key

    dockerfile = (ROOT / "server" / "Dockerfile").read_text(encoding="utf-8")
    assert "alembic.ini" in dockerfile
    assert "server/migrations" in dockerfile
    assert "FROM node:22-slim AS management" in dockerfile
    assert "management_dist" in dockerfile
    assert dockerfile.index("AS management") < dockerfile.index("AS base")


def test_remote_deploy_prunes_dangling_images():
    script = (ROOT / "deploy" / "remote_deploy.sh").read_text(encoding="utf-8")
    assert "docker image prune -f" in script
    assert "docker builder prune -f" in script
