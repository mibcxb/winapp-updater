from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path

from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.catalog_build import build_catalog_files, load_seed_entries, normalize_entry
from app.sign import derive_test_key


def _read_key_id(key_path: Path) -> str:
    key_id_path = key_path.parent / "key_id.txt"
    if not key_id_path.exists():
        raise SystemExit(f"--key-id is required when {key_id_path} does not exist")
    key_id = key_id_path.read_text(encoding="ascii").strip()
    if not key_id:
        raise SystemExit(f"{key_id_path} is empty; pass --key-id")
    return key_id


def _read_signing_key(key_path: Path) -> SigningKey:
    try:
        raw = base64.b64decode(key_path.read_text(encoding="ascii").strip(), validate=True)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read key file {key_path}: {exc}") from exc
    if len(raw) != 32:
        raise SystemExit(
            f"key file {key_path} must contain a 32-byte ed25519 key (got {len(raw)} bytes)"
        )
    return SigningKey(raw)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", default=str(ROOT / "server" / "seeds"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--test-key", action="store_true")
    parser.add_argument("--key-file")
    parser.add_argument("--key-id")
    args = parser.parse_args()

    if args.test_key and args.key_file:
        raise SystemExit("--test-key and --key-file cannot be used together")
    if args.test_key:
        key = derive_test_key()
        key_id = args.key_id or "test-2026-11"
    elif args.key_file:
        key_path = Path(args.key_file)
        key_id = args.key_id or _read_key_id(key_path)
        key = _read_signing_key(key_path)
    else:
        raise SystemExit("provide --test-key or --key-file")

    try:
        seeds = load_seed_entries(Path(args.seeds))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    entries = [normalize_entry(seed) for seed in seeds]
    files = build_catalog_files(entries, key, key_id)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
    print(f"published {len(files)} files for {len(entries)} apps to {out}")


if __name__ == "__main__":
    main()
