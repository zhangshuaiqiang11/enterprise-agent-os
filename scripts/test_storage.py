import os
from uuid import uuid4
from urllib.request import urlopen
from packages.storage.client import create_storage_client

s3 = create_storage_client()

bucket = os.environ["MINIO_BUCKET"]

# 1. 检查并创建 Bucket
buckets = s3.list_buckets()["Buckets"]

if bucket not in [item["Name"] for item in buckets]:
    s3.create_bucket(Bucket=bucket)

print("1. Bucket ready:", bucket)

# 2. 模拟一个专利文档
file_id = str(uuid4())

object_key = f"tenant-a/uploads/{file_id}.txt"

content = "一种基于多 Agent 协作的智能专利查新系统"

# 3. 上传对象
s3.put_object(
    Bucket=bucket,
    Key=object_key,
    Body=content.encode("utf-8"),
    ContentType="text/plain; charset=utf-8",
)

print("2. Upload success:", object_key)

# 4. 读取对象
response = s3.get_object(
    Bucket=bucket,
    Key=object_key,
)

with response["Body"] as body:
    result = body.read().decode("utf-8")

print("3. Download success:", result)

assert result == content

# 5. 查询文件元数据
metadata = s3.head_object(
    Bucket=bucket,
    Key=object_key,
)

print("4. File size:", metadata["ContentLength"])
print("5. Content type:", metadata["ContentType"])

print("Storage smoke test passed.")


url = s3.generate_presigned_url(
    ClientMethod="get_object",
    Params={
        "Bucket": bucket,
        "Key": object_key,
    },
    ExpiresIn=300,
)

# 验证签名链接可以读取文件
with urlopen(url, timeout=10) as response:
    downloaded = response.read().decode("utf-8")

assert downloaded == content

print("6. Presigned URL test passed.")
