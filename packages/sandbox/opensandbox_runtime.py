import asyncio
import base64
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import PurePosixPath
import re

from collections.abc import Awaitable, Callable
from datetime import timedelta

from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from opensandbox.exceptions import (
    SandboxTimeoutException, SandboxReadyTimeoutException, SandboxConnectionException,
)
from opensandbox.models.sandboxes import NetworkPolicy, SandboxEndpoint
from opensandbox.models import WriteEntry
from opensandbox.models.execd import RunCommandOpts

from packages.sandbox.isolation import run_metadata

Emit = Callable[..., Awaitable[None]]

IMAGE = "python:3.12-slim"
WORKSPACE_INPUT_DIR = "/workspace/inputs"
MAX_TOTAL_ATTACHMENT_BYTES = 50 * 1024 * 1024
SAFE_STAGED_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")

COUNT_CODE = """
from pathlib import Path

rows = Path("/tmp/board.txt").read_text(
    encoding="utf-8"
).splitlines()

print(sum(row.startswith("镜头") for row in rows))
"""

SLOW_CODE = """
import time

time.sleep(5)

print("finished")
"""

AUDIT_CODE = """
import hashlib
import json
from pathlib import Path

manifest = json.loads(Path("/workspace/manifest.json").read_text(encoding="utf-8"))
items = []
total_shots = 0
total_bytes = 0
errors = []

for entry in manifest:
    p = Path(entry["path"])
    if not p.exists():
        errors.append({"file_id": entry["file_id"], "error": "MISSING_IN_SANDBOX"})
        continue
    raw = p.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    verified = (digest == entry["sha256"])
    if not verified:
        errors.append({"file_id": entry["file_id"], "error": "SHA256_MISMATCH"})
    shots = None
    if entry["media_kind"] == "text":
        text = raw.decode("utf-8", errors="replace")
        shots = sum(1 for row in text.splitlines() if row.lstrip().startswith("镜头"))
        total_shots += shots
    total_bytes += len(raw)
    items.append({
        "file_id": entry["file_id"],
        "version": entry["version"],
        "filename": entry["filename"],
        "media_kind": entry["media_kind"],
        "size_bytes": len(raw),
        "sha256_verified": verified,
        "sha256": digest,
        "shot_count": shots,
        "metadata": entry.get("metadata", {}),
    })

report = {
    "file_count": len(items),
    "total_bytes": total_bytes,
    "total_shots": total_shots,
    "all_verified": len(errors) == 0 and len(items) == len(manifest),
    "items": items,
    "errors": errors,
}
"""
REPORT_OUTPUT = "\nprint(json.dumps(report, ensure_ascii=False))"


class CommandTimedOut(RuntimeError):
    pass


class InvalidAuditReport(RuntimeError):
    pass


class CleanupFailed(RuntimeError):
    pass


class SandboxCreateTimedOut(RuntimeError):
    pass


@dataclass(frozen=True)
class SandboxAttachment:
    file_id: str
    version: int
    filename: str
    media_kind: str
    mime_type: str
    sha256: str
    data: bytes
    metadata: dict = field(default_factory=dict)


def _safe_staged_path(index: int, att: SandboxAttachment) -> str:
    ext = PurePosixPath(att.filename).suffix.lower()
    if not re.match(r"^\.[a-z0-9]{1,8}$", ext):
        ext = ""
    safe_id = SAFE_STAGED_NAME_RE.sub("_", att.file_id)[:32]
    return f"{WORKSPACE_INPUT_DIR}/{index:02d}-{safe_id}-v{att.version}{ext}"


def connection_config() -> ConnectionConfig:
    return ConnectionConfig(
        domain=os.environ.get("OPEN_SANDBOX_DOMAIN", "127.0.0.1:18081"),
        api_key=os.environ["OPEN_SANDBOX_API_KEY"],
        request_timeout=timedelta(seconds=180),
        use_server_proxy=True,
    )


