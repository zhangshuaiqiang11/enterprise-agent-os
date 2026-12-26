"""Agent 执行任务：执行前后回写 agent_runs 状态。"""

import os
import time

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from packages.tasks.celery_app import celery_app

load_dotenv()

# Worker 是同步进程，用同步引擎回写状态
_sync_engine = create_engine(
    "postgresql+psycopg://"
    f"{os.environ['PLATFORM_DB_USER']}:{os.environ['PLATFORM_DB_PASSWORD']}"
    f"@{os.environ['PLATFORM_DB_HOST']}:{os.environ['PLATFORM_DB_PORT']}"
    f"/{os.environ['PLATFORM_DB_NAME']}"
)


def _set_run_status(
    run_id: str, status: str, celery_task_id: str | None = None
) -> None:
    with _sync_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE iam.agent_runs "
                "SET status = :status, celery_task_id = COALESCE(:task_id, celery_task_id), "
                "updated_at = now() WHERE id = :run_id"
            ),
            {"status": status, "task_id": celery_task_id, "run_id": run_id},
        )


@celery_app.task(bind=True, name="agent.echo_run")
def echo_run(self, run_id: str, text_input: str) -> dict:
    """模拟 Agent 执行：running -> 干活 -> succeeded，失败则 failed。"""
    _set_run_status(run_id, "running", self.request.id)
    try:
        time.sleep(2)
        result = {"echo": text_input, "status": "done"}
        _set_run_status(run_id, "succeeded")
        return result
    except Exception:
        _set_run_status(run_id, "failed")
        raise
