"""Version-pinned, permission-scoped prompt skills."""
import hashlib
from fastapi import HTTPException
from sqlalchemy import select
from packages.governance.platform_models import CustomSkill
from packages.governance.connectors import encoded


def allowed(row, user):
    return (row.tenant_id == user.tenant_id and row.enabled and "agent:invoke" in user.permissions and
            (row.owner == user.user_id or user.user_id in row.audience.get("users", []) or
             bool(set(user.roles) & set(row.audience.get("roles", [])))))


def digest(row):
    return hashlib.sha256(encoded([row.id, row.revision, row.instructions])).hexdigest()


async def get(db, user, rid, expected=None):
    row = await db.scalar(select(CustomSkill).where(CustomSkill.id == rid, CustomSkill.tenant_id == user.tenant_id)
                          .execution_options(populate_existing=True))
    if not row or not allowed(row, user):
        raise HTTPException(404, "Skill 不存在或未授权")
    if expected and digest(row) != expected:
        raise HTTPException(409, "Skill 已修改，请保存并测试新版本")
    return row


async def snapshots(db, user, ids):
    return {rid: digest(await get(db, user, rid)) for rid in ids}
