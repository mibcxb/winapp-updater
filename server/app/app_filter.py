from __future__ import annotations

import fnmatch
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import FilterListRow

MAX_ITEMS = 500
MAX_LENGTH = 500

DEFAULT_FILTER: dict[str, Any] = {
    "path_prefixes": [
        "c:\\windows\\",
        "c:\\program files\\windowsapps\\",
        "c:\\program files (x86)\\microsoft\\edge\\application\\",
        "c:\\program files\\microsoft\\edge\\application\\",
        "c:\\program files\\internet explorer\\",
    ],
    "exe_names": [
        "explorer.exe",
        "notepad.exe",
        "calc.exe",
        "mspaint.exe",
        "msedge.exe",
        "iexplore.exe",
        "systemsettings.exe",
        "applicationframehost.exe",
    ],
    "name_patterns": ["Windows *"],
}


class FilterListError(ValueError):
    pass


def _clean_list(value: object, *, lower: bool) -> list[str]:
    if not isinstance(value, list):
        raise FilterListError("filter entries must be lists")
    if len(value) > MAX_ITEMS:
        raise FilterListError(f"at most {MAX_ITEMS} entries per list")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise FilterListError("filter entries must be strings")
        text = item.strip()
        if not text:
            continue
        if len(text) > MAX_LENGTH:
            raise FilterListError("filter entry is too long")
        if "\x00" in text:
            raise FilterListError("filter entry contains a null byte")
        if lower:
            text = text.lower()
        if text not in seen:
            seen.add(text)
            cleaned.append(text)
    return cleaned


def validate_filter(data: object) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise FilterListError("filter must be a JSON object")
    unknown = set(data) - {"path_prefixes", "exe_names", "name_patterns"}
    if unknown:
        raise FilterListError(f"unknown filter fields: {', '.join(sorted(unknown))}")
    return {
        "path_prefixes": _clean_list(data.get("path_prefixes", []), lower=True),
        "exe_names": _clean_list(data.get("exe_names", []), lower=True),
        "name_patterns": _clean_list(data.get("name_patterns", []), lower=False),
    }


def _row(session: Session) -> FilterListRow | None:
    return session.get(FilterListRow, 1)


def load_filter(session: Session) -> dict[str, Any]:
    row = _row(session)
    if row is None or not isinstance(row.data, dict):
        return {**DEFAULT_FILTER, "version": 0, "updated_at": None}
    return {
        **validate_filter(row.data),
        "version": row.version,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def save_filter(
    session: Session, data: object, *, updated_by: str
) -> FilterListRow:
    cleaned = validate_filter(data)
    row = _row(session)
    if row is None:
        row = FilterListRow(id=1, data=cleaned, version=0, updated_by=updated_by)
        session.add(row)
    row.data = cleaned
    row.version = (row.version or 0) + 1
    row.updated_by = updated_by
    row.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(row)
    return row


def name_is_filtered(display_name: str, data: dict[str, Any]) -> bool:
    value = display_name.strip().lower()
    for pattern in data.get("name_patterns") or []:
        if fnmatch.fnmatchcase(value, pattern.lower()):
            return True
    return False
