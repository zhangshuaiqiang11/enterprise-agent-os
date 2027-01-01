"""Back up current S3 objects and restore only to an empty drill bucket."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from packages.storage.client import create_storage_client
from packages.storage.file_security import get_default_bucket


def backup(client, bucket, directory):
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    rows = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            key = item["Key"]
            # Filenames never contain the untrusted object key.
            name = hashlib.sha256(key.encode()).hexdigest()
            response = client.get_object(Bucket=bucket, Key=key)
            digest, size = hashlib.sha256(), 0
            fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "wb") as out:
                    for chunk in response["Body"].iter_chunks(chunk_size=65536):
                        digest.update(chunk)
                        size += len(chunk)
                        out.write(chunk)
            finally:
                response["Body"].close()
            if size != response["ContentLength"]:
                raise ValueError("对象长度变化，备份未完成")
            rows.append({"key": key, "file": name, "sha256": digest.hexdigest(), "size": size,
                         "content_type": response.get("ContentType", "application/octet-stream")})
    fd = os.open(directory / "manifest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump({"source_bucket": bucket, "objects": rows}, out, ensure_ascii=False)
    return len(rows)


def restore(client, bucket, directory, source_bucket):
    if not bucket.startswith("agentos-drill-") or bucket == source_bucket:
        raise ValueError("只允许恢复到独立的 agentos-drill- 桶")
    listing = client.list_objects_v2(Bucket=bucket, MaxKeys=1)
    if listing.get("KeyCount", 0) or listing.get("Contents"):
        raise ValueError("目标桶非空，拒绝覆盖")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["source_bucket"] == bucket:
        raise ValueError("禁止恢复到源桶")
    # Verify the entire archive before writing any objects.
    keys = [row["key"] for row in manifest["objects"]]
    if len(keys) != len(set(keys)):
        raise ValueError("备份清单包含重复对象")
    for row in manifest["objects"]:
        name = hashlib.sha256(row["key"].encode()).hexdigest()
        if row["file"] != name:
            raise ValueError("备份文件名无效")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("备份文件无效")
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        if path.stat().st_size != row["size"] or h.hexdigest() != row["sha256"]:
            raise ValueError("备份校验失败")
    for row in manifest["objects"]:
        with (directory / row["file"]).open("rb") as f:
            client.put_object(Bucket=bucket, Key=row["key"], Body=f, ContentLength=row["size"],
                              ContentType=row["content_type"], IfNoneMatch="*")
    return len(manifest["objects"])


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("backup")
    b.add_argument("directory", type=Path)
    r = sub.add_parser("restore")
    r.add_argument("directory", type=Path)
    r.add_argument("--bucket", required=True)
    r.add_argument("--confirm-bucket", required=True)
    args = p.parse_args()
    client = create_storage_client()
    source = get_default_bucket()
    if args.action == "backup":
        count = backup(client, source, args.directory)
    else:
        if args.bucket != args.confirm_bucket:
            p.error("请确认独立恢复桶名称")
        count = restore(client, args.bucket, args.directory, source)
    print("已处理对象数", count)


if __name__ == "__main__":
    main()
