"""Policy-based model routing with shared Redis admission and conservative budget reservations."""
import asyncio
import hashlib
import json
import os
import time
from typing import Literal
import httpx
import redis.asyncio as redis
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from packages.governance.connectors import bounded_json
from packages.security.workbench_gateway import workbench_api_key
from packages.governance.model_usage import record_model_usage
from packages.governance.model_limits import (
    DEEPSEEK_MAX_OUTPUT_TOKENS, is_deepseek, reasoning_options, request_output_limit,
)


class ModelPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1, max_length=100)
    modalities: list[Literal["text", "image"]] = Field(min_length=1)
    tenants: list[str] = Field(min_length=1)
    input_micro_usd_per_million: int = Field(ge=0)
    output_micro_usd_per_million: int = Field(ge=0)
    image_token_reserve: int = Field(default=4096, ge=1, le=100000)
    rpm: int = Field(default=20, ge=1, le=100000)
    daily_micro_usd: int = Field(ge=1)
    timeout: int = Field(default=30, ge=1, le=60)


def policies():
    try:
        raw = json.loads(os.getenv("AGENT_MODEL_POLICIES", "{}"))
        items = {k: ModelPolicy.model_validate(v) for k, v in raw.items()}
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(503, "模型策略配置无效") from None
    from packages.tooling.quota_policy import cached_gateway_overlay
    # 全局覆盖只改限额，不改模型名单和单价。
    rpm, daily = cached_gateway_overlay("")
    if rpm or daily:
        items = {
            name: policy.model_copy(update={
                **({"rpm": rpm} if rpm else {}),
                **({"daily_micro_usd": daily} if daily else {}),
            })
            for name, policy in items.items()
        }
    return items


# Fit to remaining budgets and reserve atomically. Keys share a Redis Cluster slot.
RESERVE = """
local function used(i) return tonumber(redis.call('GET',KEYS[i]) or '0') end
if used(1) >= tonumber(ARGV[1]) or used(2) >= tonumber(ARGV[2]) then
  return {0, 0}
end
local money = math.min(tonumber(ARGV[3]) - used(3), tonumber(ARGV[4]) - used(4))
local input_price = tonumber(ARGV[5])
local output_rate = tonumber(ARGV[6])
local output = tonumber(ARGV[7])
if money < 0 or input_price > money * 1000000 then return {0, 0} end
if output_rate > 0 then
  output = math.min(output, math.floor((money * 1000000 - input_price) / output_rate))
end
if output < 64 then return {0, 0} end
local estimate = math.ceil((input_price + output * output_rate) / 1000000)
for i=1,4 do
  redis.call('INCRBY',KEYS[i],i<=2 and 1 or estimate)
  redis.call('EXPIRE',KEYS[i],i<=2 and 120 or 172800)
end
return {output, estimate}
"""


def tenant_prefix(tenant):
    digest = hashlib.sha256(tenant.encode()).hexdigest()[:32]
    return "agent-os:models:{" + digest + "}"


def tenant_limits(tenant, configured):
    try:
        raw = json.loads(os.getenv("AGENT_TENANT_MODEL_LIMITS", "{}"))
        value = raw.get(tenant, {})
        rpm = int(value.get("rpm", 120))
        daily = int(value.get("daily_micro_usd", sum(p.daily_micro_usd for p in configured.values()
                                                       if tenant in p.tenants)))
        from packages.tooling.quota_policy import cached_gateway_overlay
        overlay_rpm, overlay_daily = cached_gateway_overlay(tenant)
        if overlay_rpm:
            rpm = overlay_rpm
        if overlay_daily:
            daily = overlay_daily
        if rpm < 1 or daily < 1:
            raise ValueError()
        return rpm, daily
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(503, "租户模型预算配置无效") from None


def cost(policy, input_tokens, output_tokens):
    return (input_tokens * policy.input_micro_usd_per_million +
            output_tokens * policy.output_micro_usd_per_million + 999999) // 1000000


def key_prefix(tenant, alias):
    digest = hashlib.sha256(alias.encode()).hexdigest()[:24]
    return tenant_prefix(tenant) + ":model:" + digest


def validate_content(text, images):
    if not text.strip() or len(text.encode()) > 24000 or len(images) > 3:
        raise HTTPException(422, "模型输入超出限制")
    for image in images:
        # Only inline images. No remote URLs are fetched or forwarded.
        import base64
        import re
        match = re.fullmatch(r"data:image/(?:png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", image)
        if not match or len(image) > 1500000:
            raise HTTPException(422, "图片必须是大小受限的 PNG、JPEG 或 WebP")
        try:
            base64.b64decode(match[1], validate=True)
        except ValueError:
            raise HTTPException(422, "图片编码无效") from None


