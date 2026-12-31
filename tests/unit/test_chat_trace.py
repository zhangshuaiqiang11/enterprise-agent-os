import pytest

from packages.orchestration.chat_trace import chat_turn_records


DEPARTMENT_LAYERS = [
    {
        "layer": "RBAC",
        "allowed": True,
        "reason": "ALLOW",
        "detail": "当前角色具备 agent:invoke 与 dept:run",
    },
    {
        "layer": "ABAC",
        "allowed": True,
        "reason": "ALLOW",
        "detail": "当前事业部已启用该能力，业务单属于本事业部",
    },
    {
        "layer": "ACL",
        "allowed": True,
        "reason": "ALLOW",
        "detail": "当前账号在这张业务单的授权名单里",
    },
]


@pytest.mark.unit
def test_department_turn_records_real_steps_and_skips_unused_rag():
    parsed = {
        "intent": "department_job",
        "label": "三单对账助手",
        "confidence": "high",
        "reason": "识别到业务单号",
        "suggested_route": "department",
        "slots": {"agent_id": "fin-three-way-match", "case_id": "PAY-2026-001"},
        "source": "rule",
    }
    records = chat_turn_records(
        parsed,
        "已交出付款建议包。助手没有执行付款或调账。",
        {
            "source": "tool",
            "tool": "fin-three-way-match",
            "allowed": True,
            "auth_layers": DEPARTMENT_LAYERS,
            "case_id": "PAY-2026-001",
            "outcome": "ready",
            "job_steps": ["读取业务单 PAY-2026-001", "交出付款建议包"],
        },
    )
    nodes = [item["node"] for item in records]
    assert nodes[0] == "入口校验"
    assert nodes[1] == "意图识别"
    assert "槽位处理" in nodes
    assert "RBAC 校验" in nodes
    assert "ABAC 校验" in nodes
    assert "ACL 校验" in nodes
    assert "权限校验" not in nodes
    assert "调用工具" in nodes
    assert "读取业务单 PAY-2026-001" in nodes
    assert "交出付款建议包" in nodes
    assert "知识检索" not in nodes
    assert "重试" not in nodes
    assert nodes[-1] == "助手回复"
    assert nodes.index("入口校验") < nodes.index("意图识别")
    assert nodes.index("意图识别") < nodes.index("RBAC 校验")
    assert nodes.index("RBAC 校验") < nodes.index("槽位处理")
    assert nodes.index("槽位处理") < nodes.index("ABAC 校验")
    assert nodes.index("ABAC 校验") < nodes.index("ACL 校验")
    assert nodes.index("ACL 校验") < nodes.index("调用工具")


@pytest.mark.unit
def test_missing_case_stops_at_slot_without_calling_tool():
    parsed = {
        "intent": "department_job",
        "label": "三单对账助手",
        "confidence": "medium",
        "reason": "识别到部门作业诉求",
        "suggested_route": "department",
        "slots": {"agent_id": "fin-three-way-match", "case_id": None},
        "source": "rule",
    }
    records = chat_turn_records(
        parsed,
        "请补充业务单号。",
        {
            "source": "tool",
            "tool": "fin-three-way-match",
            "allowed": True,
            "need_case": True,
            "auth_layers": [
                DEPARTMENT_LAYERS[0],
                {
                    "layer": "ABAC",
                    "allowed": True,
                    "reason": "ALLOW",
                    "detail": "当前事业部已启用该能力",
                },
            ],
        },
    )
    nodes = [item["node"] for item in records]
    assert nodes.index("RBAC 校验") < nodes.index("槽位处理")
    assert nodes.index("槽位处理") < nodes.index("ABAC 校验")
    assert "ACL 校验" not in nodes
    assert "调用工具" not in nodes
    slot = next(item for item in records if item["node"] == "槽位处理")
    assert slot["status"] == "waiting"


@pytest.mark.unit
def test_denied_turn_stops_at_rbac_without_later_layers():
    parsed = {
        "intent": "department_job",
        "label": "三单对账助手",
        "confidence": "high",
        "reason": "识别到业务单号",
        "suggested_route": "department",
        "slots": {"agent_id": "fin-three-way-match", "case_id": "PAY-2026-001"},
        "source": "rule",
    }
    records = chat_turn_records(
        parsed,
        "当前登录账号不能办理这项部门作业。",
        {
            "source": "tool",
            "tool": "fin-three-way-match",
            "allowed": False,
            "denied_layer": "RBAC",
            "auth_layers": [
                {
                    "layer": "RBAC",
                    "allowed": False,
                    "reason": "RBAC_DENIED",
                    "detail": "缺少 dept:run",
                }
            ],
        },
    )
    nodes = [item["node"] for item in records]
    assert nodes[0] == "入口校验"
    assert nodes.index("意图识别") < nodes.index("RBAC 校验")
    assert "槽位处理" not in nodes
    assert "ABAC 校验" not in nodes
    assert "ACL 校验" not in nodes
    assert "调用工具" not in nodes
    auth = next(item for item in records if item["node"] == "RBAC 校验")
    assert auth["status"] == "denied"


@pytest.mark.unit
def test_quote_turn_records_acl_after_rbac_and_abac():
    parsed = {
        "intent": "quote_read",
        "label": "公开报价",
        "confidence": "high",
        "reason": "识别到报价编号",
        "suggested_route": "quote",
        "slots": {"quote_id": "quote-001"},
        "source": "rule",
    }
    records = chat_turn_records(
        parsed,
        "quote-001 对外报价为 5000.00 元。",
        {
            "source": "tool",
            "tool": "get_quote",
            "allowed": True,
            "quote_id": "quote-001",
            "auth_layers": [
                {"layer": "RBAC", "allowed": True, "reason": "ALLOW", "detail": "ok"},
                {"layer": "ABAC", "allowed": True, "reason": "ALLOW", "detail": "ok"},
                {"layer": "ACL", "allowed": True, "reason": "ALLOW", "detail": "ok"},
            ],
        },
    )
    nodes = [item["node"] for item in records]
    assert nodes.index("意图识别") < nodes.index("RBAC 校验")
    assert nodes.index("RBAC 校验") < nodes.index("槽位处理")
    assert nodes.index("槽位处理") < nodes.index("ABAC 校验")
    assert nodes.index("ABAC 校验") < nodes.index("ACL 校验")
    assert nodes.index("ACL 校验") < nodes.index("调用工具")


@pytest.mark.unit
def test_quote_missing_id_keeps_rbac_and_waits_for_slot():
    parsed = {
        "intent": "quote_cost",
        "label": "内部成本",
        "confidence": "medium",
        "reason": "识别到内部成本查询",
        "suggested_route": "quote",
        "slots": {"quote_id": None},
        "source": "rule",
    }
    records = chat_turn_records(
        parsed,
        "请提供报价编号，例如 quote-001。",
        {
            "source": "tool",
            "tool": "get_internal_cost",
            "allowed": True,
            "need_quote": True,
            "auth_layers": [
                {"layer": "RBAC", "allowed": True, "reason": "ALLOW", "detail": "ok"},
            ],
        },
    )
    nodes = [item["node"] for item in records]
    assert nodes.index("RBAC 校验") < nodes.index("槽位处理")
    assert "ABAC 校验" not in nodes
    assert "ACL 校验" not in nodes
    assert "调用工具" not in nodes
    slot = next(item for item in records if item["node"] == "槽位处理")
    assert slot["status"] == "waiting"
