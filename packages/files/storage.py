"""文件存储服务：元数据进数据库，本体进 MinIO（S3 兼容）。

隔离靠 object_key 的租户前缀 + 下载前查元数据验租户；
下载发预签名 URL，应用不转发文件流。
"""

import os
import uuid

import boto3
from botocore.config import Config
from dotenv import load_dotenv

load_dotenv()

ALLOWED_CONTENT_TYPES = {
    "text/plain",
    "application/pdf",
    "image/png",
    "image/jpeg",
}
MAX_SIZE_BYTES = 20 * 1024 * 1024  # 20MB 上限


def _s3_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["MINIO_ENDPOINT"],
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        config=Config(signature_version="s3v4"),
    )


def build_object_key(tenant_id: str, file_id: str, filename: str) -> str:
    return f"tenants/{tenant_id}/files/{file_id}/{filename}"


def validate_upload(content_type: str, size_bytes: int) -> None:
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise ValueError(f"不允许的文件类型: {content_type}")
    if size_bytes > MAX_SIZE_BYTES:
        raise ValueError(f"文件过大: {size_bytes} > {MAX_SIZE_BYTES}")


def upload_bytes(tenant_id: str, filename: str, content_type: str, data: bytes) -> dict:
    validate_upload(content_type, len(data))
    file_id = str(uuid.uuid4())
    object_key = build_object_key(tenant_id, file_id, filename)
    _s3_client().put_object(
        Bucket=os.environ["MINIO_BUCKET"],
        Key=object_key,
        Body=data,
        ContentType=content_type,
    )
    return {
        "id": file_id,
        "tenant_id": tenant_id,
        "filename": filename,
        "object_key": object_key,
        "content_type": content_type,
        "size_bytes": len(data),
        "status": "ready",  # 本课简化：校验通过即 ready，扫描环节后续接
    }


def presigned_download_url(object_key: str, expires_seconds: int = 300) -> str:
    return _s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": os.environ["MINIO_BUCKET"], "Key": object_key},
        ExpiresIn=expires_seconds,
    )
