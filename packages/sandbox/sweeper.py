"""Reclaim expired sandbox instances and coding preview runs."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from packages.database.models import CodingAppRun, SandboxInstance, SandboxPolicy, SandboxSecret
from packages.database.session import SessionLocal
from packages.sandbox import admin_runtime
from packages.sandbox.admin_runtime import SandboxRuntimeError

log = logging.getLogger(__name__)


async def sweep_once() -> int:
    destroyed = 0
    now = datetime.now(timezone.utc)
    async with SessionLocal() as db:
        policies = {
            row.tenant_id: row
            for row in (await db.scalars(select(SandboxPolicy))).all()
        }
        rows = list(
            (
                await db.scalars(
                    select(SandboxInstance).where(
                        SandboxInstance.status.in_(("running", "paused", "pending", "expired"))
                    )
                )
            ).all()
        )
        for row in rows:
            policy = policies.get(row.tenant_id)
            if policy is not None and not policy.auto_reclaim:
                continue
            due = row.status == "expired" or (row.expires_at is not None and row.expires_at <= now)
            if not due:
                continue
            if row.sandbox_id:
                try:
                    await admin_runtime.kill_live(row.sandbox_id)
                except SandboxRuntimeError as exc:
                    log.warning("sandbox reclaim pending id=%s cause=%s", row.id, exc.code)
                    continue
            row.status = "terminated" if row.status != "expired" else "expired"
            row.live_state = "Terminated"
            row.destroyed_at = now
            row.orphan = False
            destroyed += 1
            if row.kind == "coding_preview" and row.source_ref:
                run = await db.get(CodingAppRun, row.source_ref)
                if run and run.status == "running":
                    run.status = "expired"
        secrets = list(
            (
                await db.scalars(
                    select(SandboxSecret).where(
                        SandboxSecret.status == "active",
                        SandboxSecret.expires_at.is_not(None),
                        SandboxSecret.expires_at <= now,
                    )
                )
            ).all()
        )
        for secret in secrets:
            secret.status = "expired"
            instance = await db.get(SandboxInstance, secret.instance_id)
            if instance and instance.sandbox_id and instance.status == "running":
                await admin_runtime.revoke_secret(instance.sandbox_id, secret.name)
        runs = list(
            (
                await db.scalars(
                    select(CodingAppRun).where(
                        CodingAppRun.status == "running",
                        CodingAppRun.expires_at <= now,
                    )
                )
            ).all()
        )
        for run in runs:
            if run.sandbox_id:
                try:
                    await admin_runtime.kill_live(run.sandbox_id)
                except SandboxRuntimeError:
                    continue
            run.status = "expired"
        await db.commit()
    return destroyed


async def run_sweeper() -> None:
    while True:
        try:
            await sweep_once()
        except Exception as exc:
            log.error("sandbox sweeper failed cause=%s", type(exc).__name__)
        await asyncio.sleep(15)
