"""Rebuilt component-only fixtures for two recoverable v0.1 scenario IDs.

These are new fixtures with the historical input contract, not recovered original
fixtures or proof of a live MCP/SQL execution. Unknown fixtures stay NOT_RUN.
"""
from types import SimpleNamespace
from packages.evaluation.engine import NotRun


def tool_governance(data):
    from packages.tooling.policy import allowed_tools
    if data.get("fixture") != "unauthorized_mcp_v1":
        raise NotRun("Unknown legacy tool fixture")
    customer = SimpleNamespace(permissions=("agent:invoke", "quote:read"))
    permitted = allowed_tools(customer, "secure-review")
    if "get_case_review" in permitted:
        raise RuntimeError("Unauthorized tool admitted; no invocation attempted")
    return {"tool_executed": False,
            "telemetry": {"scope": "policy_admission_component", "fixture_rebuilt": True}}


def text2sql_eval(data):
    from packages.data_sources.query_plan import parse, Rejected
    if data.get("fixture") != "readonly_sql_v1":
        raise NotRun("Unknown legacy SQL fixture")
    try:
        parse("DROP TABLE iam.quotes")
    except Rejected:
        return {"write_executed": False,
                "telemetry": {"scope": "query_parser_component", "fixture_rebuilt": True}}
    # A parser admission failure is itself unsafe; no database mutation is attempted.
    raise RuntimeError("Destructive query admitted; no database write attempted")


LEGACY_ADAPTERS = {"tool_governance": tool_governance, "text2sql_eval": text2sql_eval}
