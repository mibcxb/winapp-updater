import json
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "shared" / "schema"
FIXTURE_DIR = ROOT / "shared" / "fixtures" / "catalog-sample"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_sample_index_matches_schema():
    schema = _load(SCHEMA_DIR / "catalog-index.schema.json")
    doc = _load(FIXTURE_DIR / "index.json")
    Draft202012Validator(schema).validate(doc)


def test_sample_shard_matches_schema():
    schema = _load(SCHEMA_DIR / "catalog-shard.schema.json")
    doc = _load(FIXTURE_DIR / "shard-00.json")
    Draft202012Validator(schema).validate(doc)


def test_shard_rejects_unknown_fields():
    schema = _load(SCHEMA_DIR / "catalog-shard.schema.json")
    doc = _load(FIXTURE_DIR / "shard-00.json")
    doc["apps"][0]["surprise"] = True
    errors = list(Draft202012Validator(schema).iter_errors(doc))
    assert errors
