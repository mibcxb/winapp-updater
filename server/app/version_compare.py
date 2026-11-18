from __future__ import annotations

import re

_EXTRA_RE = re.compile(r"(alpha|beta|rc|pre|dev|预览)", re.IGNORECASE)
_NUM_RE = re.compile(r"\d+(?:[._-]\d+)*")


def parse_versions(raw: str) -> tuple[list[int], bool] | None:
    match = None
    for candidate in _NUM_RE.finditer(raw):
        if match is None or len(candidate.group(0)) > len(match.group(0)):
            match = candidate
    if match is None:
        return None
    nums = [int(part) for part in re.split(r"[._-]", match.group(0))]
    return nums, bool(_EXTRA_RE.search(raw))


def compare_versions(a: str, b: str) -> int:
    pa, pb = parse_versions(a), parse_versions(b)
    if pa is None or pb is None:
        raise ValueError("uncomparable versions")
    na, pre_a = pa
    nb, pre_b = pb
    width = max(len(na), len(nb))
    na = na + [0] * (width - len(na))
    nb = nb + [0] * (width - len(nb))
    if na != nb:
        return 1 if na > nb else -1
    if pre_a == pre_b:
        return 0
    return -1 if pre_a else 1
