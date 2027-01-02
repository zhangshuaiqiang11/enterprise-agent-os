from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    IamAuditLog,
    Permission,
    Role,
    RolePermission,
    TenantRolePermissionOverride,
    User,
    UserRole,
)
from packages.services.user_service import Principal
from packages.repositories.role_permissions import effective_role_permissions
from sqlalchemy.dialects.postgresql import insert as pg_insert

LOCKED_ADMIN_ROLE = "iam_admin"
LOCKED_ADMIN_PERMISSION = "iam:manage"


class IamServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def require_iam_admin(user: Principal) -> None:
    if LOCKED_ADMIN_PERMISSION not in user.permissions:
        raise IamServiceError("FORBIDDEN", "当前账号缺少 iam:manage 权限管理能力。", 403)


class IamService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _audit(
        self,
        actor: Principal,
        action: str,
        target_type: str,
        target_id: str,
        detail: dict,
        request_id: str,
    ) -> None:
        self.db.add(
            IamAuditLog(
                id=f"iam-{uuid4().hex[:16]}",
                tenant_id=actor.tenant_id,
                actor_user_id=actor.user_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                detail=detail,
                request_id=request_id or "unknown",
            )
        )

    async def set_knowledge_clearance(self, actor, target_user_id, clearance, request_id):
        require_iam_admin(actor)
        if actor.user_id == target_user_id:
            raise IamServiceError("SELF_CHANGE", "不能修改本人的知识密级权限。", 403)
        target = await self.db.scalar(select(User).where(
            User.id == target_user_id, User.tenant_id == actor.tenant_id).with_for_update())
        if not target:
            raise IamServiceError("NOT_FOUND", "用户不存在。", 404)
        before = target.knowledge_clearance
        target.knowledge_clearance = clearance
        self._audit(actor, "user.knowledge_clearance", "user", target.id,
                    {"before": before, "after": clearance}, request_id)
        await self.db.flush()

    async def list_tenant_users(self, actor: Principal) -> list[dict]:
        require_iam_admin(actor)
        users = list(
            (
                await self.db.scalars(
                    select(User)
                    .where(User.tenant_id == actor.tenant_id)
                    .order_by(User.id.asc())
                )
            ).all()
        )
        if not users:
            return []

        user_ids = [u.id for u in users]
        ur_rows = list(
            (
                await self.db.execute(
                    select(UserRole.user_id, UserRole.role_code).where(
                        UserRole.user_id.in_(user_ids)
                    )
                )
            ).all()
        )
        role_perms = await effective_role_permissions(self.db, actor.tenant_id)

        user_roles: dict[str, list[str]] = {}
        for uid, role_code in ur_rows:
            user_roles.setdefault(uid, []).append(role_code)

        result = []
        for u in users:
            roles = sorted(user_roles.get(u.id, []))
            perms = sorted({p for r in roles for p in role_perms.get(r, set())})
            result.append(
                {
                    "user_id": u.id,
                    "username": u.username,
                    "tenant_id": u.tenant_id,
                    "is_active": u.is_active,
                    "created_at": u.created_at.isoformat() if u.created_at else None,
                    "knowledge_clearance": u.knowledge_clearance,
                    "roles": roles,
                    "permissions": perms,
                }
            )
        return result

    async def assign_role(
        self,
        actor: Principal,
        target_user_id: str,
        role_code: str,
        request_id: str,
    ) -> dict:
        require_iam_admin(actor)
        target = await self.db.scalar(
            select(User).where(
                User.id == target_user_id,
                User.tenant_id == actor.tenant_id,
            )
        )
        if target is None:
            raise IamServiceError("USER_NOT_FOUND", "用户不存在或不在当前租户。", 404)

        role = await self.db.scalar(select(Role).where(Role.code == role_code))
        if role is None:
            raise IamServiceError("ROLE_NOT_FOUND", f"角色 {role_code} 不存在。", 404)

        permissions = await effective_role_permissions(self.db, actor.tenant_id)
        if not permissions.get(role.code, set()).issubset(set(actor.permissions)):
            raise IamServiceError("ROLE_ESCALATION_DENIED", "不能授予超出当前账号权限的角色。", 403)

        existing = await self.db.scalar(
            select(UserRole).where(
                UserRole.user_id == target.id,
                UserRole.role_code == role.code,
            )
        )
        if existing is None:
            self.db.add(UserRole(user_id=target.id, role_code=role.code))
            self._audit(
                actor,
                action="user.role.grant",
                target_type="user",
                target_id=target.id,
                detail={"username": target.username, "role_code": role.code},
                request_id=request_id,
            )
            await self.db.flush()

        return {"user_id": target.id, "role_code": role.code}

    async def revoke_role(
        self,
        actor: Principal,
        target_user_id: str,
        role_code: str,
        request_id: str,
    ) -> None:
        require_iam_admin(actor)
        target = await self.db.scalar(
            select(User).where(
                User.id == target_user_id,
                User.tenant_id == actor.tenant_id,
            )
        )
        if target is None:
            raise IamServiceError("USER_NOT_FOUND", "用户不存在或不在当前租户。", 404)

        # 防止管理员误操作撤掉自己的 iam_admin 角色导致控制台锁死
        if target.id == actor.user_id and role_code == LOCKED_ADMIN_ROLE:
            raise IamServiceError(
                "SELF_LOCKOUT_DENIED",
                "不能移除自己的 iam_admin 角色，避免管理控制台锁死。",
                409,
            )

        if target.id == actor.user_id:
            effective = await effective_role_permissions(self.db, actor.tenant_id)
            if LOCKED_ADMIN_PERMISSION in effective.get(role_code, set()):
                raise IamServiceError(
                    "SELF_LOCKOUT_DENIED",
                    "不能撤销自己持有管理权限的角色，避免管理控制台锁死。",
                    409,
                )

        existing = await self.db.scalar(
            select(UserRole).where(
                UserRole.user_id == target.id,
                UserRole.role_code == role_code,
            )
        )
        if existing is None:
            raise IamServiceError("ASSIGNMENT_NOT_FOUND", "该用户未绑定此角色。", 404)

        await self.db.delete(existing)
        self._audit(
            actor,
            action="user.role.revoke",
            target_type="user",
            target_id=target.id,
            detail={"username": target.username, "role_code": role_code},
            request_id=request_id,
        )
        await self.db.flush()

    async def list_roles_and_permissions(self, actor: Principal) -> dict:
        require_iam_admin(actor)
        roles = list((await self.db.scalars(select(Role).order_by(Role.code.asc()))).all())
        permissions = list(
            (await self.db.scalars(select(Permission).order_by(Permission.code.asc()))).all()
        )
        rp_map = await effective_role_permissions(self.db, actor.tenant_id)

        return {
            "roles": [
                {
                    "code": r.code,
                    "name": r.name,
                    "permissions": sorted(rp_map.get(r.code, [])),
                }
                for r in roles
            ],
            "permissions": [{"code": p.code, "name": p.name} for p in permissions],
        }

    async def _set_role_permission(
        self, actor: Principal, role_code: str, permission_code: str,
        enabled: bool, request_id: str,
    ) -> dict:
        require_iam_admin(actor)
        if enabled and permission_code not in actor.permissions:
            raise IamServiceError("PERMISSION_ESCALATION_DENIED", "不能授予当前账号没有的权限。", 403)
        if not enabled and permission_code == LOCKED_ADMIN_PERMISSION and (
            role_code == LOCKED_ADMIN_ROLE or role_code in actor.roles
        ):
            raise IamServiceError("LOCKED_PERMISSION", "不能移除自身角色的管理权限。", 409)
        if await self.db.get(Role, role_code) is None:
            raise IamServiceError("ROLE_NOT_FOUND", "角色不存在。", 404)
        if await self.db.get(Permission, permission_code) is None:
            raise IamServiceError("PERMISSION_NOT_FOUND", "权限不存在。", 404)
        effective = await effective_role_permissions(self.db, actor.tenant_id)
        if (permission_code in effective.get(role_code, set())) != enabled:
            statement = pg_insert(TenantRolePermissionOverride).values(
                tenant_id=actor.tenant_id, role_code=role_code,
                permission_code=permission_code, enabled=enabled,
            ).on_conflict_do_update(
                index_elements=["tenant_id", "role_code", "permission_code"],
                set_={"enabled": enabled},
            )
            await self.db.execute(statement)
            self._audit(actor, "role.permission.grant" if enabled else "role.permission.revoke",
                        "role", role_code, {"permission_code": permission_code}, request_id)
            await self.db.flush()
        return {"role_code": role_code, "permission_code": permission_code}

    async def grant_role_permission(self, actor: Principal, role_code: str,
                                    permission_code: str, request_id: str) -> dict:
        return await self._set_role_permission(actor, role_code, permission_code, True, request_id)

    async def revoke_role_permission(self, actor: Principal, role_code: str,
                                     permission_code: str, request_id: str) -> None:
        await self._set_role_permission(actor, role_code, permission_code, False, request_id)

    async def list_audits(self, actor: Principal, limit: int = 50) -> list[dict]:
        require_iam_admin(actor)
        rows = list(
            (
                await self.db.scalars(
                    select(IamAuditLog)
                    .where(IamAuditLog.tenant_id == actor.tenant_id)
                    .order_by(IamAuditLog.created_at.desc())
                    .limit(limit)
                )
            ).all()
        )
        return [
            {
                "id": row.id,
                "tenant_id": row.tenant_id,
                "actor_user_id": row.actor_user_id,
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "detail": row.detail,
                "request_id": row.request_id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
