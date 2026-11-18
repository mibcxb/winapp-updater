import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from app.catalog_build import build_catalog_files, registrable_domain, shard_filename
from app.sign import derive_test_key, verify_document

ROOT = Path(__file__).resolve().parents[2]


def _entry(key: str, name: str, site: str) -> dict:
    host = site.split("//", 1)[1].split("/", 1)[0]
    return {
        "key": key,
        "display_name": name,
        "aliases": [],
        "match": {"publisher_names": ["Test Inc."], "product_names": [name]},
        "official_site": site,
        "download_page": site,
        "latest": {
            "version": "1.0.0",
            "confidence": 0.9,
            "source_url": site,
            "verified_at": "2026-11-18T06:00:00Z",
            "consecutive_hits": 2,
        },
        "download": {"type": "landing", "signature_required": True},
        "allowed_hosts": [registrable_domain(host)],
        "fallback_url": site,
        "status": "landing",
        "updated_at": "2026-11-18T06:00:00Z",
    }


def test_registrable_domain():
    assert registrable_domain("dl.google.com") == "google.com"
    assert registrable_domain("www.qq.com") == "qq.com"
    assert registrable_domain("foo.co.uk") == "foo.co.uk"
    assert registrable_domain("a.b.co.uk") == "b.co.uk"


def test_shard_filename_is_sha256_prefix():
    expected = "shard-" + hashlib.sha256(b"google/chrome").hexdigest()[:2] + ".json"
    assert shard_filename("google/chrome") == expected


def test_build_catalog_signs_index_and_shards():
    entries = [_entry("google/chrome", "Google Chrome", "https://www.google.com/chrome/")]
    key = derive_test_key()
    files = build_catalog_files(
        entries, key, "test-2026-11", datetime(2026, 11, 18, 8, 0, tzinfo=UTC)
    )
    assert "index.json" in files
    index = json.loads(files["index.json"])
    assert index["stats"] == {"apps": 1, "updatable": 0}
    assert index["shards"] == [shard_filename("google/chrome")]
    assert verify_document(index, key.verify_key, {"test-2026-11"})
    shard_key = shard_filename("google/chrome")
    shard = json.loads(files[shard_key])
    assert verify_document(shard, key.verify_key, {"test-2026-11"})
    assert shard["apps"][0]["key"] == "google/chrome"


def test_catalog_files_match_schemas():
    entries = [_entry("google/chrome", "Google Chrome", "https://www.google.com/chrome/")]
    key = derive_test_key()
    files = build_catalog_files(
        entries, key, "test-2026-11", datetime(2026, 11, 18, 8, 0, tzinfo=UTC)
    )
    index_schema = json.loads(
        (ROOT / "shared/schema/catalog-index.schema.json").read_text(encoding="utf-8")
    )
    shard_schema = json.loads(
        (ROOT / "shared/schema/catalog-shard.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(index_schema).validate(json.loads(files["index.json"]))
    Draft202012Validator(shard_schema).validate(json.loads(files[shard_filename("google/chrome")]))


def test_seed_file_has_required_fields():
    seeds = yaml.safe_load((ROOT / "server/seeds/top50.yaml").read_text(encoding="utf-8"))
    assert seeds and all({"key", "display_name", "publisher_names"} <= set(s) for s in seeds)
