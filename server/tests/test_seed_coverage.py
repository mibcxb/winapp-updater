from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_top50_has_fifty_unique_entries():
    seeds = yaml.safe_load((ROOT / "server/seeds/top50.yaml").read_text(encoding="utf-8"))
    keys = [s["key"] for s in seeds]
    assert len(keys) == 50
    assert len(set(keys)) == 50
    for seed in seeds:
        assert seed.get("official_site", "").startswith("https://")
        assert seed.get("publisher_names")
