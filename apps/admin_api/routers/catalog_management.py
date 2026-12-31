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
