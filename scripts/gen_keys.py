from __future__ import annotations

import argparse
import base64
import os
import secrets
from pathlib import Path

from nacl.signing import SigningKey


def _write_secret(path: Path, content: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content.encode("ascii"))
    finally:
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--key-id", default="2026-11")
    parser.add_argument("--force", action="store_true", help="overwrite existing key files")
    args = parser.parse_args()

    out = Path(args.out)
    targets = [out / "private.b64", out / "public.b64", out / "key_id.txt"]
    existing = [path for path in targets if path.exists()]
    if existing and not args.force:
        names = ", ".join(str(path) for path in existing)
        raise SystemExit(f"refusing to overwrite existing files: {names} (use --force)")

    out.mkdir(parents=True, exist_ok=True)
    signing_key = SigningKey(secrets.token_bytes(32))

    _write_secret(out / "private.b64", base64.b64encode(signing_key.encode()).decode("ascii"))
    (out / "public.b64").write_text(
        base64.b64encode(signing_key.verify_key.encode()).decode("ascii"), encoding="ascii"
    )
    (out / "key_id.txt").write_text(args.key_id, encoding="ascii")
    for path in targets:
        print(path)


if __name__ == "__main__":
    main()
