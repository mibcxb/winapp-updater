from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify_release_consistency.py"

SETUP_NAME = "winapp-updater_1.0.0_x64-setup.exe"
PORTABLE_NAME = "winapp-updater_1.0.0_x64-portable.zip"
NOTICE_NAME = "THIRD-PARTY-NOTICES.txt"
SETUP_BYTES = b"s" * (1024 * 1024)
PORTABLE_BYTES = b"p" * (2 * 1024 * 1024)
NOTICE_BYTES = b"third party notices"


def load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_release_consistency", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MODULE = load_module()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_fixture() -> dict[str, Any]:
    setup_sha = _sha(SETUP_BYTES)
    portable_sha = _sha(PORTABLE_BYTES)
    notice_sha = _sha(NOTICE_BYTES)
    sums = (
        f"{setup_sha}  {SETUP_NAME}\n{portable_sha}  {PORTABLE_NAME}\n{notice_sha}  {NOTICE_NAME}\n"
    ).encode()
    assets = {
        SETUP_NAME: SETUP_BYTES,
        PORTABLE_NAME: PORTABLE_BYTES,
        NOTICE_NAME: NOTICE_BYTES,
        "SHA256SUMS.txt": sums,
    }
    release = {
        "tag_name": "v1.0.0",
        "assets": [
            {
                "name": name,
                "size": len(data),
                "digest": f"sha256:{_sha(data)}",
            }
            for name, data in assets.items()
        ],
    }
    site_release = {
        "setupName": SETUP_NAME,
        "sha256": setup_sha.upper(),
        "size": "1.0 MB",
        "portableName": PORTABLE_NAME,
        "portableSha256": portable_sha.upper(),
        "portableSize": "2.0 MB",
        "buildDate": "2026-12-30",
    }
    page = f"""
    <div class="download-card">
      <p class="download-facts"><span class="zh">文件大小 1.0 MB · 发布日期 2026-12-30</span></p>
      <a class="download" href="/download/{SETUP_NAME}">download</a>
      <div class="hash-block"><code>{setup_sha.upper()}</code></div>
    </div>
    <div class="download-card">
      <p class="download-facts"><span class="en">File size 2.0 MB</span></p>
      <a class="button-secondary" href="/download/{PORTABLE_NAME}">download</a>
      <div class="hash-block"><code>{portable_sha.upper()}</code></div>
    </div>
    """
    return {
        "release": release,
        "assets": assets,
        "site_release": site_release,
        "page": page,
    }


def run_checks(fixture: dict[str, Any]) -> list[Any]:
    return MODULE.verify_release_consistency(
        fixture["release"],
        fixture["assets"],
        fixture["site_release"],
        fixture["page"],
    )


def failed_names(checks: list[Any]) -> list[str]:
    return [check.name for check in checks if not check.ok]


def test_consistent_release_and_site_pass() -> None:
    checks = run_checks(make_fixture())
    assert failed_names(checks) == []
    names = {check.name for check in checks}
    assert "SHA256SUMS parse" in names
    assert "site page installer hash" in names
    assert "site release.json portable size" in names


def test_hash_mismatch_fails() -> None:
    fixture = make_fixture()
    fixture["site_release"]["sha256"] = "0" * 64
    portable_sha = _sha(PORTABLE_BYTES)
    fixture["assets"]["SHA256SUMS.txt"] = fixture["assets"]["SHA256SUMS.txt"].replace(
        portable_sha.encode(), ("1" * 64).encode()
    )
    failed = failed_names(run_checks(fixture))
    assert "site release.json installer hash" in failed
    assert f"SHA256SUMS hash {PORTABLE_NAME}" in failed
    assert "site page portable hash" in failed


def test_missing_and_extra_files_fail() -> None:
    fixture = make_fixture()
    fixture["release"]["assets"] = [
        item for item in fixture["release"]["assets"] if item["name"] != PORTABLE_NAME
    ]
    del fixture["assets"][PORTABLE_NAME]
    failed = failed_names(run_checks(fixture))
    assert "release portable asset" in failed
    assert f"SHA256SUMS unexpected entry {PORTABLE_NAME}" in failed

    extra = make_fixture()
    extra["release"]["assets"].append(
        {"name": "extra-tool.exe", "size": 1, "digest": f"sha256:{_sha(b'x')}"}
    )
    extra["assets"]["extra-tool.exe"] = b"x"
    failed = failed_names(run_checks(extra))
    assert "SHA256SUMS entry extra-tool.exe" in failed

    unexpected = make_fixture()
    unexpected["assets"]["SHA256SUMS.txt"] += b"a" * 64 + b"  ghost.exe\n"
    failed = failed_names(run_checks(unexpected))
    assert "SHA256SUMS unexpected entry ghost.exe" in failed


