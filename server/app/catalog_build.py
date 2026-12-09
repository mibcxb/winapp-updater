from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import tldextract
import yaml
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from nacl.signing import SigningKey

from app.sign import sign_document

SCHEMA_DIR = Path(
    os.environ.get("SCHEMA_DIR") or (Path(__file__).resolve().parents[2] / "shared" / "schema")
)
ALLOWED_ARCHES = {"x64", "x86", "arm64", "any"}
ALLOWED_KINDS = {"exe", "msi"}
SEED_FIELDS = {
    "key",
    "display_name",
    "aliases",
    "publisher_names",
    "product_names",
    "exe_names",
    "official_site",
    "official_hosts",
    "download_page",
    "download_url",
    "version",
    "release_date",
    "arch",
    "kind",
    "size",
    "sha256",
    "updated_at",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=(), include_psl_private_domains=True)


def is_registrable_host(host: str) -> bool:
    host = host.lower().strip(".")
    ext = _EXTRACTOR(host)
    return bool(ext.domain and ext.suffix and ext.top_domain_under_public_suffix)


def registrable_domain(host: str) -> str:
    host = host.lower().strip(".")
    try:
        domain = _EXTRACTOR(host).top_domain_under_public_suffix
    except (AttributeError, TypeError, ValueError):
        domain = ""
    if domain:
        return domain
    labels = host.split(".")
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def shard_filename(key: str) -> str:
    return f"shard-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:2]}.json"


def _url_host(url: str) -> str | None:
    return urlsplit(url).hostname


def _validate_https_url(value: object, field: str, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{where}: {field} must be an https URL")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError(f"{where}: {field} must be an https URL with a host: {value!r}")
    return value


def _coerce_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _validate_seed(seed: dict, where: str) -> None:
    unknown = set(seed) - SEED_FIELDS
    if unknown:
        raise ValueError(f"{where}: unknown seed keys: {', '.join(sorted(unknown))}")
    for field in ("key", "display_name", "publisher_names", "product_names", "official_site"):
        if field not in seed:
            raise ValueError(f"{where}: missing required field {field!r}")

    if not isinstance(seed["key"], str) or not seed["key"]:
        raise ValueError(f"{where}: key must be a non-empty string")
    if not isinstance(seed["display_name"], str) or not seed["display_name"]:
        raise ValueError(f"{where}: display_name must be a non-empty string")
    for field in ("publisher_names", "product_names"):
        value = seed[field]
        if (
            not isinstance(value, list)
            or not value
            or not all(isinstance(item, str) and item for item in value)
        ):
            raise ValueError(f"{where}: {field} must be a non-empty list of strings")
    for field in ("aliases", "exe_names", "official_hosts"):
        value = seed.get(field)
        if value is not None and (
            not isinstance(value, list) or not all(isinstance(item, str) for item in value)
        ):
            raise ValueError(f"{where}: {field} must be a list of strings")

    _validate_https_url(seed["official_site"], "official_site", where)
    if "download_page" in seed:
        _validate_https_url(seed["download_page"], "download_page", where)
    if "download_url" in seed:
        _validate_https_url(seed["download_url"], "download_url", where)

    for field in ("version", "release_date"):
        if field in seed:
            seed[field] = _coerce_str(seed[field])

    if "size" in seed:
        size = seed["size"]
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"{where}: size must be an integer > 0")
    if "sha256" in seed:
        digest = seed["sha256"]
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest.lower()):
            raise ValueError(f"{where}: sha256 must be 64 hex characters")
        seed["sha256"] = digest.lower()
    if "kind" in seed and seed["kind"] not in ALLOWED_KINDS:
        raise ValueError(f"{where}: kind must be one of {sorted(ALLOWED_KINDS)}")
    if "arch" in seed and seed["arch"] not in ALLOWED_ARCHES:
        raise ValueError(f"{where}: arch must be one of {sorted(ALLOWED_ARCHES)}")


