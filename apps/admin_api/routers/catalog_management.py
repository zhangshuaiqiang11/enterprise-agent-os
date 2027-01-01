"""Tenant administration for the capability catalog and sidebar."""
from hashlib import sha256
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.admin_api.routers.mcp_auth import LAB_TENANT_AGENTS
from packages.database.models import NavigationPreference
from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services.catalog_management import CatalogManagement, admin
from packages.services.user_service import Principal
from packages.tooling.policy import allowed_skills
from packages.tooling.skill_loader import SKILL_CATALOG

router = APIRouter(prefix="/api/v1/management", tags=["目录管理"])

from packages.services.navigation_tree import normalize_navigation, validate_navigation, route_options


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AgentCreate(StrictBody):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    template_id: Literal["secure-review", "patent-planner"]


class AgentUpdate(StrictBody):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None


class MenuItem(StrictBody):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    parent_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    label: str = Field(min_length=1, max_length=40)
    path: str | None = Field(default=None, max_length=100)
    enabled: bool = True


class MenuUpdate(StrictBody):
    items: list[MenuItem] = Field(min_length=1, max_length=100)


def service(user, db, request):
    return CatalogManagement(db, user, getattr(request.state, "request_id", "unknown"))


@router.get("/agents")
async def list_agents(request: Request, user: Principal = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    items = await service(user, db, request).list_agents()
    return {"total": len(items), "items": items}


@router.get("/agents/templates")
async def agent_templates(request: Request, user: Principal = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    items = await service(user, db, request).templates()
    return {"items": items}


@router.post("/agents", status_code=201)
async def create_agent(body: AgentCreate, request: Request, user: Principal = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    result = await service(user, db, request).create(**body.model_dump())
    await db.commit()
    return result


@router.patch("/agents/{agent_id}")
async def update_agent(agent_id: str, body: AgentUpdate, request: Request,
                       user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise HTTPException(422, "请提供需要修改的字段")
    result = await service(user, db, request).update(agent_id, changes)
    await db.commit()
    return result


@router.delete("/agents/{agent_id}")
async def disable_agent(agent_id: str, request: Request, user: Principal = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    result = await service(user, db, request).update(agent_id, {"enabled": False})
    await db.commit()
    return result


@router.get("/skills")
async def list_skills(user: Principal = Depends(get_current_user)):
    admin(user)
    agents = LAB_TENANT_AGENTS.get(user.tenant_id, set()) | {"public-research"}
    items = []
    for name, meta in SKILL_CATALOG.items():
        assigned = sorted(agent for agent in agents if name in allowed_skills(user, agent))
        if not assigned:
            continue
        path = meta["trusted_file"]
        digest = sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        items.append({"name": name, "description": meta["description"], "agents": assigned,
                      "source": "skills/" + name + "/SKILL.md", "trusted_sha256": digest,
                      "available": digest is not None})
    return {"total": len(items), "items": items}


@router.get("/navigation")
async def get_navigation(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    pref = await db.get(NavigationPreference, user.tenant_id)
    return {"items": normalize_navigation(pref.settings if pref else None), "routes": route_options()}


@router.put("/navigation")
async def update_navigation(body: MenuUpdate, request: Request, user: Principal = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)):
    manager = service(user, db, request)
    items = validate_navigation([item.model_dump() for item in body.items])
    pref = await db.get(NavigationPreference, user.tenant_id)
    if pref:
        pref.settings = items
    else:
        db.add(NavigationPreference(tenant_id=user.tenant_id, settings=items))
    manager.audit("navigation.update", user.tenant_id, {"items": items})
    await db.commit()
    return {"items": items, "routes": route_options()}


# Composed assets use immutable version definitions, independent of legacy aliases.
from packages.governance import assets as composed
from packages.governance.asset_contract import Definition
from packages.governance.asset_models import AgentReceipt
from packages.governance.asset_runtime import run_nodes, metrics
from packages.orchestration.governed import plan
from uuid import uuid4


class Draft(StrictBody):
    definition: Definition
    expected: int | None = Field(default=None, ge=1)


class ReleaseAction(StrictBody):
    expected: int = Field(ge=1)
    version: int = Field(ge=1)
    action: Literal["publish","rollback","canary","disable","enable"]
    percent: int = Field(default=0, ge=0, le=99)


class TestAsset(StrictBody):
    expected: int = Field(ge=1)
    version: int = Field(ge=1)
    text: str = Field(min_length=1,max_length=2000)
    expected_text: list[str] = Field(default_factory=list,max_length=5)


@router.get("/compositions/options")
async def composition_options(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await composed.options(db,user)


@router.post("/compositions", status_code=201)
async def composition_create(body: Draft, request: Request, user: Principal = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    return await composed.save(db,user,body.definition,request.state.request_id)


@router.get("/compositions/{agent_id}")
async def composition_detail(agent_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await composed.describe(db,user,agent_id)


@router.put("/compositions/{agent_id}")
async def composition_draft(agent_id: str, body: Draft, request: Request, user: Principal = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)):
    return await composed.save(db,user,body.definition,request.state.request_id,agent_id,body.expected)


@router.post("/compositions/{agent_id}/release")
async def composition_release(agent_id: str, body: ReleaseAction, request: Request,
                              user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await composed.change(db,user,agent_id,body.expected,body.version,body.action,body.percent,request.state.request_id)


@router.post("/compositions/{agent_id}/test")
async def composition_test(agent_id: str, body: TestAsset, request: Request,
                           user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    admin(user)
    if any(not t.strip() or len(t)>200 for t in body.expected_text):
        raise HTTPException(422,"每条预期证据需为 1–200 字")
    asset, _, _ = await composed.load(db,user,agent_id)
    if asset.revision != body.expected:
        raise HTTPException(409,"配置已变更，请刷新")
    release = await composed.release_at(db,agent_id,body.version)
    definition = composed.config(release)
    if await composed.validate(db,user,definition) != release.definition:
        raise HTTPException(409,"Skill 已变化，请保存新版本")
    from packages.governance.asset_runtime import prepare_nodes
    nodes = await prepare_nodes(user, body.text, definition)
    if definition.connector_ids:
        import json
        if {json.loads(n.argument)["id"] for n in nodes if n.capability == "connector"} != set(definition.connector_ids):
            raise HTTPException(422, "测试输入必须覆盖全部绑定连接器")
    expected_caps = ({"connector"} if definition.connector_ids else set()) | set(definition.tools) | set(definition.skills) | ({"knowledge"} if definition.knowledge_ids else set()) | ({"model"} if definition.model else set())
    if expected_caps != {n.capability for n in nodes} or set(definition.knowledge_ids) != {n.argument for n in nodes if n.capability=="knowledge"}:
        raise HTTPException(422,"测试输入必须覆盖本版本全部绑定能力")
    digest = release.definition.get("skill_sha256")
    await db.commit()
    result, refs, answer = await run_nodes(user,body.text,nodes,definition,digest,request.state.request_id,
                                          release.definition.get("custom_skill_hashes"))
    from packages.governance.asset_runtime import fresh, check_refs
    user = await fresh(user)
    admin(user)
    asset, _, _ = await composed.load(db,user,agent_id,lock=True)
    if asset.revision != body.expected:
        raise HTTPException(409,"测试期间配置已变更")
    release = await composed.release_at(db,agent_id,body.version)
    await check_refs(db,user,refs)
    if await composed.validate(db,user,definition) != release.definition:
        raise HTTPException(409,"测试期间能力已变更")
    matched = sum(t.strip() in answer for t in body.expected_text)
    release.tested = result["status"]=="completed" and bool(body.expected_text) and matched==len(body.expected_text)
    asset.revision += 1
    db.add(AgentReceipt(id=uuid4().hex, tenant_id=user.tenant_id, actor=user.user_id,
                        agent_id=agent_id, version=body.version, mode="test",
                        status="completed" if release.tested else "failed", metrics=metrics(result) | {"assertions":len(body.expected_text),"matched":matched}))
    composed.audit(db,user,"agent_asset.test",agent_id,{"version":body.version,"passed":release.tested},request.state.request_id)
    await db.commit()
    return dict(detail=await composed.describe(db,user,agent_id), answer=answer,
                passed=release.tested)
