import base64

import pytest

from app.sign import canonical_bytes, derive_test_key, sign_document, verify_document


def test_canonical_bytes_sorts_keys_and_compacts():
    assert canonical_bytes({"b": 1, "a": {"d": 2, "c": 3}}) == b'{"a":{"c":3,"d":2},"b":1}'


def test_canonical_bytes_keeps_unicode():
    assert canonical_bytes({"名": "值"}) == '{"名":"值"}'.encode()


def test_sign_and_verify_roundtrip():
    key = derive_test_key()
    doc = sign_document(
        {"schema_version": 1, "generated_at": "2026-11-18T08:00:00Z"}, key, "test-2026-11"
    )
    assert doc["signature"]["alg"] == "ed25519"
    assert base64.b64decode(doc["signature"]["value"])
    assert verify_document(doc, key.verify_key, {"test-2026-11"}) is True


def test_verify_rejects_tampering():
    key = derive_test_key()
    doc = sign_document({"stats": {"apps": 1}}, key, "test-2026-11")
    doc["stats"]["apps"] = 2
    assert verify_document(doc, key.verify_key, {"test-2026-11"}) is False


def test_verify_rejects_unknown_key_id():
    key = derive_test_key()
    doc = sign_document({"a": 1}, key, "rotated-2027-01")
    assert verify_document(doc, key.verify_key, {"test-2026-11"}) is False


def test_verify_rejects_missing_signature():
    assert verify_document({"a": 1}, derive_test_key().verify_key, {"test-2026-11"}) is False


def test_verify_rejects_non_string_key_id():
    key = derive_test_key()
    doc = sign_document({"a": 1}, key, "test-2026-11")
    doc["signature"]["key_id"] = ["test-2026-11"]
    assert verify_document(doc, key.verify_key, {"test-2026-11"}) is False


def test_verify_rejects_malformed_base64():
    key = derive_test_key()
    doc = sign_document({"a": 1}, key, "test-2026-11")
    doc["signature"]["value"] = "not-base64!!"
    assert verify_document(doc, key.verify_key, {"test-2026-11"}) is False


def test_sign_document_rejects_non_finite_numbers():
    key = derive_test_key()
    with pytest.raises(ValueError):
        sign_document({"value": float("nan")}, key, "test-2026-11")