def sandbox_endpoint_url(endpoint: SandboxEndpoint) -> str:
    """Return a request-ready URL for endpoints returned by OpenSandbox.

    Some servers return an endpoint with an explicit scheme, while the local
    server proxy returns only ``host/path``. The connection protocol is the
    authoritative scheme in that case.
    """
    value = endpoint.endpoint.rstrip("/")
    if "://" not in value:
        value = f"{connection_config().protocol}://{value.lstrip('/')}"
    return value


def validate_audit_report(report: dict, attachments: list[SandboxAttachment]) -> None:
    """Match the returned report to the trusted manifest, not just its success flag."""
    expected = {(a.file_id, a.version): a for a in attachments}
    try:
        if (len(expected) != len(attachments) or not attachments
                or report["all_verified"] is not True or report["errors"] != []
                or type(report["file_count"]) is not int or report["file_count"] != len(attachments)
                or type(report["total_bytes"]) is not int
                or report["total_bytes"] != sum(len(a.data) for a in attachments)
                or type(report["total_shots"]) is not int or report["total_shots"] < 0
                or not isinstance(report["items"], list) or len(report["items"]) != len(attachments)):
            raise ValueError
        seen = set()
        expected_shots = 0
        for item in report["items"]:
            key = (item["file_id"], item["version"])
            a = expected[key]
            if (key in seen or type(item["version"]) is not int
                    or item["sha256_verified"] is not True or item["sha256"] != a.sha256
                    or type(item["size_bytes"]) is not int or item["size_bytes"] != len(a.data)
                    or item["media_kind"] != a.media_kind):
                raise ValueError
            shots = sum(row.lstrip().startswith("镜头") for row in a.data.decode("utf-8").splitlines()) if a.media_kind == "text" else None
            if type(item.get("shot_count")) is not type(shots) or item.get("shot_count") != shots:
                raise ValueError
            expected_shots += shots or 0
            seen.add(key)
        if seen != expected.keys() or report["total_shots"] != expected_shots:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise InvalidAuditReport("SANDBOX_REPORT_INVALID") from exc


