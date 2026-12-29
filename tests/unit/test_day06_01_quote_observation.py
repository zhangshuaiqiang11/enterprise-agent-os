from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from packages.queue.state import record_job_event
from packages.quote_analysis.evaluation import grade_report
from packages.quote_analysis.observation import delta_ms, distribution, observe_run, summarize
from packages.quote_analysis import workflow
from packages.sandbox.opensandbox_runtime import SandboxAttachment
from packages.services.file_service import FileServiceError
from scripts.labs.day06_01_eval import EXPECTED, PREPARED, replay


def test_fixed_oracle_cases():
    assert all(case["correct"] for case in replay())


@pytest.mark.parametrize("bad", [250050.0, "250050", True])
def test_type_validation_for_money(bad):
    grade = grade_report(PREPARED, ["photo", "video"], "policy", {
        "all_verified": True, "analysis": {**EXPECTED, "total_cents": bad},
    })
    assert not grade.passed
    assert [key for key, value in grade.checks.items() if not value] == ["total_cents"]


@pytest.mark.asyncio
async def test_workflow_blocks_wrong_sandbox_report(monkeypatch):
    async def read_inputs(*args):
        return deepcopy(PREPARED)

    async def sandbox(*args, **kwargs):
        return {"all_verified": True, "analysis": {**EXPECTED, "total_cents": 250051}}

    events = []

    async def emit(kind, **kwargs):
        events.append((kind, kwargs))

    monkeypatch.setattr(workflow, "prepare", read_inputs)
    monkeypatch.setattr(workflow, "run_attachment_audit", sandbox)
    attachment = SandboxAttachment("manifest", 1, "input.json", "text", "text/plain", "a" * 64,
                                   b'{"project_id":"p","period":"2026-12","quote_ids":["photo","video"]}')
    config = {"project_id": "p", "period": "2026-12", "policy_file_id": "policy",
              "manifest_file_id": "manifest"}
    with pytest.raises(FileServiceError) as error:
        await workflow.run(None, [attachment], config, "run", emit, {})
    assert error.value.code == "REPORT_INVALID"
    assert [kind for kind, _ in events] == ["analysis.sandbox.finished", "analysis.evaluation.failed"]
    grade = events[-1][1]["observation"]["evaluation"]
    assert grade["verdict"] == "fail" and grade["checks"]["total_cents"] is False
    assert "250051" not in str(events)


def test_attempt_attribution_and_legacy_events():
    origin = datetime(2026, 12, 1, tzinfo=timezone.utc)
    run = SimpleNamespace(id="run", doc={"events": [{"kind": "analysis.accepted",
                                                     "at": origin.isoformat(), "status": "running"}]})

    def emit(kind, at, number, status, **details):
        record_job_event(run, kind=kind, status=status, attempt=number, **details)
        run.doc["events"][-1]["at"] = (origin + timedelta(milliseconds=at)).isoformat()

    emit("job.queued", 0, 1, "queued", available_at=origin.isoformat())
    emit("job.started", 100, 1, "running")
    emit("analysis.rag.finished", 200, 1, "running")
    emit("analysis.sql.failed", 300, 1, "running",
         observation={"stage": "sql", "duration_ms": 200, "error_code": "QUOTE_SQL_TIMEOUT"})
    emit("job.failed", 400, 1, "failed", error_code="QUOTE_SQL_TIMEOUT")
    emit("job.retry.queued", 401, 2, "queued", available_at=(origin + timedelta(seconds=1)).isoformat())
    emit("job.started", 1500, 2, "running", error_code=None)
    emit("analysis.sql.finished", 1800, 2, "running",
         observation={"stage": "sql", "duration_ms": 300, "trace_id": "retry-sql"})
    emit("job.completed", 2000, 2, "completed")
    sample = observe_run(run.doc["events"])
    first, second = sample["attempts"]
    assert (first["queue_ms"], second["queue_ms"]) == (100, 500)
    assert first["stages"]["sql"]["outcome"] == "failed" and "rag" not in first["stages"]
    assert second["stages"]["sql"]["trace_id"] == "retry-sql"
    assert sample["submit_to_draft_ms"] == 2000 and sample["draft_to_decision_ms"] is None
    metrics = summarize([sample])
    assert metrics["evaluation"] == {"pass": 0, "fail": 0, "unscored": 1}
    assert metrics["attempt_errors"] == {"QUOTE_SQL_TIMEOUT": 1}
    assert metrics["stages"]["sql"] == {"samples": 2, "p50_ms": 200, "p95_ms": 300, "ok": 1, "failed": 1}


def test_no_fake_samples():
    assert distribution([None]) == {"samples": 0, "p50_ms": None, "p95_ms": None}
    assert delta_ms("2026-12-01T00:00:01+00:00", "2026-12-01T00:00:00+00:00") is None
    assert delta_ms("legacy-without-timestamp", "2026-12-01T00:00:00+00:00") is None
    assert summarize([])["evaluation"] == {"pass": 0, "fail": 0, "unscored": 0}
