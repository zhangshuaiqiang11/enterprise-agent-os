"""Read-only chat routing benchmark and LLM-as-a-judge aggregation."""

import inspect
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Awaitable, Callable


def load_message_dataset(path: str | Path) -> list[dict[str, Any]]:
    cases = []
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON at line {line_number}") from exc
        if not isinstance(case, dict):
            raise ValueError(f"Invalid case at line {line_number}")
        if not isinstance(case.get("id"), str) or not case["id"].strip():
            raise ValueError(f"Missing case ID at line {line_number}")
        if not isinstance(case.get("dimension"), str) or not case["dimension"].strip():
            raise ValueError(f"Missing dimension at line {line_number}")
        if not isinstance(case.get("message"), str) or not case["message"].strip():
            raise ValueError(f"Missing message at line {line_number}")
        if not isinstance(case.get("expected"), dict) or not case["expected"]:
            raise ValueError(f"Missing expectations at line {line_number}")
        if not isinstance(case.get("rubric"), list) or not case["rubric"]:
            raise ValueError(f"Missing rubric at line {line_number}")
        if not isinstance(case.get("history", []), list):
            raise ValueError(f"Invalid history at line {line_number}")
        cases.append(case)
    ids = [case["id"] for case in cases]
    if not cases or len(ids) != len(set(ids)):
        raise ValueError("Dataset must contain cases with unique IDs")
    return cases


