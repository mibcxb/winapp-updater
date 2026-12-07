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


def test_site_requests_migration_upgrades_from_previous_revision(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'upgrade.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)

    command.upgrade(config, "20261119_0001")
    assert "site_requests" not in set(inspect(engine).get_table_names())

    command.upgrade(config, "head")
    assert "site_requests" in set(inspect(engine).get_table_names())

    command.downgrade(config, "20261119_0001")
    assert "site_requests" not in set(inspect(engine).get_table_names())


def test_management_console_migration_creates_tables(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'management.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)

    command.upgrade(config, "20261120_0002")
    assert not {"runtime_settings", "analysis_runs"} & set(inspect(engine).get_table_names())

    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert {"runtime_settings", "analysis_runs"} <= tables
    indexes = {idx["name"] for idx in inspect(engine).get_indexes("analysis_runs")}
    assert "ix_analysis_runs_created_at" in indexes

    command.downgrade(config, "20261120_0002")
    assert not {"runtime_settings", "analysis_runs"} & set(inspect(engine).get_table_names())


def test_keyword_research_migration_creates_tables(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'keyword.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)
    keyword_tables = {"keyword_searches", "keyword_research_runs", "keyword_research"}

    command.upgrade(config, "20261204_0003")
    assert not keyword_tables & set(inspect(engine).get_table_names())

    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert keyword_tables <= tables
    indexes = {idx["name"] for idx in inspect(engine).get_indexes("keyword_searches")}
    assert "ix_keyword_searches_normalized" in indexes
    assert "ix_keyword_searches_last_seen_at" in indexes
    run_indexes = {idx["name"] for idx in inspect(engine).get_indexes("keyword_research_runs")}
    assert "ix_keyword_research_runs_run_date" in run_indexes

    command.downgrade(config, "20261204_0003")
    assert not keyword_tables & set(inspect(engine).get_table_names())
