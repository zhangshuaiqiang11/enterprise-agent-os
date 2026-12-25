from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    IamAuditLog,
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
)
from packages.services.user_service import Principal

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
        rp_rows = list(
            (
                await self.db.execute(
                    select(RolePermission.role_code, RolePermission.permission_code)
                )
            ).all()
        )

        role_perms: dict[str, set[str]] = {}
        for role_code, perm_code in rp_rows:
            role_perms.setdefault(role_code, set()).add(perm_code)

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
        rp_rows = list(
            (
                await self.db.execute(
                    select(RolePermission.role_code, RolePermission.permission_code)
                )
            ).all()
        )
        rp_map: dict[str, list[str]] = {}
        for rc, pc in rp_rows:
            rp_map.setdefault(rc, []).append(pc)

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

    async def grant_role_permission(
        self,
        actor: Principal,
        role_code: str,
        permission_code: str,
        request_id: str,
    ) -> dict:
        require_iam_admin(actor)
        role = await self.db.scalar(select(Role).where(Role.code == role_code))
        if role is None:
            raise IamServiceError("ROLE_NOT_FOUND", f"角色 {role_code} 不存在。", 404)

        perm = await self.db.scalar(
            select(Permission).where(Permission.code == permission_code)
        )
        if perm is None:
            raise IamServiceError("PERMISSION_NOT_FOUND", f"权限 {permission_code} 不存在。", 404)

        existing = await self.db.scalar(
            select(RolePermission).where(
                RolePermission.role_code == role.code,
                RolePermission.permission_code == perm.code,
            )
        )
        if existing is None:
            self.db.add(RolePermission(role_code=role.code, permission_code=perm.code))
            self._audit(
                actor,
                action="role.permission.grant",
                target_type="role",
                target_id=role.code,
                detail={"permission_code": perm.code},
                request_id=request_id,
            )
            await self.db.flush()
        return {"role_code": role.code, "permission_code": perm.code}

    async def revoke_role_permission(
        self,
        actor: Principal,
        role_code: str,
        permission_code: str,
        request_id: str,
    ) -> None:
        require_iam_admin(actor)
        if role_code == LOCKED_ADMIN_ROLE and permission_code == LOCKED_ADMIN_PERMISSION:
            raise IamServiceError(
                "LOCKED_PERMISSION",
                "不能移除 iam_admin 的 iam:manage 基础管理权限。",
                409,
            )

        existing = await self.db.scalar(
            select(RolePermission).where(
                RolePermission.role_code == role_code,
                RolePermission.permission_code == permission_code,
            )
        )
        if existing is None:
            raise IamServiceError("ASSIGNMENT_NOT_FOUND", "该角色未包含此权限。", 404)

        await self.db.delete(existing)
        self._audit(
            actor,
            action="role.permission.revoke",
            target_type="role",
            target_id=role_code,
            detail={"permission_code": permission_code},
            request_id=request_id,
        )
        await self.db.flush()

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
