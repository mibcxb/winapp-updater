from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parents[1]


def test_baseline_migration_creates_schema(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'migrate.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)

    command.upgrade(config, "head")

    tables = set(inspect(create_engine(url)).get_table_names())
    assert {
        "apps",
        "app_overrides",
        "releases",
        "jobs",
        "evidence",
        "publish_runs",
        "audit_log",
        "site_requests",
    } <= tables
