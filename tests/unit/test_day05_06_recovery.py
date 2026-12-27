"""审计任务恢复的边界条件；实际故障演练见 scripts.labs.day05_06_e2e。"""
import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from sqlalchemy import create_engine, insert, select

from packages.database.models import AgentRun
from packages.queue import jobs, recovery
from packages.runs.state_machine import InvalidTransition, RunStatus
from packages.sandbox import opensandbox_runtime as runtime
from packages.sandbox import reclaim
from packages.tasks import tasks as demo

pytestmark = pytest.mark.unit


def test_echo_uses_conditional_update_and_validates_transitions(monkeypatch):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"iam": None}})
    monkeypatch.setattr(demo, "_sync_engine", engine)
    AgentRun.__table__.create(engine)
    with engine.begin() as db:
        db.execute(insert(AgentRun).values(id="r", tenant_id="t", agent_id="echo", idempotency_key="k"))
    assert demo._advance("r", "worker", RunStatus.PENDING, RunStatus.RUNNING)
    assert not demo._advance("r", "duplicate", RunStatus.PENDING, RunStatus.RUNNING)
    assert not demo._advance("r", "stale", RunStatus.RUNNING, RunStatus.SUCCEEDED)
    assert demo._advance("r", "worker", RunStatus.RUNNING, RunStatus.CANCELLED)
    assert not demo._advance("r", "worker", RunStatus.RUNNING, RunStatus.SUCCEEDED)
    with pytest.raises(InvalidTransition):
        demo._advance("r", "worker", RunStatus.CANCELLED, RunStatus.RUNNING)
    with engine.connect() as db:
        assert db.scalar(select(AgentRun.status)) == "cancelled"
    engine.dispose()


def attempt(number=1):
    db = Mock()
    run = SimpleNamespace(id="r", doc={"state": {}})
    now = datetime.now(UTC)
    job = jobs.enqueue(db, run, [{"file_id": "f"}], now, number=number, actor="tester")
    db.reset_mock()
    return db, run, job, now


@pytest.mark.parametrize(("number", "delay"), [(1, 2), (2, 4), (3, None)])
def test_retry_budget_and_backoff(number, delay):
    db, run, job, now = attempt(number)
    jobs.settle(db, run, job, now, error="WORKER_LOST")
    assert job.status == "failed" and job.wake_at is None
    if delay is None:
        db.add.assert_not_called()
        return
    new = db.add.call_args.args[0]
    assert new.retry_of == job.id and new.id != job.id and new.number == number + 1
    assert new.bindings == job.bindings
    assert new.available_at == now + timedelta(seconds=delay)


def test_cancel_during_recovery_discards_pending_report():
    db, run, job, now = attempt()
    jobs.recover(run, job, now, "WORKER_LOST")
    jobs.cancel(run, job, "tester", now)
    jobs.settle(db, run, job, now, report={"all_verified": True}, error="WORKER_LOST")
    assert job.status == "cancelled" and job.wake_at is None
    assert "audit_report" not in run.doc
    db.add.assert_not_called()


@pytest.mark.parametrize(("remaining", "outcome", "expected"), [
    (10, (False, True), "recovering"),
    (10, (True, False), "recovering"),
    (10, (True, True), "failed"),
    (-1, (False, True), "failed"),
    (-1, TimeoutError(), "recovering"),
])
async def test_unconfirmed_create_requires_positive_cleanup_or_ttl_and_empty_scan(
    monkeypatch, remaining, outcome, expected,
):
    db, run, job, now = attempt()
    jobs.recover(run, job, now, "SANDBOX_CREATE_TIMEOUT")
    job.sandbox_phase = "creating"
    job.watch_until = now + timedelta(seconds=remaining)
    sessions = MagicMock()
    sessions.begin.return_value.__aenter__.return_value = db
    monkeypatch.setattr(recovery, "SessionLocal", sessions)
    monkeypatch.setattr(recovery, "lock_attempt", AsyncMock(return_value=(run, job)))
    monkeypatch.setattr(recovery, "db_time", AsyncMock(return_value=now))
    scan = AsyncMock(side_effect=[outcome])
    monkeypatch.setattr(recovery, "reclaim", scan)
    await recovery.reconcile(run.id, job.id)
    scan.assert_awaited_once_with(reclaim.audit_tags(jobs.NAMESPACE, run.id, job.id), None)
    assert job.status == expected
    assert (job.wake_at is not None) == (expected == "recovering")


async def test_foreign_metadata_cannot_be_reclaimed(monkeypatch):
    manager = MagicMock()
    manager.__aenter__.return_value = manager
    manager.get_sandbox_info = AsyncMock(return_value=SimpleNamespace(metadata={"task_id": "foreign"}))
    manager.kill_sandbox = AsyncMock()
    monkeypatch.setattr(reclaim.SandboxManager, "create", AsyncMock(return_value=manager))
    monkeypatch.setattr(reclaim, "matching_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(reclaim, "connection_config", Mock())
    with pytest.raises(RuntimeError, match="SANDBOX_METADATA_MISMATCH"):
        await reclaim.reclaim(reclaim.audit_tags("test", "run", "task"), "known")
    manager.kill_sandbox.assert_not_awaited()


@pytest.mark.parametrize(("defer", "error"), [(True, runtime.CommandTimedOut), (False, runtime.CleanupFailed)])
async def test_cleanup_failure_preserves_retry_reason_only_with_relay(monkeypatch, defer, error):
    box = MagicMock(id="box")
    box.get_info = AsyncMock()
    box.commands.run = AsyncMock(side_effect=[None, TimeoutError()])
    box.files.write_files = AsyncMock()
    box.destroy = AsyncMock(side_effect=TimeoutError())
    create = AsyncMock(return_value=box)
    monkeypatch.setattr(runtime.Sandbox, "create", create)
    monkeypatch.setattr(runtime, "connection_config", Mock())
    attachment = runtime.SandboxAttachment(
        "f", 1, "file.txt", "text", "text/plain", hashlib.sha256(b"ok").hexdigest(), b"ok",
    )
    with pytest.raises(error):
        await runtime.run_attachment_audit([attachment], "run", AsyncMock(), defer_cleanup=defer)
    policy = create.await_args.kwargs["network_policy"]
    assert policy.default_action == "deny" and policy.egress == []
    box.destroy.assert_awaited_once()
