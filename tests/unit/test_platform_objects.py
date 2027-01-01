import io
import pytest
from scripts.platform_objects import backup, restore


class Body:
    def __init__(self, value):
        self.value = value

    def iter_chunks(self, chunk_size):
        yield self.value

    def close(self):
        pass


class Storage:
    def __init__(self):
        self.objects = {("source", "../example.txt"): b"hello"}

    def get_paginator(self, name):
        return self

    def paginate(self, Bucket):
        yield {"Contents": [{"Key": key} for bucket,key in self.objects if bucket == Bucket]}

    def get_object(self, Bucket, Key):
        value = self.objects[Bucket, Key]
        return {"Body": Body(value), "ContentLength": len(value), "ContentType": "text/plain"}

    def list_objects_v2(self, Bucket, MaxKeys):
        return {"KeyCount": sum(bucket == Bucket for bucket,_ in self.objects)}

    def put_object(self, Bucket, Key, Body, ContentLength, ContentType, IfNoneMatch):
        assert IfNoneMatch == "*" and (Bucket, Key) not in self.objects
        self.objects[Bucket, Key] = Body.read()


def test_object_backup_restore_integrity_and_guards(tmp_path):
    store = Storage()
    folder = tmp_path / "backup"
    assert backup(store, "source", folder) == 1
    with pytest.raises(ValueError):
        restore(store, "source", folder, "source")
    assert restore(store, "agentos-drill-test", folder, "source") == 1
    assert store.objects["agentos-drill-test", "../example.txt"] == b"hello"
    with pytest.raises(ValueError):
        restore(store, "agentos-drill-test", folder, "source")
    payload = next(p for p in folder.iterdir() if p.name != "manifest.json")
    payload.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        restore(store, "agentos-drill-other", folder, "source")
