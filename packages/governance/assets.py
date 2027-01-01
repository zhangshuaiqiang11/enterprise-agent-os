"""Release lifecycle and tenant ACL for composed agents."""
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select
from packages.database.models import Agent, TenantAgent, User, Role, UserRole
from packages.governance.asset_contract import BINDING, TOOLS, Definition, allowed, model_choices, skill_digest
from packages.governance.asset_models import AgentAsset, AgentRelease, AgentReceipt
from packages.services.catalog_management import admin
from packages.services.iam_service import IamService
from packages.knowledge.library_access import get_base, subjects, scope
from packages.tooling.policy import allowed_tools
from packages.governance.rollout import choose_version

# The existing delegated MCP services are the source of tool authorization.
async def tool_access(db, user, tool):
    _, adapter, _ = TOOLS[tool]
    if tool not in allowed_tools(user, adapter):
        return False
    if adapter == "public-research":
        return True
    if tool == "get_quote":
        from apps.admin_api.routers.mcp_auth import LAB_TENANT_AGENTS
        return adapter in LAB_TENANT_AGENTS.get(user.tenant_id, set())
    link = await db.get(TenantAgent, (user.tenant_id, adapter), populate_existing=True)
    agent = await db.get(Agent, adapter, populate_existing=True)
    return bool(link and link.enabled and agent and agent.enabled)


async def options(db, user):
    admin(user)
    from packages.knowledge.library_models import Library
    identities = await subjects(db, user)
    libraries = []
    for lib in await db.scalars(select(Library).where(Library.tenant_id == user.tenant_id, ~Library.removed)):
        access = scope(lib, user, identities)
        if access.whole or access.granted:
            libraries.append({"id": lib.id, "name": lib.name})
    people = (await db.execute(select(User.id, User.username).where(User.tenant_id == user.tenant_id,
                                                                  User.is_active))).all()
    roles = (await db.execute(select(Role.code, Role.name).join(UserRole, UserRole.role_code == Role.code)
             .join(User, User.id == UserRole.user_id).where(User.tenant_id == user.tenant_id, User.is_active)
             .distinct())).all()
    tools = [{"id": key, "name": val[0]} for key, val in TOOLS.items() if await tool_access(db, user, key)]
    from packages.governance.platform_models import CapabilityRegistration
    from packages.governance.connectors import allowed as connector_allowed
    registrations = (await db.scalars(select(CapabilityRegistration).where(
        CapabilityRegistration.tenant_id == user.tenant_id, CapabilityRegistration.enabled.is_(True)))).all()
    connectors = [{"id": r.id, "name": r.provider + " / " + r.capability} for r in registrations if connector_allowed(r, user)]
    models = model_choices()
    import os
    if os.getenv("AGENT_MODEL_POLICIES", "{}") != "{}":
        from packages.governance.model_gateway import policies
        models = [k for k,p in policies().items() if user.tenant_id in p.tenants][:10]
    from packages.governance.platform_models import CustomSkill
    from packages.governance.custom_skills import allowed as skill_allowed
    skill_rows = (await db.scalars(select(CustomSkill).where(CustomSkill.tenant_id == user.tenant_id,
                                                              CustomSkill.enabled.is_(True)))).all()
    custom = [{"id":r.id,"name":r.name} for r in skill_rows if skill_allowed(r,user)]
    return dict(custom_skills=custom, connectors=connectors, tools=tools, skills=["quote-brief"] if any(t["id"]=="get_quote" for t in tools) else [],
                libraries=libraries, users=[dict(id=i,name=n) for i,n in people],
                roles=[dict(id=i,name=n) for i,n in roles], models=models)


