"""Sandbox management console APIs."""

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services import sandbox_admin
from packages.services.user_service import Principal

router = APIRouter(prefix="/api/v1/sandboxes", tags=["沙箱管理"])


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="调试沙箱", max_length=128)
    image: str | None = Field(default=None, max_length=256)
    cpu: str | None = Field(default=None, max_length=16)
    memory: str | None = Field(default=None, max_length=16)
    ttl_seconds: int | None = Field(default=None, ge=30, le=600)
    template_id: str | None = None


class GrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=64)


class FileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=512)
    content: str = Field(default="", max_length=65536)


class SecretBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=4096)


class PolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audit_ttl_seconds: int | None = None
    build_ttl_seconds: int | None = None
    preview_ttl_seconds: int | None = None
    debug_ttl_seconds: int | None = None
    max_ttl_seconds: int | None = None
    user_concurrency: int | None = None
    tenant_concurrency: int | None = None
    secret_ttl_seconds: int | None = None
    auto_reclaim: bool | None = None


class TemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128)
    image: str = Field(min_length=1, max_length=256)
    cpu: str = "1"
    memory: str = "512Mi"
    ttl_seconds: int = Field(default=600, ge=30, le=600)
    enabled: bool = True


class RenewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ttl_seconds: int | None = Field(default=None, ge=30, le=600)


class SnapshotBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=128)


@router.get("")
async def list_sandboxes(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.list_instances(db, user)


@router.post("", status_code=201)
async def create_sandbox(body: CreateBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    payload = body.model_dump()
    if body.template_id:
        templates = await sandbox_admin.list_templates(db, user)
        match = next((item for item in templates if item["id"] == body.template_id), None)
        if match:
            payload.update({k: match[k] for k in ("image", "cpu", "memory", "ttl_seconds")})
            payload["name"] = body.name or match["name"]
    return await sandbox_admin.create_debug_instance(db, user, payload)


@router.get("/policy")
async def get_policy(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.get_policy(db, user)


@router.put("/policy")
async def put_policy(body: PolicyBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.update_policy(db, user, body.model_dump())


@router.get("/templates")
async def get_templates(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await sandbox_admin.list_templates(db, user)}


@router.post("/templates", status_code=201)
async def create_template(body: TemplateBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.save_template(db, user, body.model_dump())


@router.put("/templates/{template_id}")
async def update_template(
    template_id: str, body: TemplateBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.save_template(db, user, body.model_dump(), template_id)


@router.delete("/templates/{template_id}")
async def remove_template(template_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.delete_template(db, user, template_id)


@router.get("/users")
async def grant_users(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await sandbox_admin.list_grant_users(db, user)}


@router.get("/events")
async def events(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await sandbox_admin.list_events(db, user)}


@router.post("/reclaim")
async def reclaim(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.reclaim_expired(db, user)


@router.get("/snapshots")
async def snapshots(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await sandbox_admin.list_snapshots_for(db, user)}


@router.get("/{instance_id}")
async def get_sandbox(instance_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.get_instance(db, user, instance_id)


@router.get("/{instance_id}/inspect")
async def inspect_sandbox(
    instance_id: str,
    path: str = Query(default="/workspace", max_length=512),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await sandbox_admin.inspect_instance(db, user, instance_id, path)


@router.get("/{instance_id}/files")
async def read_file(
    instance_id: str,
    path: str = Query(min_length=1, max_length=512),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await sandbox_admin.read_instance_file(db, user, instance_id, path)


@router.put("/{instance_id}/files")
async def write_file(
    instance_id: str, body: FileBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.write_instance_file(db, user, instance_id, body.path, body.content)


@router.delete("/{instance_id}/files")
async def delete_file(
    instance_id: str,
    path: str = Query(min_length=1, max_length=512),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await sandbox_admin.delete_instance_file(db, user, instance_id, path)


@router.post("/{instance_id}/pause")
async def pause(instance_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.operate_instance(db, user, instance_id, "pause")


@router.post("/{instance_id}/resume")
async def resume(instance_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.operate_instance(db, user, instance_id, "resume")


@router.post("/{instance_id}/renew")
async def renew(
    instance_id: str, body: RenewBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.operate_instance(db, user, instance_id, "renew", body.ttl_seconds)


@router.post("/{instance_id}/destroy")
async def destroy(instance_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await sandbox_admin.operate_instance(db, user, instance_id, "destroy")


@router.post("/{instance_id}/grants")
async def grant(
    instance_id: str, body: GrantBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.grant_access(db, user, instance_id, body.user_id, body.action)


@router.delete("/{instance_id}/grants")
async def revoke(
    instance_id: str,
    user_id: str = Query(min_length=1, max_length=64),
    action: str = Query(min_length=1, max_length=64),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await sandbox_admin.revoke_access(db, user, instance_id, user_id, action)


@router.post("/{instance_id}/secrets")
async def put_secret(
    instance_id: str, body: SecretBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.put_secret(db, user, instance_id, body.name, body.value)


@router.delete("/{instance_id}/secrets/{name}")
async def delete_secret(
    instance_id: str, name: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.revoke_secret(db, user, instance_id, name)


@router.post("/{instance_id}/snapshots")
async def snapshot(
    instance_id: str, body: SnapshotBody, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await sandbox_admin.snapshot_instance(db, user, instance_id, body.name)
