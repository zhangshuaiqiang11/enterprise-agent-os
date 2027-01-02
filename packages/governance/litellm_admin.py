"""通过 LiteLLM 管理接口读写密钥和模型限额。明文密钥不回传给前端。"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from packages.security.workbench_gateway import workbench_api_key


def _root_url() -> str:
    base = os.getenv("AGENT_LLM_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise HTTPException(503, "模型网关地址未配置")
    return base[:-3] if base.endswith("/v1") else base


def _master_key() -> str:
    key = os.getenv("LITELLM_MASTER_KEY", "").strip()
    if not key:
        raise HTTPException(503, "模型网关管理凭据未配置")
    return key


def _safe_key_view(info: dict) -> dict:
    return {
        "key_alias": info.get("key_alias") or info.get("key_name") or "未命名密钥",
        "models": info.get("models") or [],
        "rpm_limit": info.get("rpm_limit"),
        "tpm_limit": info.get("tpm_limit"),
        "max_parallel_requests": info.get("max_parallel_requests"),
        "max_budget": info.get("max_budget"),
        "budget_duration": info.get("budget_duration"),
        "spend": info.get("spend"),
        "expires": info.get("expires"),
    }


async def _request(method: str, path: str, **kwargs) -> httpx.Response:
    headers = {"Authorization": "Bearer " + _master_key()}
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            return await client.request(method, _root_url() + path, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "模型网关管理接口暂不可用") from exc


async def snapshot() -> dict:
    workbench = workbench_api_key(os.getenv("AGENT_LLM_BASE_URL", ""))
    keys = []
    if workbench:
        response = await _request("GET", "/key/info", params={"key": workbench})
        if response.is_success:
            payload = response.json()
            info = payload.get("info") if isinstance(payload, dict) else None
            keys.append(_safe_key_view(info or payload or {}))
        else:
            keys.append({"key_alias": "enterprise-agent-os-workbench", "error": f"读取失败 HTTP {response.status_code}"})
    models = []
    model_response = await _request("GET", "/model/info")
    if model_response.is_success:
        payload = model_response.json()
        rows = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(rows, list):
            for item in rows:
                params = item.get("litellm_params") or {}
                info = item.get("model_info") or {}
                models.append({
                    "model_name": item.get("model_name"),
                    "rpm": params.get("rpm") if params.get("rpm") is not None else info.get("rpm"),
                    "tpm": params.get("tpm") if params.get("tpm") is not None else info.get("tpm"),
                    "max_parallel_requests": params.get("max_parallel_requests")
                    if params.get("max_parallel_requests") is not None
                    else info.get("max_parallel_requests"),
                })
    spend = None
    spend_response = await _request("GET", "/global/spend")
    if spend_response.is_success:
        spend = spend_response.json()
    return {
        "base_url_host": urlsplit(_root_url()).hostname,
        "keys": keys,
        "models": models,
        "spend": spend,
        "workbench_configured": bool(workbench),
    }


async def update_workbench_key(body: dict) -> dict:
    workbench = workbench_api_key(os.getenv("AGENT_LLM_BASE_URL", ""))
    if not workbench:
        raise HTTPException(503, "工作台模型密钥未配置")
    payload = {"key": workbench}
    for field in ("rpm_limit", "tpm_limit", "max_parallel_requests", "max_budget", "budget_duration"):
        if field in body and body[field] is not None:
            payload[field] = body[field]
    response = await _request("POST", "/key/update", json=payload)
    if not response.is_success:
        raise HTTPException(502, f"更新 LiteLLM 密钥限额失败（HTTP {response.status_code}）")
    return (await snapshot())["keys"][0] if workbench else {}


async def update_model_limits(model_name: str, body: dict) -> dict:
    info = await _request("GET", "/model/info")
    if not info.is_success:
        raise HTTPException(502, "无法读取 LiteLLM 模型限额")
    rows = info.json().get("data") or []
    target = next((item for item in rows if item.get("model_name") == model_name), None)
    if target is None:
        raise HTTPException(404, "模型不存在")
    params = dict(target.get("litellm_params") or {})
    for field in ("rpm", "tpm", "max_parallel_requests"):
        if field in body and body[field] is not None:
            params[field] = body[field]
    # 管理接口按模型名更新运行中限额；配置文件仍是进程重启后的底稿。
    response = await _request("POST", "/model/update", json={
        "model_name": model_name,
        "litellm_params": {
            key: params[key]
            for key in ("model", "api_base", "rpm", "tpm", "max_parallel_requests",
                        "input_cost_per_token", "output_cost_per_token")
            if key in params
        },
        "model_info": target.get("model_info") or {},
    })
    if not response.is_success:
        raise HTTPException(502, f"更新 LiteLLM 模型限额失败（HTTP {response.status_code}）")
    _persist_model_limits(model_name, body)
    models = (await snapshot())["models"]
    return next((item for item in models if item.get("model_name") == model_name), {"model_name": model_name})


def _persist_model_limits(model_name: str, body: dict) -> None:
    """把模型 RPM/TPM 写回本地配置，避免网关重启后回到旧值。"""
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "infra" / "litellm" / "config.yaml"
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    current = None
    in_params = False
    updated = []
    pending = {key: body[key] for key in ("rpm", "tpm", "max_parallel_requests") if body.get(key) is not None}
    seen = set()
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("- model_name:"):
            if current == model_name and pending:
                indent = "      "
                for key, value in pending.items():
                    if key not in seen:
                        updated.append(f"{indent}{key}: {value}")
            current = stripped.split(":", 1)[1].strip()
            in_params = False
            seen = set()
        elif stripped.startswith("litellm_params:"):
            in_params = True
        elif current == model_name and in_params:
            for key in list(pending):
                if stripped.startswith(key + ":"):
                    indent = line[: len(line) - len(line.lstrip())]
                    line = f"{indent}{key}: {pending[key]}"
                    seen.add(key)
                    break
        updated.append(line)
    if current == model_name and pending:
        indent = "      "
        for key, value in pending.items():
            if key not in seen:
                updated.append(f"{indent}{key}: {value}")
    path.write_text("\n".join(updated) + "\n", encoding="utf-8")
