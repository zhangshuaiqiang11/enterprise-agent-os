"""教学用 echo 任务。正式附件审计的租约与恢复在 packages.queue。"""

import time

from sqlalchemy import create_engine, update

from packages.database.models import AgentRun
from packages.database.session import build_database_url
from packages.runs.state_machine import RunStatus, transition
from packages.tasks.celery_app import celery_app

_sync_engine = create_engine(build_database_url(), hide_parameters=True)


def _advance(run_id: str, task_id: str, current: RunStatus, target: RunStatus, **changes) -> bool:
    """原子核对前置状态及执行身份，避免重复领取或过期回写。"""
    transition(current, target)
    stmt = update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == current)
    if current == RunStatus.PENDING:
        stmt = stmt.where((AgentRun.celery_task_id.is_(None)) | (AgentRun.celery_task_id == task_id))
    else:
        stmt = stmt.where(AgentRun.celery_task_id == task_id)
    with _sync_engine.begin() as conn:
        return conn.execute(stmt.values(
            status=target, celery_task_id=task_id, **changes,
        )).rowcount == 1


@celery_app.task(bind=True, name="agent.echo_run")
def echo_run(self, run_id: str, text_input: str) -> dict:
    task_id = self.request.id
    if not task_id or not _advance(run_id, task_id, RunStatus.PENDING, RunStatus.RUNNING):
        return {"status": "ignored"}
    try:
        time.sleep(2)
        result = {"echo": text_input, "status": "done"}
    except Exception as exc:
        _advance(run_id, task_id, RunStatus.RUNNING, RunStatus.FAILED,
                 error_message=type(exc).__name__)
        raise
    if not _advance(run_id, task_id, RunStatus.RUNNING, RunStatus.SUCCEEDED,
                    output_payload=result):
        return {"status": "stopped"}
    return result
