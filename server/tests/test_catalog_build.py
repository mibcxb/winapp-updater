import hashlib
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from app.catalog_build import (
    build_catalog_files,
    entry_is_valid,
    load_seed_entries,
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


def test_registrable_domain_uses_public_suffix_list():
    assert registrable_domain("dl.google.com") == "google.com"
    assert registrable_domain("www.qq.com") == "qq.com"
    assert registrable_domain("foo.co.uk") == "foo.co.uk"
    assert registrable_domain("a.b.co.uk") == "b.co.uk"
    assert registrable_domain("www.example.com.br") == "example.com.br"
    assert registrable_domain("foo.github.io") == "foo.github.io"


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


def test_entry_is_valid_checks_single_app_schema():
    entry = _entry("google/chrome", "Google Chrome", "https://www.google.com/chrome/")
    assert entry_is_valid(entry) is True

    invalid = {**entry, "allowed_hosts": []}
    assert entry_is_valid(invalid) is False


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


def test_normalize_entry_allowed_hosts_include_download_host():
    entry = normalize_entry(
        _seed(
            "mozilla/firefox",
            "Mozilla Firefox",
            "https://www.mozilla.org/firefox/",
            download_url="https://download-installer.cdn.mozilla.net/pub/firefox/setup.exe",
        )
    )
    assert entry["download"]["type"] == "direct"
    assert entry["download"]["kind"] == "exe"
    assert entry["allowed_hosts"] == ["mozilla.net", "mozilla.org"]


def test_normalize_entry_infers_kind_from_download_url():
    entry = normalize_entry(
        _seed(
            "example/tool",
            "Example Tool",
            "https://www.example.com/tool/",
            download_url="https://dl.example.com/tool/setup.MSI?download=1",
        )
    )
    assert entry["download"]["kind"] == "msi"


def test_normalize_entry_direct_without_kind_raises():
    with pytest.raises(ValueError, match="kind"):
        normalize_entry(
            _seed(
                "example/tool",
                "Example Tool",
                "https://www.example.com/tool/",
                download_url="https://dl.example.com/tool/setup",
            )
        )


def _valid_seed() -> dict:
    return _seed("example/tool", "Example Tool", "https://www.example.com/tool/")


def _write_seeds(seed_dir: Path, name: str, seeds: list[dict]) -> None:
    (seed_dir / name).write_text(yaml.safe_dump(seeds, allow_unicode=True), encoding="utf-8")


def test_load_seed_entries_coerces_types(tmp_path):
    seed = _valid_seed()
    seed.update(
        {
            "version": 1.2,
            "release_date": date(2026, 11, 12),
            "download_url": "https://dl.example.com/tool/setup.exe",
            "size": 10,
            "sha256": "A" * 64,
            "kind": "exe",
            "arch": "x64",
        }
    )
    _write_seeds(tmp_path, "seeds.yaml", [seed])

    entries = load_seed_entries(tmp_path)

    assert entries[0]["version"] == "1.2"
    assert entries[0]["release_date"] == "2026-11-12"
    assert entries[0]["sha256"] == "a" * 64
    assert entries[0]["kind"] == "exe"
    assert entries[0]["arch"] == "x64"


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"official_site": "http://www.example.com/tool/"}, "https"),
        ({"official_site": "https:///tool/"}, "host"),
        ({"download_url": "http://dl.example.com/setup.exe"}, "https"),
        ({"download_url": "https:///setup.exe"}, "host"),
        ({"size": 0}, "size"),
        ({"size": "12"}, "size"),
        ({"sha256": "abc"}, "sha256"),
        ({"kind": "zip"}, "kind"),
        ({"arch": "mips"}, "arch"),
    ],
)
def test_load_seed_entries_rejects_invalid_fields(tmp_path, overrides, match):
    seed = _valid_seed()
    seed.update(overrides)
    _write_seeds(tmp_path, "seeds.yaml", [seed])

    with pytest.raises(ValueError, match=match):
        load_seed_entries(tmp_path)


def test_load_seed_entries_requires_fields(tmp_path):
    seed = _valid_seed()
    del seed["official_site"]
    _write_seeds(tmp_path, "seeds.yaml", [seed])

    with pytest.raises(ValueError, match="official_site"):
        load_seed_entries(tmp_path)


def test_load_seed_entries_rejects_unknown_key(tmp_path):
    seed = _valid_seed()
    seed["unexpected"] = True
    _write_seeds(tmp_path, "seeds.yaml", [seed])

    with pytest.raises(ValueError, match="unexpected"):
        load_seed_entries(tmp_path)


def test_load_seed_entries_rejects_duplicate_keys(tmp_path):
    _write_seeds(tmp_path, "one.yaml", [_valid_seed()])
    _write_seeds(tmp_path, "two.yaml", [_valid_seed()])

    with pytest.raises(ValueError, match="duplicate"):
        load_seed_entries(tmp_path)


def test_load_seed_entries_rejects_empty_directory(tmp_path):
    with pytest.raises(ValueError, match="seed"):
        load_seed_entries(tmp_path)


def test_shard_schema_requires_url_and_kind_for_direct_download():
    _, shard_schema = _schemas()
    entry = _entry("example/tool", "Example Tool", "https://www.example.com/tool/")
    entry["download"] = {
        "type": "direct",
        "url": None,
        "kind": None,
        "signature_required": True,
    }
    doc = {
        "schema_version": 1,
        "generated_at": "2026-11-18T08:00:00Z",
        "apps": [entry],
        "signature": {"alg": "ed25519", "key_id": "test-2026-11", "value": "AAAA"},
    }

    with pytest.raises(ValidationError):
        Draft202012Validator(shard_schema, format_checker=FormatChecker()).validate(doc)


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


def test_seeds_build_matches_committed_fixture():
    entries = [normalize_entry(seed) for seed in load_seed_entries(ROOT / "server/seeds")]
    files = build_catalog_files(entries, derive_test_key(), KEY_ID, GENERATED_AT)

    built_index = json.loads(files["index.json"])
    fixture_index = json.loads((FIXTURE_DIR / "index.json").read_text(encoding="utf-8"))
    assert set(files) == {"index.json", *fixture_index["shards"]}
    assert built_index["stats"] == fixture_index["stats"]
    assert built_index["shards"] == fixture_index["shards"]

    for name in fixture_index["shards"]:
        built = json.loads(files[name])
        committed = json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))
        assert [app["key"] for app in built["apps"]] == [app["key"] for app in committed["apps"]]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_catalog.py"), *args],
        check=False,
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
    )


def test_cli_builds_verifiable_catalog(tmp_path):
    result = _run_cli(
        "--seeds",
        str(ROOT / "server/seeds"),
        "--out",
        str(tmp_path),
        "--test-key",
    )

    assert result.returncode == 0, result.stderr
    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert verify_document(index, derive_test_key().verify_key, {KEY_ID})
    assert index["stats"]["apps"] == 50


def test_cli_rejects_test_key_with_key_file(tmp_path):
    key_file = tmp_path / "private.b64"
    key_file.write_text("AAAA", encoding="ascii")

    result = _run_cli(
        "--seeds",
        str(ROOT / "server/seeds"),
        "--out",
        str(tmp_path / "out"),
        "--test-key",
        "--key-file",
        str(key_file),
    )

    assert result.returncode != 0
    assert "key" in (result.stderr + result.stdout).lower()
