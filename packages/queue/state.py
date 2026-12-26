from datetime import datetime, timezone
from typing import Any


LIVE_OR_FINISHED_STATUSES = frozenset({"queued", "running", "completed", "partial", "cancelling", "recovering"})


def can_enqueue_job(doc: dict[str, Any] | None) -> bool:
    """Allow a fresh submission after failed/denied jobs, but prevent duplicate work."""
    if not doc or doc.get("deleted") is True:
        return False
    state = doc.get("state") or {}
    return state.get("job_status") not in LIVE_OR_FINISHED_STATUSES


def claim_queued_job(doc: dict[str, Any] | None, task_id: str | None = None) -> bool:
    """Claim a queued job while its StudioRun row is locked by the caller."""
    if not doc or doc.get("deleted") is True:
        return False
    state = doc.setdefault("state", {})
    if state.get("job_status") != "queued":
        return False
    if task_id is not None and state.get("task_id") != task_id:
        return False
    state["job_status"] = "running"
    return True


def record_job_event(
    run: Any,
    *,
    kind: str,
    status: str,
    actor: str = "celery-worker",
    **changes: Any,
) -> None:
    """Persist a job status and Studio-compatible event snapshot."""
    now = datetime.now(timezone.utc)
    doc = dict(run.doc or {})
    state = dict(doc.get("state") or {})
    state.update(changes)
    state["job_status"] = status

    rev = int(doc.get("rev") or 0) + 1
    events = list(doc.get("events") or [])
    events.append(
        {
            "seq": rev,
            "at": now.isoformat(),
            "begin": events[-1].get("at", now.isoformat()) if events else now.isoformat(),
            "node": "沙箱异步任务",
            "span": f"{run.id}:{rev}",
            "parent": run.id,
            "kind": kind,
            "actor": actor,
            "status": status,
            "snapshot": state.copy(),
        }
    )
    doc["state"] = state
    doc["status"] = status
    doc["rev"] = rev
    doc["events"] = events
    run.doc = doc
    run.updated = now