async def run_attachment_audit(
    attachments: list[SandboxAttachment],
    run_id: str,
    emit: Emit,
    timeout_seconds: int = 20,
    on_create_timeout: Callable[[str], Awaitable[None]] | None = None,
    *, tags: dict[str, str] | None = None,
    defer_cleanup: bool = False,
    postprocess: str = "",
    tenant_id: str | None = None,
    owner_id: str | None = None,
) -> dict:
    """把已授权且 SHA-256 校验通过的多模态附件写入 OpenSandbox 并执行审计。"""
    if not attachments:
        raise ValueError("NO_ATTACHMENTS")

    total = sum(len(a.data) for a in attachments)
    if total > MAX_TOTAL_ATTACHMENT_BYTES:
        raise ValueError("ATTACHMENTS_TOO_LARGE")

    manifest = []
    write_entries = []
    for index, att in enumerate(attachments, start=1):
        actual = hashlib.sha256(att.data).hexdigest()
        if actual != att.sha256:
            raise ValueError(f"INTEGRITY_MISMATCH:{att.file_id}")
        staged_path = _safe_staged_path(index, att)
        manifest.append(
            {
                "file_id": att.file_id,
                "version": att.version,
                "filename": att.filename,
                "media_kind": att.media_kind,
                "mime_type": att.mime_type,
                "sha256": att.sha256,
                "path": staged_path,
                "metadata": att.metadata,
            }
        )
        # 二进制多模态附件按 base64 字符串或原始 bytes 安全写入，避免编码损坏
        payload = att.data if att.media_kind != "text" else att.data.decode("utf-8")
        if isinstance(payload, bytes):
            encoded = base64.b64encode(payload).decode("ascii")
            write_entries.append((staged_path, encoded, True))
        else:
            write_entries.append((staged_path, payload, False))

    await emit("sandbox.creating", backend="docker", file_count=len(attachments), total_bytes=total)

    try:
        sandbox = await asyncio.wait_for(
            Sandbox.create(
                IMAGE,
                timeout=timedelta(minutes=5),
                ready_timeout=timedelta(seconds=120),
                connection_config=connection_config(),
                resource={"cpu": "1", "memory": "512Mi"},
                entrypoint=["sleep", "600"],
                network_policy=NetworkPolicy(default_action="deny", egress=[]),
                metadata=tags or (
                    run_metadata(
                        component="audit",
                        run_id=run_id,
                        tenant_id=tenant_id,
                        owner_id=owner_id,
                        extra={"lesson": "day05-03"},
                    )
                    if tenant_id and owner_id
                    else {
                        "app": "enterprise-agent-os",
                        "component": "audit",
                        "isolation": "run",
                        "lesson": "day05-03",
                        "run_id": run_id,
                    }
                ),
            ),
            timeout=150,
        )
    except (TimeoutError, SandboxTimeoutException, SandboxReadyTimeoutException, SandboxConnectionException) as exc:
        await emit("sandbox.create.timeout", run_id=run_id)
        if on_create_timeout is not None:
            await on_create_timeout(run_id)
        raise SandboxCreateTimedOut("SANDBOX_CREATE_TIMEOUT") from exc

    try:
        await emit("sandbox.allocated", sandbox_id=sandbox.id)
        info = await sandbox.get_info()
        await emit("sandbox.created", sandbox_id=sandbox.id, state=info.status.state)
        if tenant_id and owner_id:
            from packages.sandbox.ledger import safe_created
            await safe_created(
                sandbox_id=sandbox.id,
                tenant_id=tenant_id,
                owner_id=owner_id,
                kind="audit",
                name=f"附件审计 {run_id[:8]}",
                image=IMAGE,
                cpu="1",
                memory="512Mi",
                ttl_seconds=300,
                source_ref=run_id,
                metadata=tags or {},
            )

        # 确保输入目录存在
        await sandbox.commands.run(
            ["mkdir", "-p", WORKSPACE_INPUT_DIR],
            opts=RunCommandOpts(timeout=timedelta(seconds=5)),
        )

        # 写入文本与二进制附件 + 清单
        text_writes = [
            WriteEntry(
                path="/workspace/manifest.json",
                data=json.dumps(manifest, ensure_ascii=False),
                mode=600,
            )
        ]
        for path, content, is_b64 in write_entries:
            if not is_b64:
                text_writes.append(WriteEntry(path=path, data=content, mode=600))
            else:
                text_writes.append(WriteEntry(path=path + ".b64", data=content, mode=600))
        await sandbox.files.write_files(text_writes)

        # 在沙箱内解码二进制附件，保证原始字节与 SHA-256 严格一致
        has_binary = any(is_b64 for _, _, is_b64 in write_entries)
        if has_binary:
            decode_code = (
                "import base64, json\n"
                "from pathlib import Path\n"
                "for item in json.loads(Path('/workspace/manifest.json').read_text(encoding='utf-8')):\n"
                "    b64 = Path(item['path'] + '.b64')\n"
                "    if b64.exists():\n"
                "        Path(item['path']).write_bytes(base64.b64decode(b64.read_text(encoding='ascii')))\n"
                "        b64.unlink()\n"
            )
            await sandbox.commands.run(
                ["python3", "-c", decode_code],
                opts=RunCommandOpts(timeout=timedelta(seconds=15)),
            )

        await emit(
            "sandbox.attachment.staged",
            file_count=len(attachments),
            total_bytes=total,
        )

        await emit("sandbox.command.start", timeout_seconds=timeout_seconds)
        try:
            result = await asyncio.wait_for(
                sandbox.commands.run(
                    ["python3", "-c", AUDIT_CODE + postprocess + REPORT_OUTPUT],
                    opts=RunCommandOpts(timeout=timedelta(seconds=timeout_seconds)),
                ),
                timeout=timeout_seconds + 20,
            )
        except TimeoutError as exc:
            await emit("sandbox.command.wait_timeout")
            raise CommandTimedOut("CLIENT_WAIT_TIMEOUT") from exc

        if result.error:
            if "timeout" in result.error.name.lower():
                await emit("sandbox.command.timeout")
                raise CommandTimedOut("COMMAND_TIMEOUT")
            raise RuntimeError("COMMAND_FAILED")

        if result.exit_code not in (None, 0):
            raise RuntimeError("COMMAND_EXIT_NONZERO")

        try:
            report = json.loads(result.text.strip())
        except (ValueError, AttributeError) as exc:
            raise InvalidAuditReport("SANDBOX_REPORT_INVALID") from exc
        validate_audit_report(report, attachments)
        await emit(
            "sandbox.command.completed",
            file_count=report["file_count"],
            total_shots=report["total_shots"],
            all_verified=report["all_verified"],
        )
        return report
    finally:
        try:
            await sandbox.destroy()
        except Exception as exc:
            await emit(
                "sandbox.cleanup.failed",
                sandbox_id=sandbox.id,
                error_type=type(exc).__name__,
            )
            # 队列会在确认销毁后才结算。保留本次报告或原始命令错误。
            if not defer_cleanup:
                raise CleanupFailed("SANDBOX_CLEANUP_FAILED") from exc
        else:
            await emit("sandbox.destroyed", sandbox_id=sandbox.id)
            from packages.sandbox.ledger import safe_destroyed
            await safe_destroyed(sandbox.id)


