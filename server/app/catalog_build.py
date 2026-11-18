from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from nacl.signing import SigningKey

from app.sign import sign_document

MULTI_LABEL_TLDS = {"co.uk", "com.cn", "co.jp", "com.au", "com.hk", "com.tw", "org.uk"}


def registrable_domain(host: str) -> str:
    host = host.lower().strip(".")
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    last_two = ".".join(labels[-2:])
    if last_two in MULTI_LABEL_TLDS and len(labels) >= 3:
        return ".".join(labels[-3:])
    return last_two


def shard_filename(key: str) -> str:
    return f"shard-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:2]}.json"


def normalize_entry(seed: dict) -> dict:
    site = seed["official_site"].rstrip("/") + "/"
    host = site.split("//", 1)[1].split("/", 1)[0]
    entry = {
        "key": seed["key"],
        "display_name": seed["display_name"],
        "aliases": seed.get("aliases", []),
        "match": {
            "publisher_names": seed["publisher_names"],
            "product_names": seed["product_names"],
            "exe_names": seed.get("exe_names", []),
        },
        "official_site": site,
        "download_page": seed.get("download_page", site),
        "latest": {
            "version": seed.get("version"),
            "release_date": seed.get("release_date"),
            "confidence": 1.0 if seed.get("version") else 0.0,
            "source_url": site,
            "verified_at": seed["updated_at"],
            "consecutive_hits": 2 if seed.get("version") else 0,
        },
        "download": {
            "type": "direct" if seed.get("download_url") else "landing",
            "url": seed.get("download_url"),
            "arch": seed.get("arch"),
            "kind": seed.get("kind"),
            "size": seed.get("size"),
            "sha256": seed.get("sha256"),
            "signature_required": True,
            "install_args": None,
        },
        "allowed_hosts": [registrable_domain(host)],
        "fallback_url": site,
        "status": "active" if seed.get("download_url") else "landing",
        "updated_at": seed["updated_at"],
    }
    if entry["download"]["kind"] is None:
        entry["download"].pop("kind")
    return entry


def build_catalog_files(
    entries: list[dict],
    signing_key: SigningKey,
    key_id: str,
    generated_at: datetime | None = None,
) -> dict[str, bytes]:
    generated_at = generated_at or datetime.now(UTC)
    generated_iso = generated_at.strftime("%Y-%m-%dT%H:%M:%SZ")

    shards: dict[str, list[dict]] = {}
    for entry in sorted(entries, key=lambda e: e["key"]):
        shards.setdefault(shard_filename(entry["key"]), []).append(entry)

    files: dict[str, bytes] = {}
    for name, apps in shards.items():
        payload = {
            "schema_version": 1,
            "generated_at": generated_iso,
            "apps": apps,
        }
        signed = sign_document(payload, signing_key, key_id)
        files[name] = json.dumps(signed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    index_payload = {
        "schema_version": 1,
        "generated_at": generated_iso,
        "sharding": {"algo": "sha256_prefix2", "count": 256},
        "stats": {
            "apps": len(entries),
            "updatable": sum(1 for e in entries if e["download"]["type"] == "direct"),
        },
        "shards": sorted(shards.keys()),
    }
    files["index.json"] = json.dumps(
        sign_document(index_payload, signing_key, key_id),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return files
