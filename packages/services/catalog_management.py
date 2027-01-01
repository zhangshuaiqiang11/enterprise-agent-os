"""Tenant catalog administration with fixed adapter templates."""
from uuid import uuid4
from sqlalchemy import select
from fastapi import HTTPException
from packages.database.models import Agent, TenantAgent, ManagedAgent, NavigationPreference
from packages.adapters.managed_alias import TEMPLATES
from packages.services.iam_service import require_iam_admin, IamService


def admin(user):
    from packages.services.iam_service import IamServiceError
    try:
        require_iam_admin(user)
    except IamServiceError as exc:
        raise HTTPException(exc.status_code, exc.message) from None


def serialize(agent, enabled, managed=None):
    return {"id": agent.id, "name": agent.name, "description": agent.description,
            "protocol": agent.protocol, "capability": agent.capability, "version": agent.version,
            "enabled": enabled, "managed": managed is not None,
            "candidate_version": agent.candidate_version, "canary_percent": agent.canary_percent,
            "template_id": managed.template_id if managed else None,
            "kind": "composition" if agent.binding == "governed-composition-v1" else "adapter"}


class CatalogManagement:
    def __init__(self, db, user, request_id):
        admin(user)
        self.db, self.user, self.request_id = db, user, request_id

    def audit(self, action, target, detail):
        IamService(self.db)._audit(self.user, action, "catalog", target, detail, self.request_id)

    async def list_agents(self):
        rows = (await self.db.execute(select(Agent, TenantAgent.enabled, ManagedAgent)
            .join(TenantAgent, TenantAgent.agent_id == Agent.id)
            .outerjoin(ManagedAgent, ManagedAgent.agent_id == Agent.id)
            .where(TenantAgent.tenant_id == self.user.tenant_id,
                (ManagedAgent.tenant_id.is_(None) | (ManagedAgent.tenant_id == self.user.tenant_id)))
            .order_by(Agent.name))).all()
        return [serialize(a, e, m) for a, e, m in rows]

    async def templates(self):
        rows = (await self.db.scalars(select(Agent).join(TenantAgent, TenantAgent.agent_id == Agent.id)
            .where(TenantAgent.tenant_id == self.user.tenant_id, TenantAgent.enabled.is_(True),
                Agent.enabled.is_(True), Agent.id.in_(TEMPLATES)))).all()
        return [{"id": a.id, "name": a.name, "description": a.description} for a in rows]

    async def create(self, name, description, template_id):
        if template_id not in {t["id"] for t in await self.templates()}:
            raise HTTPException(403, "模板不存在或未授权")
        base = await self.db.get(Agent, template_id)
        protocol, binding = TEMPLATES[template_id]
        agent = Agent(id="managed-" + uuid4().hex, name=name, description=description,
                      protocol=protocol, binding=binding, capability=base.capability,
                      version=base.version, enabled=True, canary_percent=0)
        self.db.add(agent)
        await self.db.flush()
        managed = ManagedAgent(agent_id=agent.id, tenant_id=self.user.tenant_id, template_id=template_id)
        self.db.add_all([managed, TenantAgent(tenant_id=self.user.tenant_id, agent_id=agent.id, enabled=True)])
        self.audit("agent.create", agent.id, {"template_id": template_id})
        await self.db.flush()
        return serialize(agent, True, managed)

    async def update(self, agent_id, changes):
        managed = await self.db.scalar(select(ManagedAgent).where(
            ManagedAgent.agent_id == agent_id, ManagedAgent.tenant_id == self.user.tenant_id).with_for_update())
        if not managed:
            raise HTTPException(404, "当前租户无可管理的自建 Agent")
        agent = await self.db.get(Agent, agent_id)
        link = await self.db.get(TenantAgent, (self.user.tenant_id, agent_id))
        if not agent or not link:
            raise HTTPException(404, "Agent 不存在")
        if changes.get("enabled") is True and managed.template_id not in {t["id"] for t in await self.templates()}:
            raise HTTPException(409, "模板已停用或撤销授权")
        for field in ("name", "description"):
            if changes.get(field) is not None:
                setattr(agent, field, changes[field])
        if changes.get("enabled") is not None:
            link.enabled = changes["enabled"]
        self.audit("agent.update", agent_id, changes)
        await self.db.flush()
        return serialize(agent, link.enabled, managed)
