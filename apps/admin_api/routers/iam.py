from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services.iam_service import IamService, IamServiceError
from packages.services.user_service import Principal

router = APIRouter(prefix="/api/v1/iam", tags=["权限管理"])


def _raise(exc: IamServiceError):
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


class AssignRoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_code: str = Field(min_length=1, max_length=64)


class GrantPermissionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permission_code: str = Field(min_length=1, max_length=128)


class ClearanceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clearance: int = Field(ge=0, le=3)


@router.put("/users/{user_id}/knowledge-clearance")
async def set_clearance(user_id: str, body: ClearanceBody, request: Request,
                        user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        await IamService(db).set_knowledge_clearance(user, user_id, body.clearance, request.state.request_id)
        await db.commit()
    except IamServiceError as exc:
        await db.rollback()
        _raise(exc)
    return {"ok": True}


@router.get("/users")
async def list_users(
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        items = await service.list_tenant_users(user)
    except IamServiceError as exc:
        _raise(exc)
    return {"total": len(items), "items": items}


@router.post("/users/{user_id}/roles", status_code=201)
async def assign_user_role(
    user_id: str,
    body: AssignRoleBody,
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        res = await service.assign_role(
            actor=user,
            target_user_id=user_id,
            role_code=body.role_code,
            request_id=request.state.request_id,
        )
        await db.commit()
    except IamServiceError as exc:
        await db.rollback()
        _raise(exc)
    return res


@router.delete("/users/{user_id}/roles/{role_code}")
async def revoke_user_role(
    user_id: str,
    role_code: str,
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        await service.revoke_role(
            actor=user,
            target_user_id=user_id,
            role_code=role_code,
            request_id=request.state.request_id,
        )
        await db.commit()
    except IamServiceError as exc:
        await db.rollback()
        _raise(exc)
    return {"ok": True}


@router.get("/roles")
async def list_roles(
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        return await service.list_roles_and_permissions(user)
    except IamServiceError as exc:
        _raise(exc)


@router.post("/roles/{role_code}/permissions", status_code=201)
async def grant_role_permission(
    role_code: str,
    body: GrantPermissionBody,
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        res = await service.grant_role_permission(
            actor=user,
            role_code=role_code,
            permission_code=body.permission_code,
            request_id=request.state.request_id,
        )
        await db.commit()
    except IamServiceError as exc:
        await db.rollback()
        _raise(exc)
    return res


@router.delete("/roles/{role_code}/permissions/{permission_code:path}")
async def revoke_role_permission(
    role_code: str,
    permission_code: str,
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        await service.revoke_role_permission(
            actor=user,
            role_code=role_code,
            permission_code=permission_code,
            request_id=request.state.request_id,
        )
        await db.commit()
    except IamServiceError as exc:
        await db.rollback()
        _raise(exc)
    return {"ok": True}


@router.get("/audits")
async def list_audits(
    limit: int = Query(default=50, ge=1, le=200),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = IamService(db)
    try:
        items = await service.list_audits(user, limit=limit)
    except IamServiceError as exc:
        _raise(exc)
    return {"total": len(items), "items": items}
