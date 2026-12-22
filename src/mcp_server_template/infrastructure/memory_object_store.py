"""mcp-infrastructure: ObjectStorePort (S3-shape) adapter held in process memory."""

from __future__ import annotations

from mcp_server_template.domain.errors import MissingError
from mcp_server_template.domain.keys import etag, validate_bucket, validate_key


class MemoryObjectStore:
    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], tuple[bytes, str]] = {}

    def put_object(self, bucket: str, key: str, body: bytes, content_type: str) -> str:
        self._objects[(validate_bucket(bucket), validate_key(key))] = (body, content_type)
        return etag(body)

    def get_object(self, bucket: str, key: str) -> tuple[bytes, str, str]:
        try:
            body, content_type = self._objects[(validate_bucket(bucket), validate_key(key))]
        except KeyError as error:
            raise MissingError("object.missing", bucket=bucket, key=key) from error
        return body, content_type, etag(body)
