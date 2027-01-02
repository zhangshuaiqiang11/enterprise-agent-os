"""Operator-approved MCP and A2A connectors. URLs and credentials never come from API callers."""
import asyncio
import hashlib
import json
import os
import re
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from packages.governance.platform_models import CapabilityRegistration
from packages.services.catalog_management import admin
from packages.services.iam_service import IamService

NAME = r"^[a-zA-Z0-9_.-]{1,80}$"


class Provider(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mcp", "a2a"]
    url: str
    card_url: str | None = None
    token_env: str | None = None
    internal_agent: str | None = None
    read_only: list[str] = Field(min_length=1, max_length=100)
    tenants: list[str] = Field(min_length=1, max_length=100)
    timeout: int = Field(default=20, ge=1, le=45)

    @field_validator("url", "card_url")
    @classmethod
    def safe_url(cls, value):
        if value is None:
            return value
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
                parsed.username or parsed.password or parsed.fragment or parsed.query):
            raise ValueError("invalid configured endpoint")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("remote endpoints require HTTPS")
        return value


def providers():
    try:
        raw = json.loads(os.getenv("AGENT_CONNECTOR_PROVIDERS", "{}"))
        result = {}
        for k, v in raw.items():
            if not re.fullmatch(NAME, k) or k.startswith("builtin-") or "internal_agent" in v:
                raise ValueError("reserved connector")
            result[k] = Provider.model_validate(v)
        url = os.getenv("MCP_RESOURCE_URL")
        if url:
            from apps.admin_api.routers.mcp_auth import LAB_TENANT_AGENTS
            for agent, tools in {"customer-service": ["get_quote"], "secure-review": ["get_case_review"]}.items():
                tenants = [tenant for tenant, agents in LAB_TENANT_AGENTS.items() if agent in agents]
                if tenants:
                    # Existing trusted internal service route, never supplied by an API caller.
                    result["builtin-" + agent] = Provider.model_construct(kind="mcp", url=url,
                        card_url=None, token_env=None, internal_agent=agent, read_only=tools,
                        tenants=tenants, timeout=30)
        return result
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(503, "连接器配置无效，请联系管理员") from None


def provider_for(name, tenant):
    p = providers().get(name)
    if not p or tenant not in p.tenants:
        raise HTTPException(404, "连接器不存在或未授权")
    return p


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def validate_schema(schema):
    # Reject remote references, including nested ones, before validation.
    def walk(value, depth=0):
        if depth > 32:
            raise ValueError("schema too deep")
        if isinstance(value, dict):
            for k, v in value.items():
                if k in {"$ref", "$dynamicRef", "$id"} and (k == "$id" or not isinstance(v, str) or not v.startswith("#/")):
                    raise ValueError("external reference")
                walk(v, depth + 1)
        elif isinstance(value, list):
            for v in value:
                walk(v, depth + 1)
    if len(encoded(schema)) > 64000 or not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("invalid input schema")
    walk(schema)
    Draft202012Validator.check_schema(schema)


def digest(p, name, schema):
    # Endpoint and token variable changes invalidate existing grants.
    return hashlib.sha256(encoded([p.model_dump(), name, schema])).hexdigest()


def headers(p):
    if not p.token_env:
        return {}
    token = os.getenv(p.token_env)
    if not token:
        raise HTTPException(503, "连接器凭据未配置")
    return {"Authorization": "Bearer " + token}


@asynccontextmanager
async def mcp_client(p, user=None):
    auth = headers(p)
    if p.internal_agent:
        if user is None:
            raise HTTPException(403, "内部连接器需要用户身份")
        from packages.security.mcp_token import create_mcp_token
        auth = {"Authorization": "Bearer " + create_mcp_token(user, p.internal_agent, lifetime_seconds=120)}
    async with httpx.AsyncClient(headers=auth, timeout=p.timeout, follow_redirects=False, trust_env=False) as http:
        async with streamable_http_client(p.url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def bounded_json(http, method, url, *, max_response_bytes=256000, **kwargs):
    async with http.stream(method, url, **kwargs) as response:
        response.raise_for_status()
        data = bytearray()
        async for part in response.aiter_bytes():
            data.extend(part)
            if len(data) > max_response_bytes:
                raise ValueError("response too large")
        return json.loads(data)


async def discover(p, user=None):
    items = []
    try:
        async with asyncio.timeout(p.timeout):
            if p.kind == "mcp":
                async with mcp_client(p, user) as session:
                    cursor = None
                    for _ in range(10):
                        page = await session.list_tools(cursor=cursor)
                        for tool in page.tools:
                            if tool.name in p.read_only:
                                schema = tool.inputSchema
                                validate_schema(schema)
                                items.append({"name": tool.name, "description": (tool.description or "")[:1000],
                                              "schema": schema})
                        cursor = page.nextCursor
                        if not cursor:
                            break
                    else:
                        raise ValueError("too many pages")
            else:
                if not p.card_url:
                    raise ValueError("missing card")
                async with httpx.AsyncClient(headers=headers(p), timeout=p.timeout, follow_redirects=False, trust_env=False) as http:
                    card = await bounded_json(http, "GET", p.card_url)
                # A2A skills accept a text message. The configured URL remains authoritative.
                for skill in card.get("skills", [])[:100]:
                    if skill.get("id") in p.read_only:
                        items.append({"name": skill["id"], "description": str(skill.get("description", ""))[:1000],
                                      "schema": {"type": "object", "properties": {"text": {"type": "string", "maxLength": 12000}},
                                                 "required": ["text"], "additionalProperties": False}})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "连接器发现失败，请检查服务与协议配置") from None
    return items