async def validate(db, user, definition):
    choices = await options(db, user)
    for attr, key in (("tools","tools"), ("knowledge_ids","libraries"), ("user_ids","users"), ("role_codes","roles")):
        if set(getattr(definition, attr)) - {item["id"] for item in choices[key]}:
            raise HTTPException(403, "配置包含不可访问能力或授权对象")
    if set(definition.custom_skill_ids) - {item["id"] for item in choices["custom_skills"]}:
        raise HTTPException(403, "自定义 Skill 未授权")
    if set(definition.connector_ids) - {item["id"] for item in choices["connectors"]}:
        raise HTTPException(403, "连接器未授权")
    if set(definition.skills) - set(choices["skills"]):
        raise HTTPException(403, "Skill 未授权")
    if definition.model and definition.model not in choices["models"]:
        raise HTTPException(422, "模型未在服务端允许列表内")
    data = definition.model_dump(mode="json")
    if not definition.connector_ids:
        data.pop("connector_ids", None)
    if not definition.custom_skill_ids:
        data.pop("custom_skill_ids", None)
    else:
        from packages.governance.custom_skills import snapshots
        data["custom_skill_hashes"] = await snapshots(db, user, definition.custom_skill_ids)
    if definition.skills:
        try:
            data["skill_sha256"] = skill_digest()
        except OSError:
            raise HTTPException(503, "可信 Skill 文件不可用") from None
    return data


def config(release):
    return Definition.model_validate({k:v for k,v in release.definition.items() if k not in {"skill_sha256", "custom_skill_hashes"}})


