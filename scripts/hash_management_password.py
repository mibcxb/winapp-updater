from __future__ import annotations

import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.management.auth import hash_password, verify_password


def main() -> int:
    try:
        password = getpass.getpass("Password: ")
        confirmation = getpass.getpass("Confirm password: ")
    except (EOFError, KeyboardInterrupt):
        print("error: password input aborted", file=sys.stderr)
        return 1

    if not password.strip():
        print("error: password must not be empty or whitespace-only", file=sys.stderr)
        return 1
    if password != confirmation:
        print("error: passwords do not match", file=sys.stderr)
        return 1

    encoded = hash_password(password)
    if not verify_password(password, encoded):
        print("error: hash verification failed", file=sys.stderr)
        return 1

    # Print only the hash; the plaintext password is never written anywhere.
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
