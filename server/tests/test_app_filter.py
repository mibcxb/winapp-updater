import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.app_filter import (
    FilterListError,
    load_filter,
    name_is_filtered,
    save_filter,
    validate_filter,
)
from app.db import init_db


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return Session(engine)


def test_default_filter_contains_edge_and_windows_paths():
    session = make_session()
    data = load_filter(session)
    assert "c:\\windows\\" in data["path_prefixes"]
    assert "c:\\program files\\windowsapps\\" in data["path_prefixes"]
    assert "msedge.exe" in data["exe_names"]
    assert data["version"] == 0


def test_validate_filter_lowercases_paths_and_rejects_unknown_fields():
    cleaned = validate_filter(
        {
            "path_prefixes": ["C:\\Windows\\"],
            "exe_names": ["NOTEPAD.EXE"],
            "name_patterns": ["Windows *"],
        }
    )
    assert cleaned["path_prefixes"] == ["c:\\windows\\"]
    assert cleaned["exe_names"] == ["notepad.exe"]
    with pytest.raises(FilterListError):
        validate_filter({"path_prefixes": [], "evil": []})


def test_save_filter_increments_version():
    session = make_session()
    row = save_filter(
        session,
        {"path_prefixes": ["c:\\windows\\"], "exe_names": [], "name_patterns": []},
        updated_by="test",
    )
    assert row.version == 1
    assert load_filter(session)["version"] == 1


def test_name_is_filtered_uses_patterns():
    data = {"name_patterns": ["Windows *"]}
    assert name_is_filtered("Windows 照片", data) is True
    assert name_is_filtered("Calculator", data) is False
