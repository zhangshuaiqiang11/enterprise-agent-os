"""Project persisted Studio events onto per-attempt timings and bounded aggregates."""

from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime
from math import ceil
from time import perf_counter

from packages.services.file_service import FileServiceError

STAGES = {"rag", "sql", "sandbox", "evaluation"}
TERMINAL = {"completed", "failed", "denied", "cancelled"}
TERMINAL_EVENTS = {f"job.{status}" for status in TERMINAL}
QUEUE_EVENTS = {"job.queued", "job.retry.queued"}


@asynccontextmanager
async def measure_stage(emit, stage: str):
    started = perf_counter()
    fields = {}
    try:
        yield fields
    except Exception as exc:
        code = exc.code if isinstance(exc, FileServiceError) else "UNEXPECTED_ERROR"
        await emit(
            f"analysis.{stage}.failed",
            observation={**fields, "stage": stage, "duration_ms": elapsed_ms(started), "error_code": code},
        )
        raise
    else:
        await emit(
            f"analysis.{stage}.finished",
            observation={**fields, "stage": stage, "duration_ms": elapsed_ms(started)},
        )


def elapsed_ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 2)


def delta_ms(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    try:
        delta = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    except (TypeError, ValueError):
        return None
    # If timestamps from separate processes disagree, omit the sample.
    return round(delta * 1000, 2) if delta >= 0 else None


def observe_run(events: list[dict]) -> dict:
    attempts = {}
    accepted_at = drafted_at = decision_at = None
    decision = None
    for event in events:
        kind, at = event["kind"], event["at"]
        if kind == "analysis.accepted":
            accepted_at = at
        if kind in {"analysis.archived", "analysis.rejected"}:
            decision_at = at
            decision = kind.removeprefix("analysis.")
        snapshot = event.get("snapshot") or {}
        number = snapshot.get("attempt")
        if type(number) is not int:
            continue
        attempt = attempts.setdefault(number, {
            "attempt": number, "state": event["status"], "stages": {},
            "available_at": None, "started_at": None, "finished_at": None,
            "cleanup_at": None, "error_code": None, "evaluation": None,
        })
        if kind in QUEUE_EVENTS:
            attempt["available_at"] = snapshot.get("available_at")
        if kind == "job.started":
            attempt["started_at"] = at
        if kind.startswith("job."):
            attempt["state"] = event["status"]
            attempt["error_code"] = snapshot.get("error_code")
        if kind in {"job.cleanup.verifying", "job.cleanup.pending"}:
            attempt["cleanup_at"] = attempt["cleanup_at"] or at
        if kind in TERMINAL_EVENTS:
            attempt["finished_at"] = at
            if kind == "job.completed":
                drafted_at = at
        path = kind.split(".")
        if len(path) != 3 or path[0] != "analysis" or path[1] not in STAGES or path[2] not in {"finished", "failed"}:
            continue
        observed = snapshot.get("observation")
        if not isinstance(observed, dict) or observed.get("stage") != path[1]:
            continue  # Historical events predate instrumentation.
        stage = path[1]
        attempt["stages"][stage] = {
            "outcome": "ok" if path[2] == "finished" else "failed",
            "duration_ms": observed.get("duration_ms"),
            "error_code": observed.get("error_code"),
            "trace_id": observed.get("trace_id"),
        }
        if stage == "evaluation":
            attempt["evaluation"] = observed.get("evaluation")

    for attempt in attempts.values():
        attempt["queue_ms"] = delta_ms(attempt.pop("available_at"), attempt["started_at"])
        attempt["attempt_ms"] = delta_ms(attempt["started_at"], attempt["finished_at"])
        attempt["cleanup_ms"] = delta_ms(attempt.pop("cleanup_at"), attempt["finished_at"])

    return {
        "attempts": list(attempts.values()),
        "submit_to_draft_ms": delta_ms(accepted_at, drafted_at),
        "draft_to_decision_ms": delta_ms(drafted_at, decision_at),
        "decision": decision,
    }


def distribution(values) -> dict:
    ordered = sorted(value for value in values if value is not None)
    count = len(ordered)
    return {
        "samples": count,
        "p50_ms": ordered[ceil(count * 0.50) - 1] if count else None,
        "p95_ms": ordered[ceil(count * 0.95) - 1] if count else None,
    }


def summarize(runs: list[dict]) -> dict:
    attempts = [attempt for run in runs for attempt in run["attempts"]]
    final = [run["attempts"][-1] for run in runs if run["attempts"]]
    final_grades = Counter(a["evaluation"]["verdict"] for a in final if a["evaluation"])
    stages = {}
    for stage in sorted(STAGES):
        samples = [a["stages"][stage] for a in attempts if stage in a["stages"]]
        stages[stage] = {
            **distribution(s["duration_ms"] for s in samples),
            "ok": sum(s["outcome"] == "ok" for s in samples),
            "failed": sum(s["outcome"] == "failed" for s in samples),
        }
    return {
        "runs": len(runs),
        "attempts": len(attempts),
        "retried_runs": sum(len(run["attempts"]) > 1 for run in runs),
        "run_states": dict(Counter(a["state"] for a in final)),
        "decisions": dict(Counter(run["decision"] for run in runs if run["decision"])),
        "attempt_errors": dict(Counter(a["error_code"] for a in attempts if a["error_code"])),
        "evaluation": {
            "pass": final_grades["pass"],
            "fail": final_grades["fail"],
            "unscored": len(runs) - sum(final_grades.values()),
        },
        "timings": {
            "queue": distribution(a["queue_ms"] for a in attempts),
            "attempt": distribution(a["attempt_ms"] for a in attempts),
            "cleanup": distribution(a["cleanup_ms"] for a in attempts),
            "submit_to_draft": distribution(run["submit_to_draft_ms"] for run in runs),
            "draft_to_decision": distribution(run["draft_to_decision_ms"] for run in runs),
        },
        "stages": stages,
    }
