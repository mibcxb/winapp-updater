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
        "PUBLIC_BASE_URL",
    ):
        assert key in api_env
    assert api_env["STORAGE_ROOT"] == "/srv/build/public"
    assert "dev-token" not in api_env["ADMIN_TOKEN"]
    assert api_env["ADMIN_TOKEN"].startswith("${ADMIN_TOKEN:?")
    assert any(
        "../build/public:/srv/build/public" in volume for volume in services["api"]["volumes"]
    )

    for key in ("MANAGEMENT_UI_PASSWORD_HASH", "SESSION_SECRET", "CONFIG_SECRET"):
        assert key in api_env
    worker_env = services["worker"]["environment"]
    assert "CONFIG_SECRET" in worker_env

    dockerfile = (ROOT / "server" / "Dockerfile").read_text(encoding="utf-8")
    assert "alembic.ini" in dockerfile
    assert "server/migrations" in dockerfile
    assert "FROM node:22-slim AS management" in dockerfile
    assert "management_dist" in dockerfile
    assert dockerfile.index("AS management") < dockerfile.index("AS base")
