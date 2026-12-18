from typing import ClassVar

from app import binary_meta
from app.binary_meta import (
    clean_version,
    parse_summary_information,
    probe_installer,
)
from app.urlguard import TempDownload


def test_clean_version_keeps_numeric_version():
    assert clean_version("1.2.3.4") == "1.2.3.4"
    assert clean_version("7.2.5 (51704)") == "7.2.5"
    assert clean_version("Version 2026.3.1 build") == "2026.3.1"
    assert clean_version("no digits") is None


def _summary_stream(properties: dict[int, bytes]) -> bytes:
    codepage = 1252
    count = len(properties) + 1
    header = bytearray(48)
    header[0:2] = b"\xfe\xff"
    header[24:28] = (1).to_bytes(4, "little")
    header[44:48] = (48).to_bytes(4, "little")

    entry_bytes = bytearray()
    entry_bytes += (1).to_bytes(4, "little")
    entry_bytes += (0).to_bytes(4, "little")
    values = bytearray()
    value_offsets: dict[int, int] = {}

    value_offsets[1] = 0
    values += (2).to_bytes(4, "little") + codepage.to_bytes(2, "little") + b"\x00\x00"
    for prop_id, raw in properties.items():
        value_offsets[prop_id] = len(values)
        values += (0x1E).to_bytes(4, "little")
        values += (len(raw) + 1).to_bytes(4, "little")
        values += raw + b"\x00"
        while len(values) % 4:
            values += b"\x00"
        entry_bytes += prop_id.to_bytes(4, "little")
        entry_bytes += (8 + count * 8 + value_offsets[prop_id]).to_bytes(4, "little")

    section = bytearray()
    section += (0).to_bytes(4, "little")
    section += count.to_bytes(4, "little")
    section += entry_bytes
    section += values
    body = header + section
    body[48:52] = len(section).to_bytes(4, "little")
    return bytes(body)


def test_parse_summary_information_reads_product_version():
    stream = _summary_stream({2: b"Demo App", 3: b"2.4.1", 4: b"Demo Inc."})
    props = parse_summary_information(stream)
    assert props[2] == "Demo App"
    assert props[3] == "2.4.1"
    assert props[4] == "Demo Inc."


def test_pe_metadata_reads_string_table(monkeypatch):
    class Table:
        entries: ClassVar[dict[bytes, bytes]] = {
            b"FileVersion": b"1.2.3.4",
            b"ProductVersion": b"1.2.3",
            b"ProductName": b"Demo",
            b"CompanyName": b"Demo Inc.",
        }

    class Entry:
        StringTable: ClassVar[list[Table]] = [Table()]

    class FakePe:
        FileInfo: ClassVar[list[list[Entry]]] = [[Entry()]]
        VS_FIXEDFILEINFO: ClassVar[list[object]] = []

        def parse_data_directories(self, directories):
            return None

    monkeypatch.setattr(binary_meta.pefile, "PE", lambda name, fast_load: FakePe())
    version, product, company = binary_meta._pe_metadata(b"MZ")
    assert version == "1.2.3.4"
    assert product == "Demo"
    assert company == "Demo Inc."


def test_probe_installer_returns_metadata(tmp_path, monkeypatch):
    def fake_fetch(url, hosts, max_bytes):
        path = tmp_path / "demo.exe"
        path.write_bytes(b"MZ" + b"\x00" * 10)
        return TempDownload(
            path=path,
            size=12,
            sha256="a" * 64,
            content_type="application/octet-stream",
            final_url=url,
        )

    monkeypatch.setattr(
        binary_meta,
        "_pe_metadata",
        lambda path: ("3.2.1", "Demo", "Demo Inc."),
    )
    meta = probe_installer("https://demo.com/demo.exe", ["demo.com"], fetch=fake_fetch)
    assert meta.version == "3.2.1"
    assert meta.kind == "exe"
    assert meta.size == 12
    assert meta.source == "pe"
    assert meta.sha256 == "a" * 64
    assert not (tmp_path / "demo.exe").exists()


def test_probe_installer_marks_unreadable_metadata(tmp_path, monkeypatch):
    def fake_fetch(url, hosts, max_bytes):
        path = tmp_path / "broken.exe"
        path.write_bytes(b"MZ" + b"\x00" * 10)
        return TempDownload(
            path=path,
            size=12,
            sha256="b" * 64,
            content_type="application/octet-stream",
            final_url=url,
        )

    def broken(path):
        raise ValueError("bad pe")

    monkeypatch.setattr(binary_meta, "_pe_metadata", broken)
    meta = probe_installer("https://demo.com/demo.exe", ["demo.com"], fetch=fake_fetch)
    assert meta.version is None
    assert meta.source == "failed"
    assert not (tmp_path / "broken.exe").exists()
