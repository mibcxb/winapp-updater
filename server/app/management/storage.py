from __future__ import annotations

from pathlib import Path

from app.config import Settings


def _dir_stats(path: Path) -> dict[str, int]:
    total_bytes = 0
    files = 0
    try:
        if path.exists():
            for entry in path.rglob("*"):
                if not entry.is_file():
                    continue
                try:
                    total_bytes += entry.stat().st_size
                except OSError:
                    continue
                files += 1
    except OSError:
        pass
    return {"bytes": total_bytes, "files": files}


def storage_stats(settings: Settings) -> dict:
    root = Path(settings.storage_root)
    return {
        "releases": _dir_stats(root / "releases"),
        "current": _dir_stats(root / "current"),
        "evidence": _dir_stats(Path(settings.evidence_dir)),
    }
