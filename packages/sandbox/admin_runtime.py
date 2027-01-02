"""Live OpenSandbox operations used by the sandbox management console."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from opensandbox import Sandbox, SandboxManager
from opensandbox.exceptions import SandboxApiException
from opensandbox.models.execd import RunCommandOpts
from opensandbox.models.filesystem import DirectoryListEntry, WriteEntry
from opensandbox.models.sandboxes import CredentialProxyConfig, NetworkPolicy, SandboxFilter, SnapshotFilter

from packages.sandbox.opensandbox_runtime import connection_config


class SandboxRuntimeError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 503):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _info_dict(info) -> dict[str, Any]:
    status = getattr(info, "status", None)
    state = getattr(status, "state", None) or getattr(info, "state", None)
    expires = getattr(info, "expires_at", None)
    created = getattr(info, "created_at", None)
    image = getattr(info, "image", None)
    if image is not None and not isinstance(image, str):
        image = getattr(image, "image", str(image))
    return {
        "sandbox_id": info.id,
        "state": str(state) if state is not None else "Unknown",
        "image": image,
        "expires_at": expires.isoformat() if expires else None,
        "created_at": created.isoformat() if created else None,
        "metadata": dict(info.metadata or {}),
        "entrypoint": list(getattr(info, "entrypoint", None) or []),
    }


async def list_live(metadata: dict[str, str] | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            page = 1
            while True:
                batch = await manager.list_sandbox_infos(
                    SandboxFilter(metadata=metadata or {"app": "enterprise-agent-os"}, page=page, page_size=100)
                )
                items.extend(_info_dict(info) for info in batch.sandbox_infos)
                if not batch.pagination.has_next_page:
                    return items
                page += 1
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_UNAVAILABLE", "OpenSandbox 当前不可用。") from exc


async def get_live(sandbox_id: str) -> dict[str, Any] | None:
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            try:
                return _info_dict(await manager.get_sandbox_info(sandbox_id))
            except SandboxApiException as exc:
                if exc.status_code == 404:
                    return None
                raise
    except SandboxRuntimeError:
        raise
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_UNAVAILABLE", "OpenSandbox 当前不可用。") from exc


async def kill_live(sandbox_id: str) -> None:
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            try:
                await manager.kill_sandbox(sandbox_id)
            except SandboxApiException as exc:
                if exc.status_code != 404:
                    raise
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_DESTROY_FAILED", "销毁沙箱失败。") from exc


async def pause_live(sandbox_id: str) -> None:
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            await manager.pause_sandbox(sandbox_id)
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_PAUSE_FAILED", "当前运行环境未能暂停该沙箱。") from exc


async def resume_live(sandbox_id: str) -> None:
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            await manager.resume_sandbox(sandbox_id)
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_RESUME_FAILED", "当前运行环境未能恢复该沙箱。") from exc


async def renew_live(sandbox_id: str, seconds: int) -> str | None:
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        try:
            result = await sandbox.renew(timedelta(seconds=seconds))
            expires = getattr(result, "expires_at", None)
            return expires.isoformat() if expires else None
        finally:
            await sandbox.close()
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_RENEW_FAILED", "续期失败。") from exc


async def create_debug(
    *,
    image: str,
    ttl_seconds: int,
    cpu: str,
    memory: str,
    entrypoint: list[str],
    metadata: dict[str, str],
) -> str:
    try:
        sandbox = await Sandbox.create(
            image,
            timeout=timedelta(seconds=ttl_seconds),
            ready_timeout=timedelta(seconds=120),
            connection_config=connection_config(),
            resource={"cpu": cpu, "memory": memory},
            entrypoint=entrypoint,
            network_policy=NetworkPolicy(default_action="deny", egress=[]),
            credential_proxy=CredentialProxyConfig(enabled=True),
            metadata=metadata,
        )
        sandbox_id = sandbox.id
        try:
            await sandbox.commands.run(
                ["mkdir", "-p", "/workspace"],
                opts=RunCommandOpts(timeout=timedelta(seconds=10)),
            )
        except Exception:
            pass
        await sandbox.close()
        return sandbox_id
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_CREATE_FAILED", "创建调试沙箱失败。") from exc


async def inspect_live(sandbox_id: str, path: str = "/workspace") -> dict[str, Any]:
    sandbox = None
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        info = await sandbox.get_info()
        metrics = None
        files: list[dict[str, Any]] = []
        egress = None
        diagnostics = None
        try:
            raw_metrics = await sandbox.get_metrics()
            metrics = {
                "cpu_count": raw_metrics.cpu_count,
                "cpu_used_percentage": raw_metrics.cpu_used_percentage,
                "memory_total_in_mib": raw_metrics.memory_total_in_mib,
                "memory_used_in_mib": raw_metrics.memory_used_in_mib,
                "cpu_nr_throttled": raw_metrics.cpu_nr_throttled,
                "timestamp": raw_metrics.timestamp,
            }
        except Exception:
            metrics = None
        try:
            listing = await sandbox.files.list_directory(DirectoryListEntry(path=path, depth=2))
            files = [
                {
                    "path": item.path,
                    "entry_type": item.entry_type,
                    "size": item.size,
                    "mode": item.mode,
                    "modified_at": item.modified_at.isoformat() if item.modified_at else None,
                }
                for item in listing
            ]
        except Exception:
            files = []
        try:
            policy = await sandbox.get_egress_policy()
            egress = {
                "default_action": policy.default_action,
                "rules": [
                    {"action": rule.action, "target": rule.target, "ports": rule.ports}
                    for rule in (policy.egress or [])
                ],
            }
        except Exception:
            egress = None
        try:
            context = await sandbox.get_diagnostic_context()
            diagnostics = {"available": True, "summary": str(getattr(context, "backend", context))}
        except Exception:
            diagnostics = {"available": False}
        healthy = False
        try:
            healthy = await sandbox.is_healthy()
        except Exception:
            healthy = False
        return {
            "live": _info_dict(info),
            "healthy": healthy,
            "metrics": metrics,
            "files": files,
            "path": path,
            "egress": egress,
            "diagnostics": diagnostics,
        }
    except SandboxRuntimeError:
        raise
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_INSPECT_FAILED", "无法读取该沙箱的现场信息。") from exc
    finally:
        if sandbox is not None:
            try:
                await sandbox.close()
            except Exception:
                pass


async def read_file(sandbox_id: str, path: str, limit: int = 65536) -> dict[str, Any]:
    sandbox = None
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        data = await sandbox.files.read_bytes(path)
        clipped = data[:limit]
        text = None
        try:
            text = clipped.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        return {
            "path": path,
            "size": len(data),
            "truncated": len(data) > limit,
            "text": text,
            "binary": text is None,
        }
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_FILE_READ_FAILED", "读取沙箱文件失败。", 404) from exc
    finally:
        if sandbox is not None:
            try:
                await sandbox.close()
            except Exception:
                pass


async def write_file(sandbox_id: str, path: str, content: str) -> None:
    sandbox = None
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        await sandbox.files.write_files([WriteEntry(path=path, data=content, mode=600)])
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_FILE_WRITE_FAILED", "写入沙箱文件失败。") from exc
    finally:
        if sandbox is not None:
            try:
                await sandbox.close()
            except Exception:
                pass


async def delete_file(sandbox_id: str, path: str) -> None:
    sandbox = None
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        await sandbox.files.delete_files([path])
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_FILE_DELETE_FAILED", "删除沙箱文件失败。") from exc
    finally:
        if sandbox is not None:
            try:
                await sandbox.close()
            except Exception:
                pass


async def list_snapshots() -> list[dict[str, Any]]:
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            page = await manager.list_snapshots(SnapshotFilter())
            infos = page.snapshot_infos
            result = []
            for item in infos:
                status = getattr(item, "status", None)
                state = getattr(status, "state", None) or status
                result.append({
                    "id": getattr(item, "id", None),
                    "name": getattr(item, "name", None),
                    "sandbox_id": getattr(item, "sandbox_id", None),
                    "status": str(state or ""),
                })
            return result
    except Exception:
        return []


async def create_snapshot(sandbox_id: str, name: str | None = None) -> dict[str, Any]:
    try:
        async with await SandboxManager.create(connection_config=connection_config()) as manager:
            snap = await manager.create_snapshot(sandbox_id, name=name)
            return {"id": getattr(snap, "id", None), "name": getattr(snap, "name", name)}
    except Exception as exc:
        raise SandboxRuntimeError("SANDBOX_SNAPSHOT_FAILED", "当前运行环境未能创建快照。") from exc


async def inject_secret(sandbox_id: str, name: str, value: str) -> None:
    sandbox = None
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        vault = sandbox.credential_vault
        try:
            await vault.create(
                credentials=[{"name": name, "source": {"type": "inline", "value": value}}],
                bindings=[],
            )
        except Exception:
            state = await vault.get()
            names = {item.name for item in getattr(state, "credentials", []) or []}
            mutation = "replace" if name in names else "add"
            await vault.patch(
                expected_revision=getattr(state, "revision", None),
                credentials={mutation: [{"name": name, "source": {"type": "inline", "value": value}}]},
            )
    except Exception as exc:
        text = str(exc).lower()
        if "mitmproxy" in text or "credential vault not found" in text:
            raise SandboxRuntimeError(
                "SANDBOX_SECRET_UNAVAILABLE",
                "这台沙箱创建时未启用凭据代理，无法注入。请新建调试沙箱后再试。",
                409,
            ) from exc
        raise SandboxRuntimeError("SANDBOX_SECRET_FAILED", "凭据未能写入该沙箱，明文不会保存。") from exc
    finally:
        if sandbox is not None:
            try:
                await sandbox.close()
            except Exception:
                pass


async def revoke_secret(sandbox_id: str, name: str) -> None:
    sandbox = None
    try:
        sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
        vault = sandbox.credential_vault
        state = await vault.get()
        await vault.patch(
            expected_revision=getattr(state, "revision", None),
            credentials={"delete": [name]},
        )
    except Exception:
        return
    finally:
        if sandbox is not None:
            try:
                await sandbox.close()
            except Exception:
                pass
