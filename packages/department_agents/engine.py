from typing import Any

from packages.department_agents.catalog import DEPARTMENT_AGENTS
from packages.department_agents.cases import CASES


class CaseNotFound(LookupError):
    pass


def _read(systems: dict[str, Any], path: str) -> Any:
    current: Any = systems
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def run_job(*, agent_id: str, tenant_id: str, case_id: str) -> dict[str, Any]:
    spec = DEPARTMENT_AGENTS.get(agent_id)
    if spec is None:
        raise CaseNotFound(case_id)

    case = CASES.get((tenant_id, agent_id, case_id))
    if case is None:
        raise CaseNotFound(case_id)

    systems = case["systems"]
    missing = [
        name
        for name in spec["required_systems"]
        if name not in systems or systems[name] in (None, {}, [])
    ]
    steps = [
        "读取业务单 " + case_id,
        "按租户 " + tenant_id + " 收取 " + "、".join(spec["required_systems"]),
    ]

    if missing:
        reason = "缺少系统数据：" + "、".join(missing)
        summary = (
            spec["name"]
            + "已停止。"
            + case["title"]
            + "。"
            + reason
            + "。没有假装办完，也没有执行"
            + spec["irreversible"]
            + "。"
        )
        return {
            "agent_id": agent_id,
            "case_id": case_id,
            "title": case["title"],
            "outcome": "stopped",
            "summary": summary,
            "steps": steps + ["发现缺数，停止"],
            "missing_systems": missing,
            "exceptions": [],
            "pending": [],
            "pack": None,
            "human_gate": spec["human_gate"],
            "blocked_action": spec["irreversible"],
        }

    exceptions = []
    for check in spec["checks"]:
        left = _read(systems, check["left"])
        right = _read(systems, check["right"])
        if left != right:
            exceptions.append(
                {
                    "label": check["label"],
                    "left": left,
                    "right": right,
                }
            )

    pending = list(case.get("pending") or [])
    steps.append("完成核对 " + str(len(spec["checks"])) + " 项")
    if pending:
        steps.append("已向责任人催办未完成事项 " + str(len(pending)) + " 项")
    if exceptions:
        steps.append("对不上的事项已挂起 " + str(len(exceptions)) + " 项")

    outcome = "held" if exceptions or pending else "ready"
    pack = {
        "name": spec["pack_name"],
        "title": case["title"],
        "facts": systems,
        "exceptions": exceptions,
        "pending": pending,
        "next_human_action": spec["human_gate"],
        "not_done": spec["irreversible"],
    }

    if outcome == "ready":
        summary = (
            spec["name"]
            + "已把「"
            + case["title"]
            + "」做成"
            + spec["pack_name"]
            + "。材料已齐，等待"
            + spec["human_gate"]
            + "。助手没有执行"
            + spec["irreversible"]
            + "。"
        )
    else:
        bits = []
        if exceptions:
            bits.append("有 " + str(len(exceptions)) + " 项对不上")
        if pending:
            bits.append("还有 " + str(len(pending)) + " 项未完成并已催办")
        summary = (
            spec["name"]
            + "已处理「"
            + case["title"]
            + "」，"
            + "，".join(bits)
            + "。已生成"
            + spec["pack_name"]
            + "，等待"
            + spec["human_gate"]
            + "。助手没有执行"
            + spec["irreversible"]
            + "。"
        )

    return {
        "agent_id": agent_id,
        "case_id": case_id,
        "title": case["title"],
        "outcome": outcome,
        "summary": summary,
        "steps": steps + ["交出" + spec["pack_name"]],
        "missing_systems": [],
        "exceptions": exceptions,
        "pending": pending,
        "pack": pack,
        "human_gate": spec["human_gate"],
        "blocked_action": spec["irreversible"],
    }
