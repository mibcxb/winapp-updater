from __future__ import annotations

import argparse
import base64
import sys
from datetime import UTC, datetime
from pathlib import Path

import yaml
from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.catalog_build import build_catalog_files, normalize_entry
from app.sign import derive_test_key


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", default=str(ROOT / "server" / "seeds"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--test-key", action="store_true")
    parser.add_argument("--key-file")
    parser.add_argument("--key-id", default="test-2026-11")
    args = parser.parse_args()

    if args.test_key:
        key = derive_test_key()
    elif args.key_file:
        key = SigningKey(base64.b64decode(Path(args.key_file).read_text(encoding="ascii")))
    else:
        raise SystemExit("provide --test-key or --key-file")

    entries = []
    for seed_path in sorted(Path(args.seeds).glob("*.yaml")):
        for seed in yaml.safe_load(seed_path.read_text(encoding="utf-8")) or []:
            seed.setdefault(
                "updated_at", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            )
            entries.append(normalize_entry(seed))

    files = build_catalog_files(entries, key, args.key_id)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
    print(f"published {len(files)} files for {len(entries)} apps to {out}")


if __name__ == "__main__":
    main()
