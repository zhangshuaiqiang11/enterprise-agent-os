import os

import boto3
from botocore.config import Config
from dotenv import load_dotenv

load_dotenv()


def create_storage_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["MINIO_ENDPOINT"],
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        region_name="us-east-1",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=10,
            retries={
                "mode": "standard",
                "total_max_attempts": 3,
            },
        ),
    )
