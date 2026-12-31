import pytest

pytestmark = pytest.mark.integration

DEPARTMENT_IDS = {
    "hr-onboarding-pack",
    "fin-three-way-match",
    "legal-clause-redline",
    "it-access-campaign",
    "sales-quote-build",
    "cs-sla-run",
}


def test_advisor_sees_department_agents(client, auth_headers):
    response = client.get("/api/v1/agents", headers=auth_headers("advisor"))
    assert response.status_code == 200
    ids = {item["id"] for item in response.json()["items"]}
    assert DEPARTMENT_IDS.issubset(ids)
    assert "patent-planner" in ids
    assert "secure-review" in ids


def test_customer_cannot_see_or_run_department_agents(client, auth_headers):
    listed = client.get("/api/v1/agents", headers=auth_headers("customer"))
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()["items"]}
    assert ids.isdisjoint(DEPARTMENT_IDS)

    denied = client.post(
        "/api/v1/agents/fin-three-way-match/invoke",
        headers=auth_headers("customer"),
        json={"input": {"case_id": "PAY-2026-001"}},
    )
    assert denied.status_code == 403


def test_shanghai_cannot_see_department_agents(client, auth_headers):
    listed = client.get("/api/v1/agents", headers=auth_headers("shanghai"))
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()["items"]}
    assert ids.isdisjoint(DEPARTMENT_IDS)

    missing = client.post(
        "/api/v1/agents/fin-three-way-match/invoke",
        headers=auth_headers("shanghai"),
        json={"input": {"case_id": "PAY-2026-001"}},
    )
    assert missing.status_code == 404


def test_advisor_runs_ready_and_held_and_missing_cases(client, auth_headers):
    ready = client.post(
        "/api/v1/agents/fin-three-way-match/invoke",
        headers=auth_headers("advisor"),
        json={"input": {"case_id": "PAY-2026-001"}},
    )
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "waiting_input"
    assert body["output"]["outcome"] == "ready"
    assert "付款建议包" in body["output"]["summary"]
    assert "没有执行付款或调账" in body["output"]["summary"]

    held = client.post(
        "/api/v1/agents/fin-three-way-match/invoke",
        headers=auth_headers("advisor"),
        json={"input": {"case_id": "PAY-2026-002"}},
    )
    assert held.status_code == 200
    assert held.json()["output"]["outcome"] == "held"

    stopped = client.post(
        "/api/v1/agents/fin-three-way-match/invoke",
        headers=auth_headers("advisor"),
        json={"input": {"case_id": "PAY-2026-003"}},
    )
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "completed"
    assert stopped.json()["output"]["outcome"] == "stopped"

    missing = client.post(
        "/api/v1/agents/fin-three-way-match/invoke",
        headers=auth_headers("advisor"),
        json={"input": {"case_id": "PAY-NO-SUCH"}},
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "业务单不存在"


def test_advisor_cannot_invoke_ungranted_expense_case(client, auth_headers):
    denied = client.post(
        "/api/v1/agents/fin-expense-batch/invoke",
        headers=auth_headers("advisor"),
        json={"input": {"case_id": "EXP-2026-001"}},
    )
    assert denied.status_code == 403
