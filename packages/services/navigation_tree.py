"""Validated tenant navigation. Route targets are registered application pages."""
from fastapi import HTTPException

ROUTES = {
    "/studio": "工作台",
    "/reviews": "审批中心",
    "/files": "文件与附件",
    "/knowledge": "数据与知识库",
    "/costs": "成本观测",
    "/quotas": "配额管理",
    "/sandboxes": "沙箱管理",
    "/studio/quote-analysis": "报价分析",
    "/catalog/agents": "Agent 中心",
    "/catalog/mcp": "MCP 目录",
    "/catalog/skills": "Skill 目录",
    "/catalog/users": "用户管理",
    "/catalog/roles": "角色管理",
    "/catalog/permissions": "权限管理",
    "/catalog/menus": "菜单管理",
    "/catalog/audits": "审计管理",
}

# Stable IDs retain preferences across upgrades.
DEFAULTS = (
    ("studio", None, "工作台", "/studio"),
    ("reviews", None, "审批中心", "/reviews"),
    ("files", None, "文件与附件", "/files"),
    ("knowledge", None, "数据与知识库", "/knowledge"),
    ("costs", None, "成本观测", "/costs"),
    ("quotas", None, "配额管理", "/quotas"),
    ("sandboxes", None, "沙箱管理", "/sandboxes"),
    ("catalog", None, "能力目录", None),
    ("agents", "catalog", "Agent 中心", "/catalog/agents"),
    ("mcp", "catalog", "MCP 目录", "/catalog/mcp"),
    ("skills", "catalog", "Skill 目录", "/catalog/skills"),
    ("users", None, "用户管理", "/catalog/users"),
    ("roles", None, "角色管理", "/catalog/roles"),
    ("permissions", None, "权限管理", "/catalog/permissions"),
    ("menus", None, "菜单管理", "/catalog/menus"),
    ("audits", None, "审计管理", "/catalog/audits"),
)


def default_navigation():
    return [dict(id=id_, parent_id=parent, label=label, path=path, enabled=True)
            for id_, parent, label, path in DEFAULTS]


def normalize_navigation(stored):
    """Read the previous flat catalog preferences without losing order or visibility."""
    if stored is None:
        return default_navigation()
    if stored and "key" in stored[0]:
        defaults = {item["id"]: item for item in default_navigation()}
        old = [item for item in stored if item.get("key") in defaults]
        for item in old:
            if item["key"] != "menus":
                defaults[item["key"]]["enabled"] = bool(item.get("enabled", True))
        children = [defaults[item["key"]] for item in old
                    if defaults[item["key"]]["parent_id"] == "catalog"]
        children += [defaults[k] for k in ("agents", "mcp", "skills")
                     if k not in {item["id"] for item in children}]
        roots = [defaults[k] for k in ("studio", "reviews", "files", "knowledge", "catalog")]
        roots += [defaults[item["key"]] for item in old if defaults[item["key"]]["parent_id"] is None]
        roots += [defaults[k] for k in ("costs", "quotas", "sandboxes", "users", "roles", "permissions", "menus", "audits")
                  if k not in {item["id"] for item in roots}]
        return roots[:5] + children + roots[5:]
    normalized = list(stored)
    existing = {item.get("id") for item in normalized}
    normalized.extend(item for item in default_navigation() if item["id"] not in existing)
    return normalized


def validate_navigation(items):
    if not 1 <= len(items) <= 100:
        raise HTTPException(422, "菜单数量须在 1 到 100 之间")
    by_id = {item["id"]: item for item in items}
    if len(by_id) != len(items):
        raise HTTPException(422, "菜单标识不能重复")
    protected = by_id.get("menus")
    if not protected or protected["parent_id"] is not None or not protected["enabled"] or protected["path"] != "/catalog/menus":
        raise HTTPException(422, "菜单管理必须保留为启用的一级入口")
    for item in items:
        path = item["path"]
        if path is not None:
            if path not in ROUTES:
                raise HTTPException(422, "菜单只能关联已注册的页面")
        seen = set()
        current = item
        while current is not None:
            key = current["id"]
            if key in seen:
                raise HTTPException(422, "菜单不能循环嵌套")
            seen.add(key)
            if len(seen) > 3:
                raise HTTPException(422, "菜单最多支持三级")
            parent = current["parent_id"]
            if parent is not None and parent not in by_id:
                raise HTTPException(422, "父菜单不存在")
            current = by_id.get(parent) if parent is not None else None
    return items


def route_options():
    return [{"path": path, "label": label} for path, label in ROUTES.items()]
