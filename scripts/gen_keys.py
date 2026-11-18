from __future__ import annotations

import argparse
import base64
import secrets
from pathlib import Path

from nacl.signing import SigningKey


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--key-id", default="2026-11")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    signing_key = SigningKey(secrets.token_bytes(32))

    (out / "private.b64").write_text(
        base64.b64encode(signing_key.encode()).decode("ascii"), encoding="ascii"
    )
    (out / "public.b64").write_text(
        base64.b64encode(signing_key.verify_key.encode()).decode("ascii"), encoding="ascii"
    )
    (out / "key_id.txt").write_text(args.key_id, encoding="ascii")
    print(f"wrote {out}; keep private.b64 secret")


if __name__ == "__main__":
    main()
