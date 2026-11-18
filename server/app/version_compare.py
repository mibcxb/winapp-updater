from __future__ import annotations

import re

_PRE_RANK = {"dev": 0, "pre": 1, "预览": 1, "alpha": 2, "beta": 3, "rc": 4}
_RELEASE_RANK = 5
_PRE_RE = re.compile(r"(dev|pre|alpha|beta|rc|预览)", re.IGNORECASE)
_PRE_NUM_RE = re.compile(r"\d+")
_NUM_RE = re.compile(r"\d+(?:[._-]\d+)*")


def _pre_info(raw: str) -> tuple[int, int] | None:
    match = _PRE_RE.search(raw)
    if match is None:
        return None
    rank = _PRE_RANK[match.group(1).lower()]
    number_match = _PRE_NUM_RE.search(raw[match.end() :])
    number = int(number_match.group(0)) if number_match else 0
    return rank, number


def parse_versions(raw: str) -> tuple[list[int], bool] | None:
    match = None
    for candidate in _NUM_RE.finditer(raw):
        if match is None or len(candidate.group(0)) > len(match.group(0)):
            match = candidate
    if match is None:
        return None
    nums = [int(part) for part in re.split(r"[._-]", match.group(0))]
    return nums, _pre_info(raw) is not None


def compare_versions(a: str, b: str) -> int:
    pa, pb = parse_versions(a), parse_versions(b)
    if pa is None or pb is None:
        raise ValueError("uncomparable versions")
    na, _ = pa
    nb, _ = pb
    width = max(len(na), len(nb))
    na = na + [0] * (width - len(na))
    nb = nb + [0] * (width - len(nb))
    if na != nb:
        return 1 if na > nb else -1

    pre_a = _pre_info(a)
    pre_b = _pre_info(b)
    rank_a = pre_a[0] if pre_a else _RELEASE_RANK
    rank_b = pre_b[0] if pre_b else _RELEASE_RANK
    if rank_a != rank_b:
        return 1 if rank_a > rank_b else -1
    if pre_a is None:
        return 0
    if pre_a[1] == pre_b[1]:
        return 0
    return 1 if pre_a[1] > pre_b[1] else -1
