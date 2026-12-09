from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import yaml
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.models import AppRow, OverrideRow, utcnow


def _site_host(seed: dict, path: Path, site: object) -> str:
    parsed = urlsplit(site) if isinstance(site, str) else None
    if parsed is None or parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError(
            f"invalid official_site for seed {seed.get('key')!r} in {path.name}: {site!r}; "
            "expected an https URL with a hostname"
        )
    return parsed.hostname


def load_seeds(session: Session, seed_dir: Path) -> int:
    count = 0
    for path in sorted(Path(seed_dir).glob("*.yaml")):
        for seed in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            site_provided = "official_site" in seed
            site = seed.get("official_site")
            host = _site_host(seed, path, site) if site_provided and site else None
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
            if site_provided:
                if site:
                    row.official_site = site
                    hosts = [registrable_domain(host)]
                    for extra in seed.get("official_hosts", []) or []:
                        if isinstance(extra, str) and extra.strip():
                            hosts.append(registrable_domain(extra.strip().lower()))
                    row.official_hosts = sorted(set(hosts))
                else:
                    row.official_site = None
                    row.official_hosts = []
            if "download_page" in seed:
                row.download_page = seed.get("download_page") or site
            elif site_provided and not site:
                row.download_page = None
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
