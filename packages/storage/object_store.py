from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import io
import os
from pathlib import Path
import tempfile
from threading import Lock
from typing import Protocol

from botocore.exceptions import ClientError

from packages.runtime.data_dir import offline_objects_dir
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
    """内存版 ObjectStore，供单元/安全/故障测试使用，无需外部 MinIO。"""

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


class FilesystemObjectStore:
    """Explicit local-development storage. Keys never become filesystem paths."""

    def __init__(self, root: Path, bucket: str):
        self.root = root
        self.bucket = bucket

    def ensure_bucket(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256((self.bucket + "\0" + key).encode()).hexdigest()
        return self.root / digest

    def put_bytes(self, key: str, data: bytes, content_type: str) -> StoredObject:
        self.ensure_bucket()
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(data)
                f.flush()
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, self._path(key))
        finally:
            temp.unlink(missing_ok=True)
        return StoredObject(self.bucket, key, hashlib.sha256(data).hexdigest(), len(data))

    def iter_bytes(self, key: str, chunk_size: int = STREAM_CHUNK_BYTES) -> Iterator[bytes]:
        with self._path(key).open("rb") as f:
            while chunk := f.read(chunk_size):
                yield chunk

    def read_bytes(self, key: str) -> bytes:
        return b"".join(self.iter_bytes(key))

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


_default_store: ObjectStore | None = None
_store_lock = Lock()


@lru_cache(maxsize=1)
def get_coding_object_store() -> MinioObjectStore:
    """Coding deliverables require a private MinIO bucket, including offline UI sessions."""
    return MinioObjectStore(bucket=os.getenv("CODING_ARTIFACT_BUCKET", "agent-os-coding"))


def get_object_store() -> ObjectStore:
    global _default_store
    if _default_store is None:
        with _store_lock:
            if _default_store is None:
                backend = os.getenv("OBJECT_STORE_BACKEND", "minio")
                if backend == "filesystem":
                    _default_store = FilesystemObjectStore(
                        Path(os.getenv("LOCAL_OBJECT_STORE_DIR") or str(offline_objects_dir())),
                        get_default_bucket(),
                    )
                elif backend == "minio":
                    _default_store = MinioObjectStore()
                else:
                    raise ValueError("Unknown OBJECT_STORE_BACKEND")
    return _default_store
