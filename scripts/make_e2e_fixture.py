from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app.catalog_build import build_catalog_files
from app.sign import derive_test_key

OUT = ROOT / "build" / "e2e"
PAYLOAD = b"winapp-updater-e2e-installer" * 64


def main() -> None:
    files_dir = OUT / "files"
    catalog_dir = OUT / "catalog"
    files_dir.mkdir(parents=True, exist_ok=True)
    catalog_dir.mkdir(parents=True, exist_ok=True)
    installer = files_dir / "demo-setup.exe"
    installer.write_bytes(PAYLOAD)
    digest = hashlib.sha256(PAYLOAD).hexdigest()

    entry = {
        "key": "demo/app",
        "display_name": "Demo App",
        "aliases": ["演示程序"],
        "match": {
            "publisher_names": ["Demo Inc."],
            "product_names": ["Demo App"],
            "exe_names": ["demo.exe"],
        },
        "official_site": "https://demo.example/",
        "download_page": "https://demo.example/download",
        "latest": {
            "version": "9.9.9",
            "release_date": "2026-11-18",
            "confidence": 1.0,
            "source_url": "https://demo.example/download",
            "verified_at": "2026-11-18T00:00:00Z",
            "consecutive_hits": 2,
        },
        "download": {
            "type": "direct",
            "url": "https://demo.example/download/demo-setup.exe",
            "arch": "x64",
            "kind": "exe",
            "size": len(PAYLOAD),
            "sha256": digest,
            "signature_required": False,
            "install_args": None,
        },
        "allowed_hosts": ["127.0.0.1"],
        "fallback_url": "https://demo.example/download",
        "status": "active",
        "updated_at": "2026-11-18T00:00:00Z",
    }
    key = derive_test_key()
    catalog = build_catalog_files(
        [entry],
        key,
        "test-2026-11",
        datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
    )
    for name, data in catalog.items():
        (catalog_dir / name).write_bytes(data)
    (OUT / "meta.json").write_text(
        json.dumps(
            {
                "sha256": digest,
                "size": len(PAYLOAD),
                "catalog_dir": str(catalog_dir),
                "files_dir": str(files_dir),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("fixture ready:", OUT)


if __name__ == "__main__":
    main()