async def generate(user, text, images=(), alias=None, max_tokens=DEEPSEEK_MAX_OUTPUT_TOKENS, system=None,
                   stage="governed_model", *, direct_json=False, structured=False):
    from packages.orchestration.intent import MODEL_FAILURE_TEXT, model_failure_code

    if "agent:invoke" not in user.permissions:
        raise HTTPException(403, "无模型调用权限")
    validate_content(text, images)
    if system is not None and len(system.encode()) > 16000:
        raise HTTPException(422, "系统提示过长")
    if not 64 <= max_tokens <= DEEPSEEK_MAX_OUTPUT_TOKENS:
        raise HTTPException(422, "输出长度无效")
    required = {"text", *({"image"} if images else set())}
    from packages.tooling.quota_policy import load_quota_rows
    await load_quota_rows()
    configured = policies()
    candidates = [(a,p) for a,p in configured.items() if user.tenant_id in p.tenants and
                  required <= set(p.modalities) and (alias is None or a == alias)]
    candidates.sort(key=lambda item: cost(item[1], len(text.encode())+len((system or "").encode())+len(images)*item[1].image_token_reserve+256, max_tokens))
    if not candidates:
        raise HTTPException(503, "没有符合权限与模态要求的模型")
    base = os.getenv("AGENT_LLM_BASE_URL")
    token = workbench_api_key(base)
    if not base or not token:
        raise HTTPException(503, "模型网关未配置")
    failure_code = None
    try:
        client = redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2)
        async with client:
            attempts = 0
            for name, policy in candidates:
                prefix = key_prefix(user.tenant_id, name)
                if await client.exists(prefix + ":open"):
                    continue
                input_estimate = len(text.encode()) + len((system or "").encode()) + 256 + len(images)*policy.image_token_reserve
                deepseek = is_deepseek(policy.model)
                desired = request_output_limit(max_tokens, input_estimate) if deepseek else min(max_tokens, 2048)
                now = int(time.time())
                minute, day = prefix + ":m:" + str(now//60), prefix + ":d:" + str(now//86400)
                root = tenant_prefix(user.tenant_id)
                tenant_minute, tenant_day = root + ":m:" + str(now//60), root + ":d:" + str(now//86400)
                tenant_rpm, tenant_daily = tenant_limits(user.tenant_id, configured)
                effective, estimate = await client.eval(
                    RESERVE, 4, tenant_minute, minute, tenant_day, day,
                    tenant_rpm, policy.rpm, tenant_daily, policy.daily_micro_usd,
                    input_estimate * policy.input_micro_usd_per_million,
                    policy.output_micro_usd_per_million, desired,
                )
                if not effective:
                    continue
                attempts += 1
                content = [{"type": "text", "text": text}] + [
                    {"type": "image_url", "image_url": {"url": image}} for image in images]
                messages = ([{"role": "system", "content": system}] if system else []) + [
                    {"role": "user", "content": content}]
                parameters = {"model": policy.model, "messages": messages, "max_tokens": effective}
                if deepseek:
                    parameters.update(reasoning_options(structured=structured or direct_json))
                if direct_json:
                    parameters["response_format"] = {"type": "json_object"}
                    if deepseek and parameters["reasoning_effort"] == "none":
                        parameters["extra_body"] = {"thinking": {"type": "disabled"}}
                response_code = None
                call_started = time.perf_counter()
                try:
                    async with asyncio.timeout(policy.timeout):
                        from urllib.parse import urlsplit
                        async with httpx.AsyncClient(timeout=policy.timeout, follow_redirects=False,
                            trust_env=urlsplit(base).hostname not in {"localhost","127.0.0.1","::1"}) as http:
                            result = await bounded_json(http, "POST", base.rstrip("/") + "/chat/completions",
                                headers={"Authorization": "Bearer " + token},
                                max_response_bytes=8 * 1024 * 1024, json=parameters)
                    choice = result["choices"][0]
                    answer = choice["message"]["content"]
                    if choice.get("finish_reason") == "length":
                        response_code = "MODEL_OUTPUT_TRUNCATED"
                    elif not isinstance(answer, str) or not answer.strip():
                        response_code = "MODEL_RESPONSE_EMPTY"
                    if response_code:
                        raise ValueError("incomplete response")
                except Exception as exc:
                    failure_code = response_code or model_failure_code(exc)
                    record_model_usage(stage=stage, model=policy.model, price_alias=name, usage=None,
                                       elapsed_ms=(time.perf_counter() - call_started) * 1000,
                                       error_code=failure_code)
                    failures = await client.incr(prefix + ":failures")
                    await client.expire(prefix + ":failures", 60)
                    if failures >= 3:
                        await client.set(prefix + ":open", "1", ex=30)
                    # Unknown usage keeps the reservation. Automatic routing may try
                    # another approved model for transient failures only.
                    permanent = isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500 and exc.response.status_code != 429
                    if alias is None and not permanent and attempts < 3:
                        continue
                    raise HTTPException(503, MODEL_FAILURE_TEXT[failure_code]) from None
                await client.delete(prefix + ":failures")
                usage = result.get("usage") or {}
                ins, outs = usage.get("prompt_tokens"), usage.get("completion_tokens")
                actual = None
                if type(ins) is int and type(outs) is int and 0 <= ins <= 1000000000 and 0 <= outs <= 1000000000:
                    actual = cost(policy, ins, outs)
                    async with client.pipeline(transaction=True) as pipe:
                        pipe.incrby(day, actual-estimate)
                        pipe.incrby(tenant_day, actual-estimate)
                        await pipe.execute()
                record_model_usage(stage=stage, model=policy.model, price_alias=name, usage=usage,
                                   elapsed_ms=(time.perf_counter() - call_started) * 1000)
                return {"answer": answer, "model": name, "estimated_micro_usd": estimate,
                        "effective_max_tokens": effective,
                        "actual_micro_usd": actual, "usage": {k:v for k,v in usage.items()
                        if k in {"prompt_tokens","completion_tokens","total_tokens"} and type(v) is int}}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "模型预算服务暂不可用") from None
    if failure_code:
        raise HTTPException(503, MODEL_FAILURE_TEXT[failure_code])
    raise HTTPException(429, "模型额度不足或熔断中")