async def run_board(
    data: bytes,
    run_id: str,
    emit: Emit,
    slow: bool = False,
) -> int:

    if len(data) > 65536:
        raise ValueError("INPUT_TOO_LARGE")

    text = data.decode("utf-8")

    await emit("sandbox.creating", backend="docker")

    sandbox = await Sandbox.create(
        IMAGE,
        timeout=timedelta(minutes=5),
        ready_timeout=timedelta(seconds=120),
        connection_config=connection_config(),
        network_policy=NetworkPolicy(default_action="deny", egress=[]),
        resource={
            "cpu": "1",
            "memory": "512Mi",
        },
        entrypoint=["sleep", "600"],
        metadata={
            "app": "enterprise-agent-os",
            "lesson": "day05-02",
            "run_id": run_id,
        },
    )

    try:
        info = await sandbox.get_info()

        await emit(
            "sandbox.created",
            sandbox_id=sandbox.id,
            state=info.status.state,
        )

        await sandbox.files.write_files(
            [
                WriteEntry(
                    path="/tmp/board.txt",
                    data=text,
                    mode=600,
                )
            ]
        )

        await emit(
            "sandbox.file.ready",
            size=len(data),
        )

        code = SLOW_CODE if slow else COUNT_CODE

        seconds = 1 if slow else 10

        await emit(
            "sandbox.command.start",
            timeout_seconds=seconds,
        )

        try:
            result = await asyncio.wait_for(
                sandbox.commands.run(
                    ["python3", "-c", code],
                    opts=RunCommandOpts(
                        timeout=timedelta(seconds=seconds),
                    ),
                ),
                timeout=seconds + 20,
            )

        except TimeoutError as exc:
            await emit("sandbox.command.wait_timeout")
            raise CommandTimedOut("CLIENT_WAIT_TIMEOUT") from exc

        if result.error:
            if "timeout" in result.error.name.lower():
                await emit("sandbox.command.timeout")
                raise CommandTimedOut("COMMAND_TIMEOUT")

            raise RuntimeError("COMMAND_FAILED")

        if result.exit_code not in (None, 0):
            raise RuntimeError("COMMAND_EXIT_NONZERO")

        if slow:
            raise RuntimeError("EXPECTED_TIMEOUT_NOT_OBSERVED")

        shots = int(result.text.strip())

        await emit(
            "sandbox.command.completed",
            shots=shots,
        )

        return shots

    finally:
        try:
            await sandbox.destroy()

        except Exception as exc:
            await emit(
                "sandbox.cleanup.failed",
                sandbox_id=sandbox.id,
                error_type=type(exc).__name__,
            )
            raise CleanupFailed("SANDBOX_CLEANUP_FAILED") from exc

        else:
            await emit(
                "sandbox.destroyed",
                sandbox_id=sandbox.id,
            )
