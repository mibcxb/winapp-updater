from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "THIRD-PARTY-NOTICES.txt"


def rust_packages() -> list[tuple[str, str, str, str]]:
    result = subprocess.run(
        [
            "cargo",
            "metadata",
            "--format-version",
            "1",
            "--manifest-path",
            str(ROOT / "client" / "src-tauri" / "Cargo.toml"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    meta = json.loads(result.stdout)
    packages = {item["id"]: item for item in meta["packages"]}
    reachable = {node["id"] for node in meta["resolve"]["nodes"]}
    rows = []
    for package_id in reachable:
        package = packages.get(package_id)
        if package is None or package["name"] == "client":
            continue
        rows.append(
            (
                package["name"],
                package["version"],
                package.get("license") or "UNKNOWN",
                package.get("repository") or package.get("homepage") or "",
            )
        )
    return rows


def npm_packages(directory: Path) -> list[tuple[str, str, str, str]]:
    rows = []
    if not directory.is_dir():
        return rows
    for pkg in directory.rglob("package.json"):
        if "node_modules" not in pkg.parts:
            continue
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = data.get("name")
        version = data.get("version")
        if not name or not version:
            continue
        license_value = data.get("license")
        if isinstance(license_value, dict):
            license_value = license_value.get("type")
        if not isinstance(license_value, str):
            licenses = data.get("licenses") or []
            license_value = " OR ".join(
                item.get("type", "")
                for item in licenses
                if isinstance(item, dict) and item.get("type")
            )
        license_value = license_value or "UNKNOWN"
        repository = data.get("repository")
        if isinstance(repository, dict):
            repository = repository.get("url")
        rows.append((name, version, license_value, repository or ""))
    return rows


def python_packages() -> list[tuple[str, str, str, str]]:
    rows = []
    for dist in distributions():
        meta = dist.metadata
        license_value = meta.get("License-Expression") or meta.get("License") or ""
        license_value = license_value.strip().splitlines()[0] if license_value else ""
        if not license_value:
            classifiers = [
                item.split("::")[-1].strip()
                for item in (meta.get_all("Classifier") or [])
                if item.startswith("License ::")
            ]
            license_value = " / ".join(sorted(set(classifiers))) or "UNKNOWN"
        rows.append(
            (
                meta.get("Name") or "unknown",
                dist.version or "unknown",
                license_value,
                meta.get("Home-page") or "",
            )
        )
    return rows


def add_section(
    lines: list[str],
    title: str,
    note: str,
    packages: list[tuple[str, str, str, str]],
) -> None:
    unique = {}
    for name, version, license_value, repository in packages:
        if name.lower() == "winapp-updater-server":
            continue
        unique[(name.lower(), version)] = (name, version, license_value, repository)
    rows = sorted(unique.values(), key=lambda item: (item[0].lower(), item[1]))
    lines.append(title)
    lines.append("=" * len(title))
    lines.append(note)
    lines.append("")
    for name, version, license_value, repository in rows:
        line = f"- {name} {version} — {license_value}"
        if repository:
            line += f" — {repository}"
        lines.append(line)
    lines.append("")
    counts = Counter(item[2] for item in rows)
    lines.append("License summary:")
    for license_value, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"  {count:4d}  {license_value}")
    lines.append("")


def main() -> int:
    lines = [
        "winapp-updater — Third-Party Notices",
        "Copyright (c) 2026 winapp-updater contributors",
        "",
        "This product is licensed under MIT OR Apache-2.0.",
        "It includes the third-party components listed below.",
        "",
        "Full license texts for the MIT, Apache-2.0, BSD, ISC, Zlib,",
        "Unicode and Mozilla Public License families are available at:",
        "  https://opensource.org/licenses/",
        "  https://www.apache.org/licenses/LICENSE-2.0",
        "  https://www.mozilla.org/MPL/2.0/",
        "",
        "Where a component ships its own NOTICE or license file, that file",
        "takes precedence. Package repositories are listed for source access.",
        "",
    ]
    add_section(
        lines,
        "Rust / Tauri client dependencies",
        "These crates may be linked into the Windows client.",
        rust_packages(),
    )
    add_section(
        lines,
        "Client frontend dependencies",
        "Production runtime is bundled into the client; development-only tools are included for completeness.",
        npm_packages(ROOT / "client" / "node_modules"),
    )
    add_section(
        lines,
        "Management console dependencies",
        "These packages are served by the management web console.",
        npm_packages(ROOT / "management" / "node_modules"),
    )
    add_section(
        lines,
        "Server Python dependencies",
        "These packages are installed in the server container, not shipped with the Windows client.",
        python_packages(),
    )
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    resources = ROOT / "client" / "src-tauri" / "resources"
    resources.mkdir(parents=True, exist_ok=True)
    for name in (
        "THIRD-PARTY-NOTICES.txt",
        "LICENSE-MIT",
        "LICENSE-APACHE",
        "NOTICE",
    ):
        (resources / name).write_text(
            (ROOT / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
