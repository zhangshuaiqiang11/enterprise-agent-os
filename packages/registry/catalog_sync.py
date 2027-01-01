"""Publish content-addressed, non-secret catalog references to Nacos config."""
import asyncio
import hashlib
import json
import logging
import os

import httpx
from sqlalchemy import select
from packages.database.session import SessionLocal
from packages.database.models import Agent, TenantAgent
from packages.governance.asset_models import AgentAsset
from packages.governance.platform_models import CapabilityRegistration, CustomSkill


async def manifest(db, tenant):
    agents = (await db.execute(select(Agent.id, Agent.version).join(
        AgentAsset, AgentAsset.agent_id == Agent.id).join(TenantAgent, TenantAgent.agent_id == Agent.id)
        .where(AgentAsset.tenant_id == tenant, TenantAgent.tenant_id == tenant,
               TenantAgent.enabled.is_(True), Agent.enabled.is_(True), Agent.version != "0"))).all()
    tools = (await db.execute(select(CapabilityRegistration.id, CapabilityRegistration.kind,
        CapabilityRegistration.digest).where(CapabilityRegistration.tenant_id == tenant,
                                              CapabilityRegistration.enabled.is_(True)))).all()
    skills = (await db.execute(select(CustomSkill.id, CustomSkill.revision).where(
        CustomSkill.tenant_id == tenant, CustomSkill.enabled.is_(True)))).all()
    return {"schema": 1, "tenant_ref": hashlib.sha256(tenant.encode()).hexdigest()[:16],
            "agents": [{"id": a, "version": v} for a,v in sorted(agents)],
            "connectors": [{"id": a, "kind": k, "digest": d} for a,k,d in sorted(tools)],
            "skills": [{"id": a, "revision": v} for a,v in sorted(skills)]}


async def publish(payload, client=None):
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(content.encode()).hexdigest()
    data_id = f"enterprise-agent-os.catalog.{payload['tenant_ref']}.{digest}.json"
    namespace = os.getenv("NACOS_NAMESPACE", "public")
    group = os.getenv("NACOS_GROUP", "AGENT_PLATFORM")
    async def send(c):
        base = os.environ.get("NACOS_BASE_URL", "").rstrip("/")
        if not base or not os.getenv("NACOS_USERNAME") or not os.getenv("NACOS_PASSWORD"):
            raise RuntimeError("Nacos 配置缺失")
        login = await c.post(base + "/nacos/v3/auth/user/login", data={
            "username": os.environ["NACOS_USERNAME"], "password": os.environ["NACOS_PASSWORD"]})
        if login.status_code != 200:
            raise RuntimeError(f"Nacos 登录失败 HTTP {login.status_code}")
        token = login.json().get("accessToken")
        if not token:
            raise RuntimeError("Nacos 未返回访问令牌")
        headers = {"accessToken": token}
        params = {"namespaceId": namespace, "groupName": group, "dataId": data_id}
        async def read():
            r = await c.get(base + "/nacos/v3/client/cs/config", params=params, headers=headers)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            body = r.json()
            if body.get("code") != 0:
                raise RuntimeError("Nacos 配置读取失败")
            return (body.get("data") or {}).get("content")
        old = await read()
        if old is not None and old != content:
            raise RuntimeError("Nacos 配置 ID 冲突，已停止写入")
        if old is None:
            r = await c.post(base + "/nacos/v3/admin/cs/config", headers=headers,
                             data={**params, "content": content, "type": "json"})
            r.raise_for_status()
            body = r.json()
            if body.get("code") != 0 or body.get("data") is not True:
                raise RuntimeError("Nacos 配置发布失败")
        if await read() != content:
            raise RuntimeError("Nacos 回读校验失败")
        return {"data_id": data_id, "group": group, "namespace": namespace, "sha256": digest}
    if client is not None:
        return await send(client)
    async with httpx.AsyncClient(timeout=8, trust_env=False) as c:
        return await send(c)


async def sync_tenant(tenant):
    async with SessionLocal() as db:
        payload = await manifest(db, tenant)
    return await publish(payload)


async def run_sync():
    if not os.getenv("NACOS_BASE_URL") or os.getenv("NACOS_CATALOG_SYNC_ENABLED", "true").lower() != "true":
        return
    from packages.database.models import Tenant
    last = {}
    while True:
        try:
            async with SessionLocal() as db:
                tenants = (await db.scalars(select(Tenant.id))).all()
            for tenant in tenants:
                try:
                    async with SessionLocal() as db:
                        payload = await manifest(db, tenant)
                    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
                    if last.get(tenant) != fingerprint:
                        await publish(payload)
                        last[tenant] = fingerprint
                except Exception as exc:
                    logging.getLogger(__name__).warning("Nacos catalog sync failed: %s", type(exc).__name__)
        except Exception as exc:
            logging.getLogger(__name__).warning("Nacos catalog scan failed: %s", type(exc).__name__)
        await asyncio.sleep(60)
