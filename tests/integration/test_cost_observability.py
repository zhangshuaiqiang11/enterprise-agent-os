from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from apps.admin_api.routers.cost_observability import cost_observability
from packages.database.models import ModelUsageEvent, StudioRun
from packages.services.user_service import Principal

pytestmark = [pytest.mark.integration, pytest.mark.security]


async def test_cost_observability_is_tenant_scoped_and_exposes_stage_usage(db):
    conversations = {tenant: uuid4().hex for tenant in ("cost-tenant-a", "cost-tenant-b")}
    for tenant, conversation_id in conversations.items():
        db.add(StudioRun(
            id=conversation_id, tenant=tenant, owner="owner-" + tenant,
            thread=None, updated=datetime.now(timezone.utc),
            doc={"mode": "chat", "title": tenant, "deleted": False, "events": [], "state": {}, "rev": 0},
        ))
    await db.flush()
    for tenant, conversation_id in conversations.items():
        db.add(ModelUsageEvent(
            call_id=uuid4().hex, tenant_id=tenant, owner_id="owner-" + tenant,
            conversation_id=conversation_id, request_id="request-" + tenant,
            stage="chat_answer", model="agent-fast", input_tokens=100, output_tokens=20,
            total_tokens=120, cost_micro_usd=35 if tenant.endswith("a") else 900,
            cost_basis="configured_token_price", elapsed_ms=350, ttft_ms=90,
            e2e_first_token_ms=None, tpot_ms=12, error_code=None,
        ))
        db.add(ModelUsageEvent(
            call_id=uuid4().hex, tenant_id=tenant, owner_id="owner-" + tenant,
            conversation_id=conversation_id, request_id="request-" + tenant,
            stage="chat_response", model=None, input_tokens=None, output_tokens=None,
            total_tokens=None, cost_micro_usd=None, cost_basis="not_applicable",
            elapsed_ms=420, ttft_ms=None, e2e_first_token_ms=110, tpot_ms=None, error_code=None,
        ))
    await db.flush()

    admin = Principal(user_id="admin-a", username="admin-a", tenant_id="cost-tenant-a",
                      roles=("admin",), permissions=("iam:manage",))
    data = await cost_observability(days=7, limit=50, conversation_id=None, user=admin, db=db)

    assert data["summary"]["conversations"] == 1
    assert data["summary"]["model_calls"] == 1
    assert data["summary"]["input_tokens"] == 100
    assert data["summary"]["output_tokens"] == 20
    assert data["summary"]["known_cost_micro_usd"] == 35
    assert data["summary"]["mean_model_ttft_ms"] == 90
    assert data["summary"]["mean_e2e_first_token_ms"] == 110
    assert data["daily"][0]["unknown_cost_calls"] == 0
    assert data["stages"][0]["mean_tpot_ms"] == 12
    assert data["conversations"][0]["id"] == conversations["cost-tenant-a"]
    assert len(data["records"]) == 2


async def test_cost_observability_denies_non_admin_and_filters_one_conversation(db):
    denied = Principal(user_id="member", username="member", tenant_id="cost-deny",
                       roles=("viewer",), permissions=("agent:invoke",))
    with pytest.raises(HTTPException) as exc:
        await cost_observability(days=7, limit=50, conversation_id=None, user=denied, db=db)
    assert exc.value.status_code == 403

    conversation_id = uuid4().hex
    db.add(StudioRun(
        id=conversation_id, tenant="cost-filter", owner="owner", thread=None,
        updated=datetime.now(timezone.utc),
        doc={"mode": "chat", "title": "detail", "deleted": False, "events": [], "state": {}, "rev": 0},
    ))
    await db.flush()
    db.add(ModelUsageEvent(
        call_id=uuid4().hex, tenant_id="cost-filter", owner_id="owner", conversation_id=conversation_id,
        request_id="turn-a", stage="custom_skill", model="agent-fast", input_tokens=40, output_tokens=8,
        total_tokens=48, cost_micro_usd=None, cost_basis="unknown", elapsed_ms=123,
        ttft_ms=None, e2e_first_token_ms=None, tpot_ms=None, error_code=None,
    ))
    await db.flush()
    admin = Principal(user_id="admin", username="admin", tenant_id="cost-filter",
                      roles=("admin",), permissions=("iam:manage",))
    data = await cost_observability(days=7, limit=50, conversation_id=conversation_id, user=admin, db=db)

    assert data["summary"]["unknown_cost_calls"] == 1
    assert data["summary"]["known_cost_micro_usd"] == 0
    assert len(data["records"]) == 1 and data["records"][0]["cost_basis"] == "unknown"
