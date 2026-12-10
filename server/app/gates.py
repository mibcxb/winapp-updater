from __future__ import annotations

from dataclasses import dataclass, field

from app.extract import Candidate
from app.urlguard import DEFAULT_HASH_MAX_BYTES, UrlRejected, head_check, validate_url
from app.version_compare import compare_versions

ALLOWED_CONTENT_TYPES = {
    "application/octet-stream",
    "application/x-msdownload",
    "application/x-msdos-program",
    "application/x-msi",
    "application/vnd.microsoft.portable-executable",
}


@dataclass
class GateOutcome:
    publish: bool
    status: str
    download_type: str
    reasons: list[str] = field(default_factory=list)
    persist: bool = True
    size: int | None = None
    sha256: str | None = None


def evaluate(
    candidate: Candidate,
    previous_version: str | None,
    official_hosts: list[str],
    required_hits: int,
    hits: int,
    validate=validate_url,
    head=head_check,
    digest=None,
    max_hash_bytes: int = DEFAULT_HASH_MAX_BYTES,
    trust_hash: bool = False,
) -> GateOutcome:
    reasons: list[str] = []
    download_type = "landing"
    size: int | None = None
    sha256: str | None = None

    try:
        validate(candidate.source_url, official_hosts)
    except UrlRejected as exc:
        reasons.append(f"G1 source host: {exc}")
        return GateOutcome(False, "stale", "landing", reasons, persist=False)
    if candidate.download_url:
        try:
            validate(candidate.download_url, official_hosts)
        except UrlRejected as exc:
            reasons.append(f"G1/G3 download url: {exc}")
            return GateOutcome(False, "stale", "landing", reasons, persist=False)

    if not candidate.evidence_quote:
        reasons.append("G7 missing evidence quote")
        return GateOutcome(False, "stale", "landing", reasons, persist=False)

    if candidate.version is None:
        if hits < required_hits:
            reasons.append(f"G6 needs {required_hits} consecutive hits, have {hits}")
            return GateOutcome(False, "landing", "landing", reasons)
        return GateOutcome(True, "landing", "landing", reasons + ["G5 no version found"])

    if previous_version:
        try:
            regression = compare_versions(candidate.version, previous_version) < 0
        except ValueError:
            reasons.append(f"G5 uncomparable {previous_version} vs {candidate.version}")
            return GateOutcome(False, "stale", "landing", reasons, persist=False)
        if regression:
            reasons.append(f"G5 version regression {previous_version} -> {candidate.version}")
            return GateOutcome(False, "stale", "landing", reasons, persist=False)

    if hits < required_hits:
        reasons.append(f"G6 needs {required_hits} consecutive hits, have {hits}")
        return GateOutcome(False, "landing", "landing", reasons)

    if candidate.download_url:
        try:
            info = head(
                candidate.download_url,
                official_hosts,
                allow_public_redirects=trust_hash,
            )
        except UrlRejected as exc:
            reasons.append(f"G4 head failed: {exc}")
            return GateOutcome(True, "landing", "landing", reasons)
        content_type = (info.content_type or "").lower()
        if content_type in ALLOWED_CONTENT_TYPES:
            download_type = "direct"
            if info.content_length is not None and info.content_length > 0:
                size = info.content_length
            reasons.append("G4 direct file ok")
        else:
            reasons.append(f"G4 content-type {content_type} -> landing")

    if candidate.kind is None and download_type == "direct":
        reasons.append("G4 unknown file kind -> landing")
        download_type = "landing"
    elif download_type == "direct" and candidate.sha256 and candidate.size:
        sha256 = candidate.sha256
        size = candidate.size
        reasons.append("G4 hash from binary probe")
    elif download_type == "direct" and digest is not None:
        try:
            hashed = digest(
                candidate.download_url,
                official_hosts,
                max_bytes=max_hash_bytes,
                allow_public_redirects=trust_hash,
            )
        except UrlRejected as exc:
            reasons.append(f"G4 hash failed: {exc}")
            if trust_hash:
                reasons.append("G4 hash-trust redirect unavailable -> landing")
                download_type = "landing"
        else:
            sha256 = hashed.sha256
            if hashed.size > 0:
                size = hashed.size
            reasons.append("G4 hash computed")

    status = "active" if download_type == "direct" else "landing"
    return GateOutcome(True, status, download_type, reasons, size=size, sha256=sha256)
