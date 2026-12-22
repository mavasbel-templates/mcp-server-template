"""mcp-infrastructure: ObjectStorePort (S3-shape) adapter on the file system.

The content type lives in a sidecar `<key>.meta.json`; keys with that suffix are rejected.
"""

from __future__ import annotations

import json
from pathlib import Path

from mcp_server_template.domain.errors import BadInputError, MissingError
from mcp_server_template.domain.keys import etag, validate_bucket, validate_key
from mcp_server_template.infrastructure.atomic import atomic_write

META_SUFFIX = ".meta.json"


class FileObjectStore:
    def __init__(self, root: Path) -> None:
        if not root.is_dir():
            raise MissingError("store.root_missing", path=str(root))
        self._root = root

    def _path(self, bucket: str, key: str) -> Path:
        if validate_key(key).endswith(META_SUFFIX):
            raise BadInputError("key.invalid", key=key)
        return self._root / validate_bucket(bucket) / key

    def put_object(self, bucket: str, key: str, body: bytes, content_type: str) -> str:
        path = self._path(bucket, key)
        atomic_write(path, body)
        meta = json.dumps({"content_type": content_type}).encode()
        atomic_write(path.with_name(path.name + META_SUFFIX), meta)
        return etag(body)

    def get_object(self, bucket: str, key: str) -> tuple[bytes, str, str]:
        path = self._path(bucket, key)
        try:
            body = path.read_bytes()
            meta = json.loads(path.with_name(path.name + META_SUFFIX).read_bytes())
        except FileNotFoundError as error:
            raise MissingError("object.missing", bucket=bucket, key=key) from error
        return body, str(meta["content_type"]), etag(body)