def allowed(row, user):
    d = row.definition
    return ("agent:invoke" in user.permissions and row.enabled and row.tenant_id == user.tenant_id and
            (user.user_id == d["owner"] or user.user_id in d["users"] or bool(set(user.roles) & set(d["roles"]))))


async def get_allowed(db, rid, user, expected=None):
    row = await db.scalar(select(CapabilityRegistration).where(
        CapabilityRegistration.id == rid, CapabilityRegistration.tenant_id == user.tenant_id))
    if not row or not allowed(row, user):
        raise HTTPException(404, "能力不存在或未授权")
    p = provider_for(row.provider, user.tenant_id)
    if p.kind != row.kind or row.capability not in p.read_only or digest(p, row.capability, row.definition["schema"]) != row.digest:
        raise HTTPException(409, "连接器配置已变化，请重新注册")
    if p.internal_agent:
        from packages.governance.assets import tool_access
        if row.capability not in p.read_only or not await tool_access(db, user, row.capability):
            raise HTTPException(403, "内部能力权限已撤销")
    if expected is not None and expected != row.digest:
        raise HTTPException(409, "能力版本已变化")
    return row, p


async def register(db, user, provider, name, users, roles, request_id):
    admin(user)
    p = provider_for(provider, user.tenant_id)
    if p.internal_agent:
        from packages.governance.assets import tool_access
        if name not in p.read_only or not await tool_access(db, user, name):
            raise HTTPException(403, "内部能力未授权")
    item = next((i for i in await discover(p, user) if i["name"] == name), None)
    if not item:
        raise HTTPException(404, "能力未在允许列表中发现")
    row = CapabilityRegistration(id=uuid4().hex, tenant_id=user.tenant_id, provider=provider,
        capability=name, kind=p.kind, digest=digest(p, name, item["schema"]), enabled=True,
        definition={"schema": item["schema"], "description": item["description"], "owner": user.user_id,
                    "users": users, "roles": roles})
    db.add(row)
    IamService(db)._audit(user, "connector.register", "capability", row.id,
                          {"provider": provider, "capability": name}, request_id)
    await db.commit()
    return row


async def call(db, user, rid, arguments, expected=None):
    row, p = await get_allowed(db, rid, user, expected)
    if len(encoded(arguments)) > 16000:
        raise HTTPException(422, "参数过大")
    try:
        Draft202012Validator(row.definition["schema"]).validate(arguments)
    except Exception:
        raise HTTPException(422, "参数不符合注册时的输入结构") from None
    refs = resource_refs(p, row.capability, arguments)
    if refs:
        from packages.governance.asset_runtime import check_refs
        await check_refs(db, user, refs)
    try:
        async with asyncio.timeout(p.timeout):
            # Check live schema before sending any data to the connector.
            item = next((i for i in await discover(p, user) if i["name"] == row.capability), None)
            if not item or digest(p, row.capability, item["schema"]) != row.digest:
                raise HTTPException(409, "远端能力结构已变化，请重新注册")
            if p.kind == "mcp":
                async with mcp_client(p, user) as session:
                    result = await session.call_tool(row.capability, arguments)
                if result.isError:
                    raise ValueError("tool failed")
                data = result.model_dump(mode="json", exclude_none=True)
            else:
                async with httpx.AsyncClient(headers=headers(p), timeout=p.timeout, follow_redirects=False, trust_env=False) as http:
                    response = await bounded_json(http, "POST", p.url, json={
                        "jsonrpc": "2.0", "id": uuid4().hex, "method": "message/send",
                        "params": {"message": {"role": "user", "messageId": uuid4().hex,
                            "parts": [{"kind": "text", "text": arguments["text"]}],
                            "metadata": {"skillId": row.capability}}}})
                data = response.get("result")
                if not data or response.get("error") or (data.get("status") or {}).get("state") not in {None, "completed"}:
                    raise ValueError("A2A task not completed")
            if len(encoded(data)) > 64000:
                raise ValueError("output too large")
            from packages.services.user_service import UserService
            current = await UserService(db).get_principal(user.user_id)
            if current.tenant_id != user.tenant_id:
                raise HTTPException(403, "租户变化")
            await get_allowed(db, rid, current, row.digest)
            if refs:
                await check_refs(db, current, refs)
            return data
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "能力调用失败或超时") from None


def resource_refs(p, name, arguments):
    """Built-in connectors retain the underlying business resource ACL on replay."""
    if p.internal_agent == "customer-service" and name == "get_quote":
        return [{"kind": "quote", "id": arguments["quote_id"]}]
    if p.internal_agent == "secure-review" and name == "get_case_review":
        return [{"kind": "review", "id": arguments["review_id"]}]
    return []
