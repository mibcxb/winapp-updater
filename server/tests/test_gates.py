import pytest

from app.extract import Candidate
from app.gates import evaluate
from app.urlguard import HashInfo, HeadInfo, UrlRejected
from app.version_compare import compare_versions


def cand(**kw):
    base = {
        "version": "2.0",
        "release_date": None,
        "download_url": "https://demo.com/a.exe",
        "arch": "x64",
        "kind": "exe",
        "size": 100,
        "confidence": 0.9,
        "source_url": "https://demo.com/download",
        "evidence_quote": "2.0",
    }
    base.update(kw)
    return Candidate(**base)


def ok_validate(url, hosts):
    return url


def ok_head(url, hosts, **kw):
    return HeadInfo(content_type="application/octet-stream", content_length=100, final_url=url)


def html_head(url, hosts, **kw):
    return HeadInfo(content_type="text/html", content_length=1000, final_url=url)


def msdos_head(url, hosts, **kw):
    return HeadInfo(
        content_type="application/x-msdos-program",
        content_length=100,
        final_url=url,
    )


def empty_head(url, hosts, **kw):
    return HeadInfo(content_type="", content_length=100, final_url=url)


def reject(url, hosts):
    raise UrlRejected("bad host")


def ok_digest(url, hosts, **kw):
    return HashInfo(
        sha256="a" * 64,
        size=100,
        content_type="application/octet-stream",
        final_url=url,
    )


def test_pass_produces_direct_download():
    out = evaluate(cand(), "1.0", ["demo.com"], 2, 2, validate=ok_validate, head=ok_head)
    assert out.publish is True
    assert out.download_type == "direct"
    assert out.status == "active"


def test_source_host_mismatch_blocks_publish():
    out = evaluate(cand(), "1.0", ["demo.com"], 2, 2, validate=reject, head=ok_head)
    assert out.publish is False
    assert "G1" in " ".join(out.reasons)


def test_direct_download_records_head_size_and_hash():
    out = evaluate(
        cand(size=999),
        "1.0",
        ["demo.com"],
        2,
        2,
        validate=ok_validate,
        head=ok_head,
        digest=ok_digest,
    )
    assert out.download_type == "direct"
    assert out.size == 100
    assert out.sha256 == "a" * 64


def test_probed_hash_is_used_without_downloading_again():
    calls = []

    def digest(url, hosts, **kw):
        calls.append(url)
        return HashInfo(
            sha256="b" * 64, size=1, content_type="application/octet-stream", final_url=url
        )

    out = evaluate(
        cand(size=123, sha256="a" * 64),
        "1.0",
        ["demo.com"],
        2,
        2,
        validate=ok_validate,
        head=ok_head,
        digest=digest,
    )
    assert out.download_type == "direct"
    assert out.sha256 == "a" * 64
    assert out.size == 123
    assert not calls
    assert "G4 hash from binary probe" in out.reasons


def test_hash_failure_keeps_direct_download():
    def bad_digest(url, hosts, **kw):
        raise UrlRejected("hash boom")

    out = evaluate(
        cand(),
        "1.0",
        ["demo.com"],
        2,
        2,
        validate=ok_validate,
        head=ok_head,
        digest=bad_digest,
    )
    assert out.publish is True
    assert out.download_type == "direct"
    assert out.sha256 is None
    assert any("hash" in reason.lower() for reason in out.reasons)


def test_landing_download_is_not_hashed():
    calls = []

    def digest(url, hosts, **kw):
        calls.append(url)
        return "a" * 64

    out = evaluate(
        cand(),
        "1.0",
        ["demo.com"],
        2,
        2,
        validate=ok_validate,
        head=html_head,
        digest=digest,
    )
    assert out.download_type == "landing"
    assert not calls


def test_msdos_program_is_treated_as_direct_download():
    out = evaluate(
        cand(), "1.0", ["demo.com"], 2, 2, validate=ok_validate, head=msdos_head
    )
    assert out.publish is True
    assert out.download_type == "direct"
    assert out.status == "active"


def test_html_file_falls_back_to_landing():
    out = evaluate(cand(), "1.0", ["demo.com"], 2, 2, validate=ok_validate, head=html_head)
    assert out.publish is True
    assert out.download_type == "landing"
    assert out.status == "landing"


def test_empty_content_type_falls_back_to_landing():
    out = evaluate(cand(), "1.0", ["demo.com"], 2, 2, validate=ok_validate, head=empty_head)
    assert out.publish is True
    assert out.download_type == "landing"
    assert out.status == "landing"


def test_version_regression_marks_stale():
    out = evaluate(
        cand(version="1.0"), "2.0", ["demo.com"], 2, 2, validate=ok_validate, head=ok_head
    )
    assert out.publish is False
    assert out.status == "stale"


def test_version_regression_takes_precedence_over_pending_hits():
    out = evaluate(
        cand(version="1.0"), "2.0", ["demo.com"], 2, 1, validate=ok_validate, head=ok_head
    )
    assert out.publish is False
    assert out.status == "stale"
    assert "G5" in " ".join(out.reasons)
    assert "G6" not in " ".join(out.reasons)


def test_uncomparable_versions_do_not_publish():
    out = evaluate(
        cand(version="build-latest"),
        "2026.11",
        ["demo.com"],
        2,
        2,
        validate=ok_validate,
        head=ok_head,
    )
    assert out.publish is False
    assert out.status == "stale"


def test_requires_consecutive_hits():
    out = evaluate(cand(), "1.0", ["demo.com"], 2, 1, validate=ok_validate, head=ok_head)
    assert out.publish is False


def test_missing_version_is_landing():
    out = evaluate(
        cand(version=None, download_url=None),
        None,
        ["demo.com"],
        2,
        2,
        validate=ok_validate,
        head=ok_head,
    )
    assert out.publish is True
    assert out.download_type == "landing"


def test_missing_version_still_requires_consecutive_hits():
    out = evaluate(
        cand(version=None, download_url=None),
        None,
        ["demo.com"],
        2,
        1,
        validate=ok_validate,
        head=ok_head,
    )
    assert out.publish is False


def test_missing_evidence_blocks_publish():
    out = evaluate(
        cand(evidence_quote=""), None, ["demo.com"], 2, 2, validate=ok_validate, head=ok_head
    )
    assert out.publish is False


def test_prerelease_numbers_order_ascending():
    assert compare_versions("1.0-alpha5", "1.0-alpha6") < 0


def test_prerelease_marker_ranks():
    assert compare_versions("1.0-beta", "1.0-alpha") > 0


def test_rc_is_lower_than_release():
    assert compare_versions("1.0-rc1", "1.0") < 0


def test_padded_numeric_versions_are_equal():
    assert compare_versions("1.2.0", "1.2") == 0


def test_uncomparable_versions_raise():
    with pytest.raises(ValueError):
        compare_versions("build-latest", "2026.11")
