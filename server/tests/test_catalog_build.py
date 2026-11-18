import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from app.catalog_build import (
    build_catalog_files,
    normalize_entry,
    registrable_domain,
    shard_filename,
)
from app.sign import derive_test_key, verify_document

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "shared/fixtures/catalog-signed"
KEY_ID = "test-2026-11"
GENERATED_AT = datetime(2026, 11, 18, 8, 0, tzinfo=UTC)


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


def _seed(key: str, name: str, site: str, **overrides) -> dict:
    seed = {
        "key": key,
        "display_name": name,
        "publisher_names": ["Example Inc."],
        "product_names": [name],
        "official_site": site,
        "updated_at": "2026-11-18T06:00:00Z",
    }
    seed.update(overrides)
    return seed


def _schemas() -> tuple[dict, dict]:
    index_schema = json.loads(
        (ROOT / "shared/schema/catalog-index.schema.json").read_text(encoding="utf-8")
    )
    shard_schema = json.loads(
        (ROOT / "shared/schema/catalog-shard.schema.json").read_text(encoding="utf-8")
    )
    return index_schema, shard_schema


def test_normalize_entry_direct_seed():
    entry = normalize_entry(
        _seed(
            "example/tool",
            "Example Tool",
            "https://dl.example.com/tool/",
            version="2.3.4",
            download_url="https://dl.example.com/tool/setup.exe",
            sha256="a" * 64,
            size=123456,
            arch="x64",
            kind="exe",
        )
    )
    assert entry["download"]["type"] == "direct"
    assert entry["download"]["url"] == "https://dl.example.com/tool/setup.exe"
    assert entry["download"]["sha256"] == "a" * 64
    assert entry["download"]["size"] == 123456
    assert entry["download"]["arch"] == "x64"
    assert entry["download"]["kind"] == "exe"
    assert entry["download"]["signature_required"] is True
    assert entry["latest"]["version"] == "2.3.4"
    assert entry["latest"]["confidence"] == 1.0
    assert entry["latest"]["consecutive_hits"] == 2
    assert entry["status"] == "active"
    assert entry["allowed_hosts"] == ["example.com"]
    assert entry["official_site"] == "https://dl.example.com/tool/"


def test_normalize_entry_landing_seed():
    entry = normalize_entry(_seed("example/landing", "Example Landing", "https://www.example.com"))
    assert entry["download"]["type"] == "landing"
    assert entry["download"]["url"] is None
    assert "kind" not in entry["download"]
    assert entry["latest"]["version"] is None
    assert entry["latest"]["confidence"] == 0.0
    assert entry["latest"]["consecutive_hits"] == 0
    assert entry["status"] == "landing"
    assert entry["allowed_hosts"] == ["example.com"]
    assert entry["official_site"] == "https://www.example.com/"


def test_normalized_seeds_build_valid_signed_catalog():
    entries = [
        normalize_entry(
            _seed(
                "example/tool",
                "Example Tool",
                "https://dl.example.com/tool/",
                version="2.3.4",
                download_url="https://dl.example.com/tool/setup.exe",
                sha256="a" * 64,
                size=123456,
                arch="x64",
                kind="exe",
            )
        ),
        normalize_entry(_seed("example/landing", "Example Landing", "https://www.example.com")),
    ]
    key = derive_test_key()
    files = build_catalog_files(entries, key, KEY_ID, GENERATED_AT)
    index = json.loads(files["index.json"])
    index_schema, shard_schema = _schemas()
    Draft202012Validator(index_schema).validate(index)
    assert index["stats"] == {"apps": 2, "updatable": 1}
    assert index["shards"] == sorted({shard_filename(e["key"]) for e in entries})
    assert verify_document(index, key.verify_key, {KEY_ID})
    for name in index["shards"]:
        shard = json.loads(files[name])
        Draft202012Validator(shard_schema).validate(shard)
        assert verify_document(shard, key.verify_key, {KEY_ID})
        assert all(shard_filename(app["key"]) == name for app in shard["apps"])


def test_committed_fixture_is_valid_and_complete():
    key = derive_test_key()
    index = json.loads((FIXTURE_DIR / "index.json").read_text(encoding="utf-8"))
    index_schema, shard_schema = _schemas()
    Draft202012Validator(index_schema).validate(index)
    assert verify_document(index, key.verify_key, {KEY_ID})
    assert index["shards"] == sorted(index["shards"])
    assert {p.name for p in FIXTURE_DIR.glob("*.json")} == {"index.json", *index["shards"]}
    for name in index["shards"]:
        shard = json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))
        Draft202012Validator(shard_schema).validate(shard)
        assert verify_document(shard, key.verify_key, {KEY_ID})
        assert all(shard_filename(app["key"]) == name for app in shard["apps"])


def _colliding_keys() -> tuple[str, str]:
    seen: dict[str, str] = {}
    for n in range(1000):
        key = f"test/app-{n}"
        name = shard_filename(key)
        if name in seen:
            return seen[name], key
        seen[name] = key
    raise AssertionError("no shard collision found")


def _key_in_other_shard(shard: str) -> str:
    for n in range(1000):
        key = f"test/other-{n}"
        if shard_filename(key) != shard:
            return key
    raise AssertionError("no alternative shard found")


def test_multi_shard_layout_is_sorted_and_deterministic():
    first, second = _colliding_keys()
    other = _key_in_other_shard(shard_filename(first))
    entries = [
        _entry(second, "Second", "https://www.example.com/second/"),
        _entry(other, "Other", "https://www.example.com/other/"),
        _entry(first, "First", "https://www.example.com/first/"),
    ]
    key = derive_test_key()
    files = build_catalog_files(entries, key, KEY_ID, GENERATED_AT)
    rebuilt = build_catalog_files(entries, key, KEY_ID, GENERATED_AT)

    expected_shards = {
        shard_filename(first),
        shard_filename(second),
        shard_filename(other),
    }
    assert len(expected_shards) == 2
    assert set(files) == expected_shards | {"index.json"}
    index = json.loads(files["index.json"])
    assert index["shards"] == sorted(expected_shards)
    assert files == rebuilt

    shard = json.loads(files[shard_filename(first)])
    keys = [app["key"] for app in shard["apps"]]
    assert keys == sorted(keys)
    assert set(keys) == {first, second}