def test_tag_version_must_match_asset_filenames() -> None:
    fixture = make_fixture()
    fixture["release"]["tag_name"] = "v1.0.1"
    failed = failed_names(run_checks(fixture))
    assert "release installer filename version" in failed
    assert "release portable filename version" in failed

    fixture = make_fixture()
    checks = MODULE.verify_release_consistency(
        fixture["release"],
        fixture["assets"],
        fixture["site_release"],
        fixture["page"],
        expected_tag="v1.0.1",
    )
    failed = failed_names(checks)
    assert "release tag matches requested tag" in failed
    assert "release installer filename version" in failed
    assert "release portable filename version" in failed

    fixture = make_fixture()
    checks = MODULE.verify_release_consistency(
        fixture["release"],
        fixture["assets"],
        fixture["site_release"],
        fixture["page"],
        expected_tag="v1.0.0",
    )
    assert failed_names(checks) == []


def test_expected_tag_requires_release_tag_name(tmp_path: Path) -> None:
    fixture = make_fixture()
    del fixture["release"]["tag_name"]
    checks = MODULE.verify_release_consistency(
        fixture["release"],
        fixture["assets"],
        fixture["site_release"],
        fixture["page"],
        expected_tag="v1.0.0",
    )
    failed = failed_names(checks)
    assert "release tag_name" in failed

    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    for name, data in fixture["assets"].items():
        (assets_dir / name).write_bytes(data)
    release_json = tmp_path / "release.json"
    release_json.write_text(json.dumps(fixture["release"]), encoding="utf-8")
    site_release = tmp_path / "release-site.json"
    site_release.write_text(json.dumps(fixture["site_release"]), encoding="utf-8")
    page = tmp_path / "page.html"
    page.write_text(fixture["page"], encoding="utf-8")
    assert (
        MODULE.main(
            [
                "--release-json",
                str(release_json),
                "--asset-dir",
                str(assets_dir),
                "--site-release-json",
                str(site_release),
                "--site-page",
                str(page),
                "--tag",
                "v1.0.0",
            ]
        )
        == 1
    )


def test_required_assets_cannot_be_omitted_even_if_manifest_is_consistent() -> None:
    fixture = make_fixture()
    fixture["release"]["assets"] = [
        item for item in fixture["release"]["assets"] if item["name"] != NOTICE_NAME
    ]
    del fixture["assets"][NOTICE_NAME]
    notice_sha = _sha(NOTICE_BYTES)
    fixture["assets"]["SHA256SUMS.txt"] = fixture["assets"]["SHA256SUMS.txt"].replace(
        f"{notice_sha}  {NOTICE_NAME}\n".encode(), b""
    )
    failed = failed_names(run_checks(fixture))
    assert f"required release asset {NOTICE_NAME}" in failed

    fixture = make_fixture()
    fixture["release"]["assets"] = [
        item for item in fixture["release"]["assets"] if item["name"] != "SHA256SUMS.txt"
    ]
    del fixture["assets"]["SHA256SUMS.txt"]
    failed = failed_names(run_checks(fixture))
    assert "required release asset SHA256SUMS.txt" in failed
    assert "SHA256SUMS release asset" in failed

    fixture = make_fixture()
    fixture["release"]["assets"] = [
        item for item in fixture["release"]["assets"] if item["name"] != SETUP_NAME
    ]
    del fixture["assets"][SETUP_NAME]
    failed = failed_names(run_checks(fixture))
    assert "release installer asset" in failed


def test_missing_site_metadata_and_malformed_page_fail() -> None:
    fixture = make_fixture()
    checks = MODULE.verify_release_consistency(
        fixture["release"],
        fixture["assets"],
        None,
        "<html>no cards</html>",
        site_release_error="HTTP Error 404: Not Found",
    )
    failed = failed_names(checks)
    assert "site release.json" in failed
    assert "site download page parse" in failed


def test_cli_local_fixture(tmp_path: Path) -> None:
    fixture = make_fixture()
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    for name, data in fixture["assets"].items():
        (assets_dir / name).write_bytes(data)
    release_json = tmp_path / "release.json"
    release_json.write_text(json.dumps(fixture["release"]), encoding="utf-8")
    site_release = tmp_path / "release-site.json"
    site_release.write_text(json.dumps(fixture["site_release"]), encoding="utf-8")
    page = tmp_path / "page.html"
    page.write_text(fixture["page"], encoding="utf-8")
    args = [
        "--release-json",
        str(release_json),
        "--asset-dir",
        str(assets_dir),
        "--site-release-json",
        str(site_release),
        "--site-page",
        str(page),
    ]
    assert MODULE.main(args) == 0

    broken = copy.deepcopy(fixture["site_release"])
    broken["sha256"] = "0" * 64
    site_release.write_text(json.dumps(broken), encoding="utf-8")
    assert MODULE.main(args) == 1
