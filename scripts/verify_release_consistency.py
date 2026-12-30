#!/usr/bin/env python3
"""Verify GitHub Release assets, SHA256SUMS.txt and download-site metadata.

The check is read-only. It can run against the live GitHub Release and
apps.mibcxb.org, or against local files/mirrors via the CLI options.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SUMS_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")
SETUP_RE = re.compile(r"^winapp-updater_(?P<version>.+)_x64-setup\.exe$")
PORTABLE_RE = re.compile(r"^winapp-updater_(?P<version>.+)_x64-portable\.zip$")
SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(B|KB|MB|GB)\b")
FACTS_SIZE_RE = re.compile(r"(?:文件大小|File size)\s*(\d+(?:\.\d+)?\s*(?:B|KB|MB|GB))")
SIZE_UNITS = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}
USER_AGENT = "winapp-release-consistency/1.0"
REQUIRED_ASSETS = ("THIRD-PARTY-NOTICES.txt", "SHA256SUMS.txt")


def version_from_tag(tag: str) -> str:
    return tag.removeprefix("v")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def _check(results: list[Check], name: str, ok: bool, detail: str) -> None:
    results.append(Check(name=name, ok=ok, detail=detail))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_sha256sums(text: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        match = SUMS_LINE_RE.fullmatch(line)
        if not match:
            raise ValueError(f"malformed SHA256SUMS line {lineno}: {raw!r}")
        digest, name = match.group(1).lower(), match.group(2).strip()
        if (
            not name
            or "/" in name
            or "\\" in name
            or name in {".", ".."}
            or not HEX64_RE.fullmatch(digest)
        ):
            raise ValueError(f"unsafe or invalid SHA256SUMS line {lineno}: {raw!r}")
        if name in entries:
            raise ValueError(f"duplicate SHA256SUMS entry for {name!r}")
        entries[name] = digest
    if not entries:
        raise ValueError("SHA256SUMS.txt contains no entries")
    return entries


def parse_display_size(text: str) -> float:
    match = SIZE_RE.fullmatch(text.strip())
    if not match:
        raise ValueError(f"invalid displayed size: {text!r}")
    return float(match.group(1)) * SIZE_UNITS[match.group(2)]


def size_matches_display(display: str, actual_bytes: int) -> bool:
    try:
        shown = parse_display_size(display)
    except ValueError:
        return False
    actual = float(actual_bytes)
    # The site shows sizes rounded to one decimal place in 1 MiB units
    # ("2.8 MB"). Accept any display value within that rounding tolerance.
    tolerance = SIZE_UNITS["MB"] * 0.0501
    return abs(shown - actual) <= tolerance


class _DownloadPageParser(HTMLParser):
    """Extract download cards from the generated WinappUpdater page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._div_depth = 0
        self._cards: list[dict[str, Any]] = []
        self._active: dict[str, Any] | None = None
        self._active_depth = 0
        self._in_code = False
        self._code_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: (value or "") for key, value in attrs}
        if tag == "div":
            self._div_depth += 1
            classes = attributes.get("class", "").split()
            if self._active is None and "download-card" in classes:
                self._active = {"hrefs": [], "codes": [], "text": []}
                self._active_depth = self._div_depth
        if self._active is None:
            return
        if tag == "a" and attributes.get("href"):
            self._active["hrefs"].append(attributes["href"])
        elif tag == "code":
            self._in_code = True
            self._code_parts = []

    def handle_endtag(self, tag: str) -> None:
        if self._active is not None and tag == "code" and self._in_code:
            self._active["codes"].append("".join(self._code_parts).strip())
            self._in_code = False
            self._code_parts = []
        if tag == "div":
            if self._active is not None and self._div_depth == self._active_depth:
                self._cards.append(self._active)
                self._active = None
                self._active_depth = 0
            self._div_depth = max(0, self._div_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._active is None:
            return
        if self._in_code:
            self._code_parts.append(data)
        else:
            self._active["text"].append(data)


def parse_site_page(html: str) -> dict[str, dict[str, str]]:
    parser = _DownloadPageParser()
    parser.feed(html)
    parser.close()
    found: dict[str, dict[str, str]] = {}
    for card in parser._cards:
        for href in card["hrefs"]:
            name = href.split("?", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1]
            kind = None
            if SETUP_RE.fullmatch(name):
                kind = "installer"
            elif PORTABLE_RE.fullmatch(name):
                kind = "portable"
            if kind is None:
                continue
            digest = next((code for code in card["codes"] if HEX64_RE.fullmatch(code)), "")
            text = "".join(card["text"])
            size_match = FACTS_SIZE_RE.search(text)
            found[kind] = {
                "name": name,
                "sha256": digest,
                "size": size_match.group(1).strip() if size_match else "",
            }
            break
    if "installer" not in found:
        raise ValueError("download page is missing an installer card")
    if "portable" not in found:
        raise ValueError("download page is missing a portable card")
    return found


def _asset_metadata(
    release: dict[str, Any], results: list[Check] | None = None
) -> dict[str, dict[str, Any]]:
    raw_assets = release.get("assets")
    if not isinstance(raw_assets, list):
        if results is not None:
            _check(results, "release metadata", False, "release JSON has no assets list")
        return {}
    metadata: dict[str, dict[str, Any]] = {}
    for item in raw_assets:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            if results is not None:
                _check(results, "release metadata", False, f"invalid asset entry: {item!r}")
            continue
        name = item["name"]
        if name in metadata:
            if results is not None:
                _check(
                    results,
                    "release metadata",
                    False,
                    f"duplicate release asset name: {name}",
                )
            continue
        metadata[name] = item
    if results is not None:
        _check(
            results,
            "release metadata",
            bool(metadata),
            f"{len(metadata)} release asset(s)",
        )
    return metadata


def verify_release_consistency(
    release: dict[str, Any],
    assets: dict[str, bytes],
    site_release: dict[str, Any] | None,
    site_page_html: str | None,
    *,
    expected_tag: str | None = None,
    site_release_error: str | None = None,
    site_page_error: str | None = None,
) -> list[Check]:
    results: list[Check] = []
    metadata = _asset_metadata(release, results)

    raw_tag = release.get("tag_name")
    release_tag = raw_tag.strip() if isinstance(raw_tag, str) and raw_tag.strip() else None
    effective_tag: str | None = None
    if expected_tag is not None:
        requested_tag = expected_tag.strip()
        _check(
            results,
            "release tag_name",
            release_tag is not None,
            release_tag or "missing tag_name in release metadata",
        )
        if release_tag is not None:
            _check(
                results,
                "release tag matches requested tag",
                release_tag == requested_tag,
                f"release={release_tag}, requested={requested_tag}",
            )
        _check(
            results,
            "release tag",
            bool(requested_tag),
            requested_tag or "empty requested tag",
        )
        effective_tag = requested_tag or None
    else:
        _check(
            results,
            "release tag",
            release_tag is not None,
            release_tag or "missing tag_name",
        )
        effective_tag = release_tag
    expected_version = version_from_tag(effective_tag) if effective_tag else None
    if effective_tag is not None:
        _check(
            results,
            "release tag version",
            bool(expected_version),
            f"tag={effective_tag}, version={expected_version}",
        )

    setup_names = [name for name in metadata if SETUP_RE.fullmatch(name)]
    portable_names = [name for name in metadata if PORTABLE_RE.fullmatch(name)]
    _check(
        results,
        "release installer asset",
        len(setup_names) == 1,
        ", ".join(setup_names) if setup_names else "missing unique *-setup.exe asset",
    )
    _check(
        results,
        "release portable asset",
        len(portable_names) == 1,
        ", ".join(portable_names) if portable_names else "missing unique *-portable.zip asset",
    )
    for required in REQUIRED_ASSETS:
        _check(
            results,
            f"required release asset {required}",
            required in metadata,
            "present" if required in metadata else "missing required release asset",
        )
    setup_name = setup_names[0] if len(setup_names) == 1 else None
    portable_name = portable_names[0] if len(portable_names) == 1 else None
    if setup_name:
        setup_version = SETUP_RE.fullmatch(setup_name).group("version")  # type: ignore[union-attr]
        if expected_version is not None:
            _check(
                results,
                "release installer filename version",
                setup_version == expected_version,
                f"filename={setup_version}, tag={expected_version}",
            )
    if portable_name:
        portable_version = PORTABLE_RE.fullmatch(portable_name).group("version")  # type: ignore[union-attr]
        if expected_version is not None:
            _check(
                results,
                "release portable filename version",
                portable_version == expected_version,
                f"filename={portable_version}, tag={expected_version}",
            )
    if setup_name and portable_name:
        setup_version = SETUP_RE.fullmatch(setup_name).group("version")  # type: ignore[union-attr]
        portable_version = PORTABLE_RE.fullmatch(portable_name).group("version")  # type: ignore[union-attr]
        _check(
            results,
            "release asset versions",
            setup_version == portable_version,
            f"setup={setup_version}, portable={portable_version}",
        )

    computed: dict[str, str] = {}
    for name, info in metadata.items():
        data = assets.get(name)
        if data is None:
            _check(results, f"release asset content {name}", False, "asset bytes missing")
            continue
        digest = sha256_hex(data)
        computed[name] = digest
        expected_size = info.get("size")
        if isinstance(expected_size, int):
            _check(
                results,
                f"release asset size {name}",
                expected_size == len(data),
                f"metadata={expected_size}, downloaded={len(data)}",
            )
        declared_digest = info.get("digest")
        if isinstance(declared_digest, str) and declared_digest.startswith("sha256:"):
            _check(
                results,
                f"release asset digest {name}",
                declared_digest[7:].lower() == digest,
                f"api={declared_digest[7:].lower()}, computed={digest}",
            )

    manifest: dict[str, str] | None = None
    sums_bytes = assets.get("SHA256SUMS.txt")
    if "SHA256SUMS.txt" not in metadata:
        _check(
            results,
            "SHA256SUMS release asset",
            False,
            "SHA256SUMS.txt is not a release asset",
        )
    elif sums_bytes is None:
        _check(results, "SHA256SUMS release asset", False, "SHA256SUMS.txt bytes missing")
    else:
        try:
            manifest = parse_sha256sums(sums_bytes.decode("utf-8-sig"))
            _check(
                results,
                "SHA256SUMS parse",
                True,
                f"{len(manifest)} checksum entr{'y' if len(manifest) == 1 else 'ies'}",
            )
        except (UnicodeDecodeError, ValueError) as exc:
            _check(results, "SHA256SUMS parse", False, str(exc))

    if manifest is not None:
        expected_names = sorted(name for name in metadata if name != "SHA256SUMS.txt")
        for name in expected_names:
            if name not in manifest:
                _check(
                    results,
                    f"SHA256SUMS entry {name}",
                    False,
                    "missing from SHA256SUMS.txt",
                )
                continue
            if name in computed:
                _check(
                    results,
                    f"SHA256SUMS hash {name}",
                    manifest[name] == computed[name],
                    f"manifest={manifest[name]}, release={computed[name]}",
                )
            else:
                _check(
                    results,
                    f"SHA256SUMS entry {name}",
                    False,
                    "no downloaded asset bytes",
                )
        for name in sorted(manifest):
            if name not in metadata:
                _check(
                    results,
                    f"SHA256SUMS unexpected entry {name}",
                    False,
                    "entry has no matching release asset",
                )

    setup_digest = computed.get(setup_name) if setup_name else None
    portable_digest = computed.get(portable_name) if portable_name else None

    def expected_hash(name: str | None) -> str | None:
        if not name:
            return None
        if manifest is not None:
            return manifest.get(name)
        return computed.get(name)

    if site_release is None:
        _check(
            results,
            "site release.json",
            False,
            site_release_error or "site release.json unavailable",
        )
    else:
        installer = [
            ("setupName", setup_name, "name"),
            ("sha256", expected_hash(setup_name), "hash"),
            (
                "size",
                str(len(assets.get(setup_name, b""))) if setup_name in assets else None,
                "size",
            ),
        ]
        portable = [
            ("portableName", portable_name, "name"),
            ("portableSha256", expected_hash(portable_name), "hash"),
            (
                "portableSize",
                str(len(assets.get(portable_name, b""))) if portable_name in assets else None,
                "size",
            ),
        ]
        for label, fields in (("installer", installer), ("portable", portable)):
            for field, expected, kind in fields:
                raw_value = site_release.get(field)
                value = raw_value.strip() if isinstance(raw_value, str) else ""
                if not value:
                    _check(
                        results,
                        f"site release.json {label} {kind}",
                        False,
                        f"missing field {field}",
                    )
                    continue
                if expected is None:
                    _check(
                        results,
                        f"site release.json {label} {kind}",
                        False,
                        f"{field}={value!r} but release value is unavailable",
                    )
                elif kind == "name":
                    _check(
                        results,
                        f"site release.json {label} filename",
                        value == expected,
                        f"site={value}, release={expected}",
                    )
                elif kind == "hash":
                    _check(
                        results,
                        f"site release.json {label} hash",
                        value.lower() == expected.lower(),
                        f"site={value.lower()}, release={expected.lower()}",
                    )
                else:
                    ok = size_matches_display(value, int(expected))
                    _check(
                        results,
                        f"site release.json {label} size",
                        ok,
                        f"site={value!r}, release={int(expected)} bytes",
                    )

    if site_page_html is None:
        _check(results, "site download page", False, site_page_error or "page unavailable")
    else:
        try:
            page = parse_site_page(site_page_html)
            _check(
                results,
                "site download page parse",
                True,
                "installer and portable cards found",
            )
        except ValueError as exc:
            _check(results, "site download page parse", False, str(exc))
            page = None
        if page is not None:
            comparisons = (
                ("installer", page["installer"], setup_name, setup_digest),
                ("portable", page["portable"], portable_name, portable_digest),
            )
            for label, card, asset_name, asset_digest in comparisons:
                if asset_name is None:
                    _check(
                        results,
                        f"site page {label}",
                        False,
                        "release asset unavailable",
                    )
                    continue
                _check(
                    results,
                    f"site page {label} filename",
                    card["name"] == asset_name,
                    f"page={card['name']}, release={asset_name}",
                )
                expected_digest = expected_hash(asset_name) or asset_digest or ""
                _check(
                    results,
                    f"site page {label} hash",
                    bool(card["sha256"]) and card["sha256"].lower() == expected_digest.lower(),
                    f"page={card['sha256'].lower()}, release={expected_digest.lower()}",
                )
                if asset_name in assets:
                    ok = bool(card["size"]) and size_matches_display(
                        card["size"], len(assets[asset_name])
                    )
                    _check(
                        results,
                        f"site page {label} size",
                        ok,
                        f"page={card['size']!r}, release={len(assets[asset_name])} bytes",
                    )
                else:
                    _check(results, f"site page {label} size", False, "asset bytes missing")

    return results


def _is_url(source: str) -> bool:
    return source.startswith(("http://", "https://"))


def fetch_bytes(source: str, token: str | None = None, timeout: float = 30.0) -> bytes:
    if not _is_url(source):
        return Path(source).read_bytes()
    request = urllib.request.Request(source, headers={"User-Agent": USER_AGENT})
    if token and "api.github.com" in source:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _load_json_source(source: str, token: str | None) -> dict[str, Any]:
    data = json.loads(fetch_bytes(source, token).decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise TypeError(f"{source} did not contain a JSON object")
    return data


def _download_assets(
    metadata: dict[str, Any],
    asset_dir: str | None,
    token: str | None,
    results: list[Check],
) -> dict[str, bytes]:
    assets: dict[str, bytes] = {}
    for name, info in metadata.items():
        try:
            if asset_dir:
                data = Path(asset_dir, name).read_bytes()
            else:
                url = info.get("browser_download_url") or info.get("url")
                if not isinstance(url, str) or not url:
                    raise ValueError("asset has no download URL")
                data = fetch_bytes(url, token)
            assets[name] = data
        except Exception as exc:  # noqa: BLE001 - report every asset fetch failure
            _check(results, f"download release asset {name}", False, str(exc))
    return assets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="mibcxb/winapp-updater")
    parser.add_argument("--tag", help="GitHub Release tag, for example v1.0.0")
    parser.add_argument(
        "--release-json",
        help="Local path or URL to a GitHub Release JSON document (overrides --tag)",
    )
    parser.add_argument("--asset-dir", help="Local directory containing release assets by name")
    parser.add_argument("--site-base", default="https://apps.mibcxb.org")
    parser.add_argument(
        "--site-release-json",
        help="Local path or URL for the site release.json (default: SITE_BASE/download/release.json)",
    )
    parser.add_argument(
        "--site-page",
        help="Local path or URL for the download page (default: SITE_BASE/WinappUpdater/)",
    )
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")

    results: list[Check] = []
    try:
        if args.release_json:
            release_source = args.release_json
        elif args.tag:
            if args.tag == "latest":
                release_source = f"https://api.github.com/repos/{args.repo}/releases/latest"
            else:
                release_source = (
                    f"https://api.github.com/repos/{args.repo}/releases/tags/{args.tag}"
                )
        else:
            parser.error("provide --tag or --release-json")
        release = _load_json_source(release_source, token)
    except Exception as exc:  # noqa: BLE001 - CLI reports fetch failures cleanly
        print(f"FAIL  release metadata: {exc}")
        print("RESULT: FAIL (0/1 checks passed)")
        return 1

    metadata = _asset_metadata(release)
    assets = _download_assets(metadata, args.asset_dir, token, results)

    site_base = args.site_base.rstrip("/")
    release_json_source = args.site_release_json or f"{site_base}/download/release.json"
    page_source = args.site_page or f"{site_base}/WinappUpdater/"

    site_release: dict[str, Any] | None = None
    site_release_error: str | None = None
    try:
        site_release = _load_json_source(release_json_source, token)
    except Exception as exc:  # noqa: BLE001 - record and continue with other checks
        site_release_error = str(exc)

    site_page_html: str | None = None
    site_page_error: str | None = None
    try:
        site_page_html = fetch_bytes(page_source, token).decode("utf-8-sig")
    except Exception as exc:  # noqa: BLE001 - record and continue with other checks
        site_page_error = str(exc)

    expected_tag = args.tag if args.tag and args.tag != "latest" else None
    results.extend(
        verify_release_consistency(
            release,
            assets,
            site_release,
            site_page_html,
            expected_tag=expected_tag,
            site_release_error=site_release_error,
            site_page_error=site_page_error,
        )
    )

    for check in results:
        print(f"{'PASS' if check.ok else 'FAIL'}  {check.name}: {check.detail}")
    failed = sum(1 for check in results if not check.ok)
    passed = len(results) - failed
    print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({passed}/{len(results)} checks passed)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
