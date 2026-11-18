from __future__ import annotations

import base64
import json
from typing import Any

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey


def canonical_bytes(obj: Any) -> bytes:
    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: normalize(value[k]) for k in sorted(value)}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        return value

    return json.dumps(
        normalize(obj),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")


def payload_without_signature(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k != "signature"}


def sign_document(payload: dict, signing_key: SigningKey, key_id: str) -> dict:
    signed = dict(payload)
    signed.pop("signature", None)
    signature = signing_key.sign(canonical_bytes(signed)).signature
    signed["signature"] = {
        "alg": "ed25519",
        "key_id": key_id,
        "value": base64.b64encode(signature).decode("ascii"),
    }
    return signed


def verify_document(doc: dict, verify_key: VerifyKey, allowed_key_ids: set[str]) -> bool:
    signature = doc.get("signature")
    if not isinstance(signature, dict):
        return False
    if signature.get("alg") != "ed25519":
        return False
    key_id = signature.get("key_id")
    if not isinstance(key_id, str) or key_id not in allowed_key_ids:
        return False
    try:
        raw = base64.b64decode(signature["value"], validate=True)
        verify_key.verify(canonical_bytes(payload_without_signature(doc)), raw)
    except (BadSignatureError, KeyError, ValueError, TypeError):
        return False
    return True


def derive_test_key() -> SigningKey:
    return SigningKey(bytes([7]) * 32)