async def load(db, user, agent_id, *, lock=False):
    stmt = select(AgentAsset).where(AgentAsset.agent_id==agent_id, AgentAsset.tenant_id==user.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    asset = await db.scalar(stmt.execution_options(populate_existing=True))
    if not asset:
        raise HTTPException(404,"Agent 不存在或未授权")
    agent = await db.get(Agent, agent_id, populate_existing=True)
    link = await db.get(TenantAgent, (user.tenant_id, agent_id), populate_existing=True)
    if not agent or not link or agent.binding != BINDING:
        raise HTTPException(404,"Agent 不存在或未授权")
    return asset, agent, link


async def release_at(db, agent_id, version):
    release = await db.get(AgentRelease, (agent_id, version), populate_existing=True)
    if not release:
        raise HTTPException(404, "版本不存在")
    return release


async def authorized_release(db, user, agent_id):
    asset, agent, link = await load(db,user,agent_id)
    if not agent.enabled or not link.enabled or agent.version == "0":
        raise HTTPException(404, "Agent 未发布或不可用")
    decision = choose_version(tenant_id=user.tenant_id, user_id=user.user_id, agent_id=agent_id,
                              stable_version=agent.version, candidate_version=agent.candidate_version,
                              canary_percent=agent.canary_percent)
    release = await release_at(db, agent_id, int(decision.version))
    if not release.published or not allowed(config(release), asset.owner_id, user):
        raise HTTPException(404, "Agent 不存在或未授权")
    return asset, release, decision.channel


def audit(db,user,action,target,detail,request_id):
    IamService(db)._audit(user, action, "agent_asset", target, detail, request_id)


async def describe(db,user,agent_id):
    admin(user)
    asset, agent, link = await load(db,user,agent_id)
    releases = (await db.scalars(select(AgentRelease).where(AgentRelease.agent_id==agent_id)
                                .order_by(AgentRelease.version.desc()))).all()
    receipts = (await db.scalars(select(AgentReceipt).where(AgentReceipt.tenant_id==user.tenant_id,
                AgentReceipt.agent_id==agent_id).order_by(AgentReceipt.created_at.desc()).limit(30))).all()
    return dict(id=agent_id, owner_id=asset.owner_id, latest=asset.latest, revision=asset.revision,
                active=int(agent.version) or None, enabled=link.enabled, candidate=agent.candidate_version,
                canary_percent=agent.canary_percent,
                versions=[dict(version=r.version, definition=config(r).model_dump(), tested=r.tested,
                               published=r.published, created_at=r.created_at) for r in releases],
                receipts=[dict(id=r.id, version=r.version, mode=r.mode, status=r.status,
                               metrics=r.metrics, created_at=r.created_at) for r in receipts])


async def save(db,user,definition,request_id,agent_id=None,expected=None):
    data = await validate(db,user,definition)
    if agent_id:
        asset, agent, link = await load(db,user,agent_id,lock=True)
        if asset.revision != expected:
            raise HTTPException(409,"配置已变更，请刷新")
        if asset.latest >= 100:
            raise HTTPException(409,"版本数达到上限")
        asset.latest += 1
        asset.revision += 1
    else:
        agent_id = "asset-" + uuid4().hex
        agent = Agent(id=agent_id,name=definition.name,description=definition.description,
                      protocol="local", binding=BINDING, capability="composition",
                      version="0", canary_percent=0, enabled=True)
        db.add(agent)
        await db.flush()
        asset = AgentAsset(agent_id=agent_id, tenant_id=user.tenant_id, owner_id=user.user_id, latest=1,revision=1)
        db.add_all([asset,TenantAgent(tenant_id=user.tenant_id,agent_id=agent_id,enabled=False)])
        await db.flush()
    db.add(AgentRelease(agent_id=agent_id,version=asset.latest,definition=data,author=user.user_id,
                        tested=False,published=False))
    audit(db,user,"agent_asset.draft",agent_id,{"version":asset.latest},request_id)
    await db.commit()
    return await describe(db,user,agent_id)


async def change(db,user,agent_id,expected,version,action,percent,request_id):
    admin(user)
    asset, agent, link = await load(db,user,agent_id,lock=True)
    if asset.revision != expected:
        raise HTTPException(409,"配置已变更，请刷新")
    if action in ("disable","enable"):
        if action=="enable" and agent.version=="0":
            raise HTTPException(409,"请先发布版本")
        link.enabled = action=="enable"
    else:
        release = await release_at(db,agent_id,version)
        if not release.tested:
            raise HTTPException(409,"请先用真实输入测试该版本")
        definition = config(release)
        data = await validate(db,user,definition)
        if data != release.definition:
            raise HTTPException(409,"Skill 已变化，请保存新版本重新测试")
        if action in ("publish", "canary"):
            import os
            if os.getenv("AGENT_REQUIRE_ARENA_GATE", "true").lower() == "true":
                from packages.governance.platform_models import PlatformEvidence
                gates = (await db.scalars(select(PlatformEvidence).where(
                    PlatformEvidence.tenant_id == user.tenant_id,
                    PlatformEvidence.kind == "release_gate").order_by(PlatformEvidence.created_at.desc()))).all()
                latest = next((g for g in gates if g.data.get("agent_id") == agent_id and g.data.get("version") == version), None)
                if not latest or latest.data.get("passed") is not True:
                    raise HTTPException(409, "请先通过版本对照发布门禁")
                # Recheck current evidence so a later failing comparison invalidates an old gate.
                from packages.governance.quality import evaluate_gate
                comparisons = (await db.scalars(select(PlatformEvidence).where(
                    PlatformEvidence.tenant_id == user.tenant_id,
                    PlatformEvidence.kind == "version_arena").order_by(
                        PlatformEvidence.created_at.desc()).limit(1000))).all()
                if not evaluate_gate([r for r in comparisons if r.data.get("agent_id") == agent_id], version)["passed"]:
                    raise HTTPException(409, "最新版本对照未通过，请重新评估")
        if action == "canary":
            if agent.version == "0" or str(version)==agent.version or not 1<=percent<=99:
                raise HTTPException(422,"灰度需要不同的已测试版本及 1–99% 流量")
            stable = config(await release_at(db,agent_id,int(agent.version)))
            if (set(stable.user_ids),set(stable.role_codes)) != (set(definition.user_ids),set(definition.role_codes)):
                raise HTTPException(422,"灰度版本必须保持调用者 ACL 一致")
            release.published = True
            agent.candidate_version, agent.canary_percent = str(version), percent
        else:
            if action=="rollback" and not release.published:
                raise HTTPException(409,"仅能回滚至已发布版本")
            release.published = True
            agent.name, agent.description = definition.name, definition.description
            agent.version, agent.candidate_version, agent.canary_percent = str(version), None, 0
            link.enabled = True
    asset.revision += 1
    audit(db,user,"agent_asset."+action,agent_id,{"version":version,"percent":percent},request_id)
    await db.commit()
    return await describe(db,user,agent_id)