def load_seed_entries(seed_dir: Path) -> list[dict]:
    seed_dir = Path(seed_dir)
    paths = sorted(seed_dir.glob("*.yaml"))
    if not paths:
        raise ValueError(f"no seed files found in {seed_dir}")

    entries: list[dict] = []
    seen: dict[str, str] = {}
    for path in paths:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if raw is None:
            continue
        if not isinstance(raw, list):
            raise ValueError(f"{path.name}: expected a list of seeds")  # noqa: TRY004
        for index, seed in enumerate(raw):
            if not isinstance(seed, dict):
                raise ValueError(  # noqa: TRY004
                    f"{path.name}[{index}]: seed must be a mapping"
                )
            where = f"{path.name}[{index}]"
            key = seed.get("key")
            if isinstance(key, str) and key:
                where = f"{path.name}:{key}"
            _validate_seed(seed, where)
            if key in seen:
                raise ValueError(f"duplicate seed key {key!r} in {path.name} and {seen[key]}")
            seen[key] = path.name
            seed.setdefault("updated_at", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
            entries.append(seed)

    if not entries:
        raise ValueError(f"no seed entries found in {seed_dir}")
    return entries


def _kind_from_url(url: str) -> str | None:
    suffix = Path(urlsplit(url).path).suffix.lower().lstrip(".")
    return suffix if suffix in ALLOWED_KINDS else None


def normalize_entry(seed: dict) -> dict:
    site = seed["official_site"].rstrip("/") + "/"
    download_page = seed.get("download_page", site)
    download_url = seed.get("download_url")
    where = seed.get("key", "<seed>")
    if download_url is not None:
        download_url = _validate_https_url(download_url, "download_url", where)

    kind = seed.get("kind")
    if download_url:
        if kind is None:
            kind = _kind_from_url(download_url)
        if kind is None:
            raise ValueError(f"{where}: direct download needs kind exe or msi")

    hosts = {
        registrable_domain(host)
        for host in (_url_host(site), _url_host(download_page), _url_host(download_url))
        if host
    }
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
        "download_page": download_page,
        "latest": {
            "version": seed.get("version"),
            "release_date": seed.get("release_date"),
            "confidence": 1.0 if seed.get("version") else 0.0,
            "source_url": site,
            "verified_at": seed["updated_at"],
            "consecutive_hits": 2 if seed.get("version") else 0,
        },
        "download": {
            "type": "direct" if download_url else "landing",
            "url": download_url,
            "arch": seed.get("arch"),
            "kind": kind,
            "size": seed.get("size"),
            "sha256": seed.get("sha256"),
            "signature_required": True,
            "install_args": None,
        },
        "allowed_hosts": sorted(hosts),
        "fallback_url": site,
        "status": "active" if download_url else "landing",
        "updated_at": seed["updated_at"],
    }
    if kind is None:
        entry["download"].pop("kind")
    return entry


def _load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


def validate_catalog_files(files: dict[str, bytes]) -> None:
    index_schema = _load_schema("catalog-index.schema.json")
    shard_schema = _load_schema("catalog-shard.schema.json")
    checker = FormatChecker()
    for name, data in files.items():
        schema = index_schema if name == "index.json" else shard_schema
        Draft202012Validator(schema, format_checker=checker).validate(json.loads(data))


_APP_VALIDATOR: Draft202012Validator | None = None


def _app_validator() -> Draft202012Validator:
    global _APP_VALIDATOR
    if _APP_VALIDATOR is None:
        shard_schema = _load_schema("catalog-shard.schema.json")
        _APP_VALIDATOR = Draft202012Validator(
            {"$ref": "#/$defs/app", "$defs": shard_schema["$defs"]},
            format_checker=FormatChecker(),
        )
    return _APP_VALIDATOR


def entry_is_valid(entry: dict) -> bool:
    try:
        _app_validator().validate(entry)
    except ValidationError:
        return False
    return True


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
        files[name] = json.dumps(
            signed, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")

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
        allow_nan=False,
    ).encode("utf-8")
    validate_catalog_files(files)
    return files
