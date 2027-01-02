from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from apps.admin_api.routers.files import list_binding_targets, router
from packages.services.user_service import Principal


def principal(*permissions):
    return Principal(
        user_id="owner", username="owner", tenant_id="tenant",
        roles=(), permissions=permissions,
    )


class TargetSession:
    def __init__(self):
        self.statement = None

    async def scalars(self, statement):
        self.statement = statement
        rows = [
            SimpleNamespace(id=str(i), doc={"name": f"任务 {i}", "status": "completed"},
                            updated=datetime(2027, 1, 1, tzinfo=timezone.utc))
            for i in range(51)
        ]
        return SimpleNamespace(all=lambda: rows)


@pytest.mark.asyncio
async def test_binding_targets_are_scoped_and_paginated():
    db = TargetSession()
    result = await list_binding_targets("100%_", 50, principal("agent:invoke", "file:bind"), db)
    assert result["has_more"] is True
    assert len(result["items"]) == 50
    assert result["items"][0]["name"] == "任务 0"
    sql = str(db.statement.compile(dialect=postgresql.dialect(paramstyle="named"),
                                   compile_kwargs={"literal_binds": True}))
    assert "studio_runs.tenant = 'tenant'" in sql
    assert "studio_runs.owner = 'owner'" in sql
    assert "quote-analysis" in sql
    assert "ORDER BY" in sql and "DESC" in sql
    assert "OFFSET 50" in sql
    assert "100/%/_" in sql


@pytest.mark.asyncio
async def test_binding_targets_require_task_and_file_permissions():
    db = TargetSession()
    with pytest.raises(HTTPException) as error:
        await list_binding_targets("", 0, principal("file:bind"), db)
    assert error.value.status_code == 403
    assert db.statement is None
    with pytest.raises(HTTPException):
        await list_binding_targets("", 0, principal("agent:invoke"), db)


def test_binding_target_route_precedes_file_id_route():
    paths = [route.path for route in router.routes]
    assert paths.index("/api/v1/files/binding-targets") < paths.index("/api/v1/files/{file_id}")
