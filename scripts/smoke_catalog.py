from __future__ import annotations

import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.sign import derive_test_key, verify_document


def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080/current"
    index = httpx.get(f"{base}/index.json", timeout=10).raise_for_status().json()
    key = derive_test_key()
    assert verify_document(index, key.verify_key, {"test-2026-11"}), "index signature invalid"
    print("ok:", index["stats"])


if __name__ == "__main__":
    main()
