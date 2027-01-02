"""沙箱隔离约定。

本平台用「一次运行一台沙箱」：
- 一次审计、一次 Coding 构建、一次预览、一次调试创建，各自独立容器
- 租户和账号只决定谁能看见、谁能操作，不拿来共用沙箱
- 一次会话可以产生多次运行，每次运行重新开箱，避免上一轮文件串到下一轮

OpenSandbox 元数据只能写 ASCII，所以租户和所有者在现场标签里用短哈希。
真实租户号、用户号仍保存在平台台账。
"""

from __future__ import annotations

import hashlib
import re

ISOLATION_SCOPE = "run"
SAFE_TOKEN = re.compile(r"^[A-Za-z0-9._-]+$")


def scope_token(value: str) -> str:
    """把租户号或用户号收成 OpenSandbox 能接受的短标签。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def require_token(name: str, value: str) -> str:
    """运行号、组件名必须是 ASCII，避免创建沙箱时被服务端拒绝。"""
    text = (value or "").strip()
    if not text or not SAFE_TOKEN.fullmatch(text):
        raise ValueError(f"{name} 只能包含字母、数字、点、下划线和短横线。")
    return text


def run_metadata(
    *,
    component: str,
    run_id: str,
    tenant_id: str,
    owner_id: str,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """生成一次运行对应的现场标签。禁止按人或按会话复用。"""
    metadata = {
        "app": "enterprise-agent-os",
        "component": require_token("component", component),
        "isolation": ISOLATION_SCOPE,
        "run_id": require_token("run_id", run_id),
        "tenant_scope": scope_token(tenant_id),
        "owner_scope": scope_token(owner_id),
    }
    if extra:
        for key, value in extra.items():
            metadata[require_token("metadata_key", key)] = require_token("metadata_value", value)
    return metadata


def metadata_belongs_to_tenant(metadata: dict | None, tenant_id: str) -> bool:
    """判断现场标签是否属于当前租户。对不上就当别人的沙箱。"""
    meta = metadata or {}
    if meta.get("tenant_id"):
        return meta.get("tenant_id") == tenant_id
    if meta.get("tenant_scope"):
        return meta.get("tenant_scope") == scope_token(tenant_id)
    return False
