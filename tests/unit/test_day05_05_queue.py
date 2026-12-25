from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from packages.queue.celery_app import resolve_broker_url
from packages.queue.publisher import publish_sandbox_audit
from packages.queue.state import can_enqueue_job, claim_queued_job, record_job_event


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (None, True),
        ("failed", True),
        ("denied", True),
        ("queued", False),
        ("running", False),
        ("completed", False),
        ("partial", False),
    ],
)
def test_job_can_only_be_submitted_when_no_live_or_completed_job_exists(status, expected):
    doc = {"state": {}}
    if status is not None:
        doc["state"]["job_status"] = status

    assert can_enqueue_job(doc) is expected


@pytest.mark.unit
def test_worker_claims_only_queued_non_deleted_jobs():
    queued = {"state": {"job_status": "queued"}}
    deleted = {"deleted": True, "state": {"job_status": "queued"}}
    running = {"state": {"job_status": "running"}}

    assert claim_queued_job(queued) is True
    assert claim_queued_job(running) is False
    assert claim_queued_job(deleted) is False
    assert queued["state"]["job_status"] == "running"


@pytest.mark.unit
def test_stale_attempt_cannot_claim_new_queued_attempt():
    doc = {"state": {"job_status": "queued", "task_id": "new-attempt"}}
    assert claim_queued_job(doc, "old-attempt") is False
    assert doc["state"]["job_status"] == "queued"
    assert claim_queued_job(doc, "new-attempt") is True


@pytest.mark.unit
def test_job_event_persists_status_and_studio_event_snapshot():
    run = SimpleNamespace(
        id="run-123",
        updated=None,
        doc={"rev": 2, "state": {"job_status": "running"}, "events": []},
    )

    record_job_event(run, kind="job.completed", status="completed", file_count=2)

    assert run.doc["rev"] == 3
    assert run.doc["state"] == {"job_status": "completed", "file_count": 2}
    assert run.doc["events"][0]["kind"] == "job.completed"
    assert run.doc["events"][0]["snapshot"]["file_count"] == 2


@pytest.mark.unit
def test_publisher_sends_only_run_id_and_uses_stable_task_identity():
    celery = Mock()
    celery.send_task.return_value.id = "run-123"

    result = publish_sandbox_audit("run-123", celery=celery)

    assert result.id == "run-123"
    celery.send_task.assert_called_once_with(
        "day05.sandbox.audit",
        args=["run-123"],
        task_id="run-123",
        queue="sandbox",
    )


@pytest.mark.unit
def test_broker_uses_an_isolated_redis_database_by_default(monkeypatch):
    monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "redis://:local-secret@localhost:16379/0")

    assert resolve_broker_url() == "redis://:local-secret@localhost:16379/5"


@pytest.mark.unit
def test_explicit_celery_broker_url_takes_precedence(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:16379/0")
    monkeypatch.setenv("CELERY_BROKER_URL", "rediss://queue.example:6380/7")

    assert resolve_broker_url() == "rediss://queue.example:6380/7"
