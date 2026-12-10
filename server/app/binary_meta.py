from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import olefile
import pefile

from app.urlguard import DEFAULT_HASH_MAX_BYTES, download_to_temp

_VERSION_RE = re.compile(r"\d+(?:\.\d+){1,3}")
_OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")


@dataclass
class InstallerMeta:
    version: str | None
    product_name: str | None
    company: str | None
    kind: str | None
    sha256: str
    size: int
    final_url: str
    content_type: str
    source: str


def clean_version(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = _VERSION_RE.search(value.strip())
    return match.group(0) if match else None


def _decode(value: object) -> str | None:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore").strip() or None
    if isinstance(value, str):
        return value.strip() or None
    return None


def _pe_metadata(path: Path) -> tuple[str | None, str | None, str | None]:
    pe = pefile.PE(name=str(path), fast_load=True)
    try:
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
        )
    except Exception:  # noqa: BLE001 - malformed resource tables are common
        pass

    strings: dict[str, str] = {}
    for fileinfo in getattr(pe, "FileInfo", None) or []:
        for entry in fileinfo or []:
            for table in getattr(entry, "StringTable", None) or []:
                for key, value in (table.entries or {}).items():
                    name = _decode(key)
                    text = _decode(value)
                    if name and text:
                        strings.setdefault(name.lower(), text)

    version = clean_version(strings.get("fileversion")) or clean_version(
        strings.get("productversion")
    )
    if version is None:
        fixed = getattr(pe, "VS_FIXEDFILEINFO", None)
        if fixed:
            ms = fixed[0].dwFileVersionMS
            ls = fixed[0].dwFileVersionLS
            version = clean_version(
                f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
            )
    return version, strings.get("productname"), strings.get("companyname")


def _summary_value(buffer: bytes, offset: int, codepage: int) -> str | None:
    if offset + 4 > len(buffer):
        return None
    value_type = int.from_bytes(buffer[offset : offset + 4], "little")
    start = offset + 4
    if value_type == 0x1E:  # VT_LPSTR
        if start + 4 > len(buffer):
            return None
        length = int.from_bytes(buffer[start : start + 4], "little")
        raw = buffer[start + 4 : start + 4 + length].split(b"\x00", 1)[0]
        for encoding in (f"cp{codepage}", "utf-8", "cp1252", "gbk"):
            try:
                return raw.decode(encoding).strip() or None
            except (LookupError, UnicodeDecodeError):
                continue
        return None
    if value_type == 0x1F:  # VT_LPWSTR
        if start + 4 > len(buffer):
            return None
        length = int.from_bytes(buffer[start : start + 4], "little")
        raw = buffer[start + 4 : start + 4 + length * 2]
        return raw.decode("utf-16-le", errors="ignore").split("\x00", 1)[0].strip() or None
    return None


def parse_summary_information(buffer: bytes) -> dict[int, str]:
    """Parse the MSI SummaryInformation property set into {property_id: text}."""
    if len(buffer) < 48 or buffer[:2] != b"\xfe\xff":
        return {}
    sections = int.from_bytes(buffer[24:28], "little")
    if sections < 1:
        return {}
    section_offset = int.from_bytes(buffer[44:48], "little")
    if section_offset + 8 > len(buffer):
        return {}
    count = int.from_bytes(
        buffer[section_offset + 4 : section_offset + 8], "little"
    )
    entries: list[tuple[int, int]] = []
    position = section_offset + 8
    for _ in range(count):
        if position + 8 > len(buffer):
            break
        prop_id = int.from_bytes(buffer[position : position + 4], "little")
        value_offset = int.from_bytes(buffer[position + 4 : position + 8], "little")
        entries.append((prop_id, section_offset + value_offset))
        position += 8

    codepage = 1252
    for prop_id, offset in entries:
        if prop_id == 1 and offset + 6 <= len(buffer):
            value_type = int.from_bytes(buffer[offset : offset + 4], "little")
            if value_type == 2:
                codepage = int.from_bytes(
                    buffer[offset + 4 : offset + 6], "little", signed=True
                ) & 0xFFFF

    properties: dict[int, str] = {}
    for prop_id, offset in entries:
        if prop_id == 0:
            continue
        value = _summary_value(buffer, offset, codepage)
        if value:
            properties[prop_id] = value
    return properties


def _msi_metadata(path: Path) -> tuple[str | None, str | None, str | None]:
    with olefile.OleFileIO(str(path)) as ole:
        stream = ole.openstream("\x05SummaryInformation").read()
    props = parse_summary_information(stream)
    # PID 2 = product name, PID 3 = product version, PID 4 = manufacturer
    return clean_version(props.get(3)), props.get(2), props.get(4)


def detect_kind(head: bytes) -> str | None:
    if head.startswith(b"MZ"):
        return "exe"
    if head.startswith(_OLE_MAGIC):
        return "msi"
    return None


def probe_installer(
    url: str,
    allowed_hosts: list[str],
    max_bytes: int = DEFAULT_HASH_MAX_BYTES,
    fetch=download_to_temp,
) -> InstallerMeta:
    downloaded = fetch(url, allowed_hosts, max_bytes=max_bytes)
    path = downloaded.path
    version = product = company = None
    kind = None
    source = "none"
    try:
        with open(path, "rb") as handle:
            kind = detect_kind(handle.read(8))
        try:
            if kind == "exe":
                version, product, company = _pe_metadata(path)
                source = "pe"
            elif kind == "msi":
                version, product, company = _msi_metadata(path)
                source = "msi"
        except Exception:  # noqa: BLE001 - unreadable metadata stays unknown
            version = product = company = None
            source = "failed"
        return InstallerMeta(
            version=version,
            product_name=product,
            company=company,
            kind=kind,
            sha256=downloaded.sha256,
            size=downloaded.size,
            final_url=downloaded.final_url,
            content_type=downloaded.content_type,
            source=source,
        )
    finally:
        path.unlink(missing_ok=True)
