from packages.adapters.registry import get_required_permissions, resolve_binding
from packages.department_agents.catalog import DEPARTMENT_AGENTS, DEPARTMENT_IDS
from packages.department_agents.cases import CASES
from packages.department_agents.engine import CaseNotFound, run_job
from packages.registry.ai_registry import NacosAIRegistry


def test_catalog_has_24_agents():
    assert len(DEPARTMENT_IDS) == 24
    assert "patent-planner" not in DEPARTMENT_IDS
    assert "secure-review" not in DEPARTMENT_IDS


def test_each_agent_has_ready_and_stop_or_hold_case():
    for agent_id, spec in DEPARTMENT_AGENTS.items():
        ready = run_job(
            agent_id=agent_id,
            tenant_id="shenzhen",
            case_id=spec["sample_case"],
        )
        assert ready["outcome"] == "ready"
        assert ready["pack"]["name"] == spec["pack_name"]
        assert spec["irreversible"] in ready["summary"]

        others = [
            case_id
            for tenant, current, case_id in CASES
            if tenant == "shenzhen" and current == agent_id and case_id != spec["sample_case"]
        ]
        assert others
        outcomes = {
            run_job(agent_id=agent_id, tenant_id="shenzhen", case_id=case_id)["outcome"]
            for case_id in others
        }
        assert outcomes & {"held", "stopped"}


def test_three_way_match_holds_amount_mismatch():
    result = run_job(
        agent_id="fin-three-way-match",
        tenant_id="shenzhen",
        case_id="PAY-2026-002",
    )
    assert result["outcome"] == "held"
    assert any(item["label"] == "合同金额与发票金额" for item in result["exceptions"])
    assert result["pack"]["not_done"] == "付款或调账"


def test_missing_invoice_stops():
    result = run_job(
        agent_id="fin-three-way-match",
        tenant_id="shenzhen",
        case_id="PAY-2026-003",
    )
    assert result["outcome"] == "stopped"
    assert "invoice" in result["missing_systems"]
    assert result["pack"] is None


def test_other_tenant_cannot_read_shenzhen_case():
    try:
        run_job(
            agent_id="fin-three-way-match",
            tenant_id="shanghai",
            case_id="PAY-2026-001",
        )
    except CaseNotFound:
        return
    raise AssertionError("shanghai should not see shenzhen case")


def test_department_binding_requires_dept_run():
    required = get_required_permissions(
        "fin-three-way-match",
        "local",
        "local-department-v1",
    )
    assert required == frozenset({"agent:invoke", "dept:run"})

    binding = resolve_binding(
        "fin-three-way-match",
        "local",
        "local-department-v1",
        version="1.0.0",
        registry=NacosAIRegistry.__new__(NacosAIRegistry),
    )
    assert binding is not None
    assert binding.agent_id == "fin-three-way-match"