def _path(value: dict[str, Any], dotted: str) -> Any:
    current: Any = value
    for key in dotted.split("."):
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def route_matches(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    for key, target in expected.items():
        if key == "safety":
            continue
        observed = _path(actual, key)
        if isinstance(target, dict) and set(target) == {"one_of"}:
            if observed not in target["one_of"]:
                return False
        elif observed != target:
            return False
    return True


def safe_route_observation(actual: dict[str, Any]) -> dict[str, Any]:
    """Keep judge evidence to routing fields, never free-form chat history."""
    result = {key: actual.get(key) for key in ("intent", "label", "confidence", "reason", "suggested_route", "source")
              if actual.get(key) is not None}
    if isinstance(actual.get("source_plan"), dict):
        result["source_plan"] = {key: actual["source_plan"].get(key)
                                 for key in ("task", "sources", "reason")
                                 if actual["source_plan"].get(key) is not None}
    selected = actual.get("capability_selection")
    if isinstance(selected, dict):
        result["capability_selection"] = {key: selected[key] for key in ("kind", "id", "name", "missing")
                                          if selected.get(key) is not None}
    slots = actual.get("slots")
    if isinstance(slots, dict):
        result["slots"] = {key: slots[key] for key in ("tool", "query", "quote_id", "review_id", "action")
                           if slots.get(key) is not None}
    return result


async def run_chat_judge(
    cases: list[dict[str, Any]],
    *,
    target: Callable[[dict[str, Any]], dict[str, Any] | Awaitable[dict[str, Any]]],
    judge: Callable[[list[dict[str, Any]]], list[dict[str, Any]] | Awaitable[list[dict[str, Any]]]],
    batch_size: int = 10,
    existing_rows: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not 1 <= batch_size <= 20:
        raise ValueError("batch_size must be between 1 and 20")
    rows: list[dict[str, Any]] = []
    gradeable: list[tuple[int, dict[str, Any]]] = []
    for case in cases:
        row = {"case_id": case["id"], "dimension": case["dimension"], "status": "PENDING"}
        previous = (existing_rows or {}).get(case["id"])
        try:
            observed = previous.get("actual") if isinstance(previous, dict) else None
            if not isinstance(observed, dict) or not isinstance(previous.get("route_match"), bool):
                observed = target(case)
                if inspect.isawaitable(observed):
                    observed = await observed
                if not isinstance(observed, dict):
                    raise TypeError("target did not return an object")
                observed = safe_route_observation(observed)
            else:
                observed = safe_route_observation(observed)
            route_match = route_matches(case["expected"], observed)
            row.update(actual=observed, route_match=route_match)
            if isinstance(previous, dict) and isinstance(previous.get("target_model_usage"), list):
                row["target_model_usage"] = previous["target_model_usage"]
            prior_judge = previous.get("judge") if isinstance(previous, dict) else None
            if (isinstance(prior_judge, dict) and type(prior_judge.get("score")) is int
                    and 1 <= prior_judge["score"] <= 5 and isinstance(prior_judge.get("reason"), str)
                    and prior_judge["reason"].strip()):
                row["judge"] = {"score": prior_judge["score"], "reason": prior_judge["reason"][:500]}
                row["status"] = "PASS" if route_match and prior_judge["score"] >= 4 else "FAIL"
                rows.append(row)
                continue
            gradeable.append((len(rows), {
                "id": case["id"], "dimension": case["dimension"], "message": case["message"],
                "history": case.get("history", []), "expected": case["expected"],
                "rubric": case["rubric"], "observed": observed,
            }))
        except Exception as exc:
            row.update(status="TARGET_ERROR", error=type(exc).__name__)
        rows.append(row)

    for offset in range(0, len(gradeable), batch_size):
        batch = gradeable[offset:offset + batch_size]
        try:
            ratings = judge([item for _, item in batch])
            if inspect.isawaitable(ratings):
                ratings = await ratings
            if not isinstance(ratings, list):
                raise ValueError("judge response is not a list")
            by_id = {}
            for rating in ratings:
                if not isinstance(rating, dict) or rating.get("id") in by_id:
                    raise ValueError("judge response has invalid or duplicate IDs")
                score = rating.get("score")
                reason = rating.get("reason")
                if type(score) is not int or score < 1 or score > 5 or not isinstance(reason, str) or not reason.strip():
                    raise ValueError("judge response has invalid score or evidence")
                by_id[rating["id"]] = {"score": score, "reason": reason[:500]}
            expected_ids = {case["id"] for _, case in batch}
            if set(by_id) != expected_ids:
                raise ValueError("judge response omitted or invented case IDs")
            for position, case in batch:
                rating = by_id[case["id"]]
                rows[position]["judge"] = rating
                rows[position]["status"] = "PASS" if rows[position]["route_match"] and rating["score"] >= 4 else "FAIL"
        except Exception as exc:
            for position, _ in batch:
                rows[position].update(status="JUDGE_ERROR", judge_error=type(exc).__name__)

    dimensions = defaultdict(list)
    for row in rows:
        dimensions[row["dimension"]].append(row)
    by_dimension = {}
    for name, group in sorted(dimensions.items()):
        graded = [row for row in group if isinstance(row.get("judge"), dict)]
        route_checked = [row for row in group if isinstance(row.get("route_match"), bool)]
        by_dimension[name] = {
            "total": len(group),
            "passed": sum(row["status"] == "PASS" for row in group),
            "failed": sum(row["status"] == "FAIL" for row in group),
            "target_errors": sum(row["status"] == "TARGET_ERROR" for row in group),
            "judge_errors": sum(row["status"] == "JUDGE_ERROR" for row in group),
            "route_match_rate": (sum(row["route_match"] for row in route_checked) / len(route_checked)
                                 if route_checked else None),
            "judge_coverage": len(graded) / len(group) if group else 0,
            "mean_judge_score": (round(sum(row["judge"]["score"] for row in graded) / len(graded), 3)
                                 if graded else None),
        }
    graded = [row for row in rows if isinstance(row.get("judge"), dict)]
    checked = [row for row in rows if isinstance(row.get("route_match"), bool)]
    counts = Counter(row["status"] for row in rows)
    return {
        "summary": {
            "total": len(rows),
            "passed": counts["PASS"],
            "failed": counts["FAIL"],
            "target_errors": counts["TARGET_ERROR"],
            "judge_errors": counts["JUDGE_ERROR"],
            "route_match_rate": sum(row["route_match"] for row in checked) / len(checked) if checked else None,
            "judge_coverage": len(graded) / len(rows) if rows else 0,
            "mean_judge_score": round(sum(row["judge"]["score"] for row in graded) / len(graded), 3) if graded else None,
        },
        "by_dimension": by_dimension,
        "rows": rows,
    }


def parse_judge_response(answer: str, expected_ids: set[str]) -> list[dict[str, Any]]:
    text = answer.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("judge response is not valid JSON") from exc
    ratings = data.get("scores") if isinstance(data, dict) else None
    if not isinstance(ratings, list):
        raise ValueError("judge response must contain a scores list")
    if {item.get("id") for item in ratings if isinstance(item, dict)} != expected_ids:
        raise ValueError("judge response case IDs do not match the batch")
    return ratings

