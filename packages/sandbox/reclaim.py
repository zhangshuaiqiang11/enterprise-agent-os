"""Reconcile only instances owned by one immutable audit attempt."""
from opensandbox import SandboxManager
from opensandbox.exceptions import SandboxApiException
from opensandbox.models.sandboxes import SandboxFilter

from packages.sandbox.opensandbox_runtime import connection_config


def audit_tags(namespace, run_id, task_id):
    return {"app": "enterprise-agent-os", "lesson": "day05-06", "namespace": namespace,
            "run_id": run_id, "task_id": task_id}


async def matching_ids(manager, tags):
    ids = set()
    page = 1
    while True:
        batch = await manager.list_sandbox_infos(
            SandboxFilter(metadata=tags, page=page, page_size=100)
        )
        for info in batch.sandbox_infos:
            if all((info.metadata or {}).get(k) == v for k, v in tags.items()):
                ids.add(info.id)
        if not batch.pagination.has_next_page:
            return ids
        page += 1


async def reclaim(tags, known_id=None):
    """Return (observed, gone). API errors must never count as an empty list."""
    async with await SandboxManager.create(connection_config=connection_config()) as manager:
        ids = await matching_ids(manager, tags)
        if known_id and known_id not in ids:
            try:
                info = await manager.get_sandbox_info(known_id)
            except SandboxApiException as exc:
                if exc.status_code != 404:
                    raise
            else:
                if not all((info.metadata or {}).get(k) == v for k, v in tags.items()):
                    raise RuntimeError("SANDBOX_METADATA_MISMATCH")
                ids.add(known_id)
        for sid in ids:
            try:
                await manager.kill_sandbox(sid)
            except SandboxApiException as exc:
                if exc.status_code != 404:
                    raise
        for sid in ids:
            # A successful DELETE may only acknowledge termination. A list can lag.
            try:
                await manager.get_sandbox_info(sid)
            except SandboxApiException as exc:
                if exc.status_code != 404:
                    raise
            else:
                return True, False
        return bool(ids), not await matching_ids(manager, tags)
