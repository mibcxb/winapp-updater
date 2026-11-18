from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.sign import derive_test_key  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-file", help="base64 public key file (production)")
    parser.add_argument("--key-id", default="test-2026-11")
    parser.add_argument("--out", default=str(ROOT / "client/src-tauri/keys.dev.json"))
    args = parser.parse_args()

    if args.public_file:
        public_b64 = Path(args.public_file).read_text(encoding="ascii").strip()
    else:
        public_b64 = base64.b64encode(derive_test_key().verify_key.encode()).decode("ascii")
    data = [{"key_id": args.key_id, "public_key_b64": public_b64}]
    out = Path(args.out)
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
