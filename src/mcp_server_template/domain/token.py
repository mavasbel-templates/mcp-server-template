"""mcp-domain: HS256 JWT verification with the standard library only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from mcp_server_template.domain.errors import BadInputError, ComplianceError


def _decode(segment: str) -> bytes:
    # Extra padding is ignored by the decoder, so "==" covers every valid length.
    return base64.urlsafe_b64decode(segment + "==")


def _object(segment: str) -> dict[str, Any]:
    document = json.loads(_decode(segment))
    if not isinstance(document, dict):
        raise BadInputError("token.malformed")
    return document


def verify_hs256(token: str, key: bytes, issuer: str, audience: str, now: float) -> dict[str, Any]:
    segments = token.split(".")
    if len(segments) != 3:
        raise BadInputError("token.malformed")
    try:
        header, claims = _object(segments[0]), _object(segments[1])
        signature = _decode(segments[2])
    except ValueError as error:
        raise BadInputError("token.malformed") from error
    if header.get("alg") != "HS256":
        raise ComplianceError("token.bad_alg")
    signed = f"{segments[0]}.{segments[1]}".encode()
    if not hmac.compare_digest(hmac.new(key, signed, hashlib.sha256).digest(), signature):
        raise ComplianceError("token.bad_signature")
    expiry, not_before = claims.get("exp"), claims.get("nbf", now)
    if not isinstance(expiry, int | float) or not isinstance(not_before, int | float):
        raise BadInputError("token.malformed")
    if now >= expiry:
        raise ComplianceError("token.expired")
    if now < not_before:
        raise ComplianceError("token.not_yet_valid")
    if claims.get("iss") != issuer:
        raise ComplianceError("token.bad_issuer")
    audiences = claims.get("aud")
    if audience not in (audiences if isinstance(audiences, list) else [audiences]):
        raise ComplianceError("token.bad_audience")
    return claims
