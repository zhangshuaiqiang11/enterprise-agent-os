from collections.abc import Iterator
from dataclasses import dataclass
import hashlib
import io
from threading import Lock
from typing import Protocol

from botocore.exceptions import ClientError

from packages.storage.client import create_storage_client
from packages.storage.file_security import get_default_bucket

STREAM_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True)
class StoredObject:
    bucket: str
    key: str
    etag: str | None
    size_bytes: int


class ObjectStore(Protocol):
    bucket: str

    def ensure_bucket(self) -> None: ...

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject: ...

    def iter_bytes(self, key: str, chunk_size: int = STREAM_CHUNK_BYTES) -> Iterator[bytes]: ...

    def read_bytes(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...


class MinioObjectStore:
    def __init__(self, client=None, bucket: str | None = None):
        self.client = client or create_storage_client()
        self.bucket = bucket or get_default_bucket()
        self._ready = False
        self._lock = Lock()

    def ensure_bucket(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            try:
                self.client.head_bucket(Bucket=self.bucket)
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code in ("404", "NoSuchBucket", "NotFound"):
                    self.client.create_bucket(Bucket=self.bucket)
                else:
                    raise
            self._ready = True

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject:
        self.ensure_bucket()
        resp = self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=io.BytesIO(data),
            ContentLength=len(data),
            ContentType=content_type,
        )
        etag = resp.get("ETag")
        if isinstance(etag, str):
            etag = etag.strip('"')
        return StoredObject(
            bucket=self.bucket,
            key=key,
            etag=etag,
            size_bytes=len(data),
        )

    def iter_bytes(self, key: str, chunk_size: int = STREAM_CHUNK_BYTES) -> Iterator[bytes]:
        resp = self.client.get_object(Bucket=self.bucket, Key=key)
        body = resp["Body"]
        try:
            for chunk in body.iter_chunks(chunk_size=chunk_size):
                if chunk:
                    yield chunk
        finally:
            body.close()

    def read_bytes(self, key: str) -> bytes:
        buf = bytearray()
        for chunk in self.iter_bytes(key):
            buf.extend(chunk)
        return bytes(buf)

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)


class MemoryObjectStore:
    """In-memory ObjectStore for unit/security/fault tests without external MinIO."""

    def __init__(self, bucket: str = "test-bucket"):
        self.bucket = bucket
        self._objects: dict[str, tuple[bytes, str]] = {}
        self._lock = Lock()

    def ensure_bucket(self) -> None:
        return None

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject:
        with self._lock:
            self._objects[key] = (bytes(data), content_type)
        return StoredObject(
            bucket=self.bucket,
            key=key,
            etag=hashlib.md5(data, usedforsecurity=False).hexdigest(),
            size_bytes=len(data),
        )

    def iter_bytes(self, key: str, chunk_size: int = STREAM_CHUNK_BYTES) -> Iterator[bytes]:
        with self._lock:
            item = self._objects.get(key)
        if item is None:
            raise FileNotFoundError(key)
        payload, _ = item
        for offset in range(0, len(payload), chunk_size):
            yield payload[offset : offset + chunk_size]

    def read_bytes(self, key: str) -> bytes:
        with self._lock:
            item = self._objects.get(key)
        if item is None:
            raise FileNotFoundError(key)
        return item[0]

    def delete(self, key: str) -> None:
        with self._lock:
            self._objects.pop(key, None)

    def keys(self) -> list[str]:
        with self._lock:
            return sorted(self._objects.keys())


_default_store: MinioObjectStore | None = None
_store_lock = Lock()


def get_object_store() -> ObjectStore:
    global _default_store
    if _default_store is None:
        with _store_lock:
            if _default_store is None:
                _default_store = MinioObjectStore()
    return _default_store
