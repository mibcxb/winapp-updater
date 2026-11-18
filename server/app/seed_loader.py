from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.models import AppRow, OverrideRow, utcnow


def load_seeds(session: Session, seed_dir: Path) -> int:
    count = 0
    for path in sorted(Path(seed_dir).glob("*.yaml")):
        for seed in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            site = seed.get("official_site")
            hosts = []
            if site:
                host = site.split("//", 1)[1].split("/", 1)[0]
                hosts = [registrable_domain(host)]
            row = session.get(AppRow, seed["key"])
            if row is None:
                row = AppRow(
                    key=seed["key"], display_name=seed["display_name"], next_run_at=utcnow()
                )
                session.add(row)
            row.display_name = seed["display_name"]
            row.aliases = seed.get("aliases", [])
            row.publisher_names = seed.get("publisher_names", [])
            row.product_names = seed.get("product_names", [])
            row.exe_names = seed.get("exe_names", [])
            if site:
                row.official_site = site
                row.official_hosts = hosts
            count += 1
    session.commit()
    return count


def apply_overrides(session: Session, override_dir: Path) -> int:
    count = 0
    for path in sorted(Path(override_dir).glob("*.yaml")):
        for item in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            row = session.get(OverrideRow, item["key"]) or OverrideRow(key=item["key"])
            row.patch = item.get("patch", {})
            row.note = item.get("note", "")
            row.updated_by = item.get("updated_by", "file")
            session.add(row)
            count += 1
    session.commit()
    return count
