"""Celery 应用：Broker 和 Result Backend 都用本地 Redis。

Broker = 任务邮箱，API 把任务单扔进去；
Worker = 干活的进程，从邮箱领单；
Result Backend = 结果柜，干完把结果存进去供查询。
"""

import os

from celery import Celery
from dotenv import load_dotenv

load_dotenv()

_redis_port = os.getenv("REDIS_PORT", "16379")
_redis_password = os.getenv("REDIS_PASSWORD", "")
_auth = f":{_redis_password}@" if _redis_password else ""
_redis_url = f"redis://{_auth}127.0.0.1:{_redis_port}"

celery_app = Celery(
    "enterprise_agent_os",
    broker=f"{_redis_url}/0",  # 0 号库放任务队列
    backend=f"{_redis_url}/1",  # 1 号库放任务结果，分开不打架
    include=["packages.tasks.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    task_track_started=True,  # 能查到 STARTED 状态，不只是 PENDING/SUCCESS
    task_acks_late=True,  # Worker 干完才确认，崩了任务能被重新领走
)
