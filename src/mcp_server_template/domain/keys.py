"""mcp-domain: key and bucket grammar shared by the store and object-store ports."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

from mcp_server_template.domain.errors import BadInputError

_SEGMENT = re.compile(r"[A-Za-z0-9._-]+")
_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


def validate_key(key: str) -> str:
    for segment in key.split("/"):
        if not _SEGMENT.fullmatch(segment) or segment in (".", ".."):
            raise BadInputError("key.invalid", key=key)
    return key


def with_prefix(keys: Iterable[str], prefix: str) -> list[str]:
    return sorted(key for key in keys if key.startswith(prefix))


def validate_bucket(bucket: str) -> str:
    if not _BUCKET.fullmatch(bucket):
        raise BadInputError("bucket.invalid", bucket=bucket)
    return bucket


def etag(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()
