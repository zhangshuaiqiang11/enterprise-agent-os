"""Build Vue/FastAPI projects in isolated, short-lived OpenSandbox containers."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import posixpath
import re
import tarfile
import zipfile
from datetime import timedelta
from pathlib import PurePosixPath
from uuid import uuid4

import httpx
from opensandbox import Sandbox
from opensandbox.models import WriteEntry
from opensandbox.models.execd import RunCommandOpts
from opensandbox.models.sandboxes import NetworkPolicy, NetworkRule

from packages.sandbox.opensandbox_runtime import connection_config, sandbox_endpoint_url

logger = logging.getLogger(__name__)

IMAGE = "enterprise-agent-os/coding-runtime:py3.12-node22"
BUILD_LIMIT_SECONDS = 420
RUN_LIMIT_SECONDS = 600
MAX_SOURCE_FILES = 32
MAX_SOURCE_BYTES = 192 * 1024
MAX_RUNTIME_BUNDLE_BYTES = 48 * 1024 * 1024
MAX_RUNTIME_UNPACKED_BYTES = 256 * 1024 * 1024
MAX_RUNTIME_ENTRIES = 75_000
APP_ROOT = "/workspace/app"


class CodingRuntimeError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _source_entries(payload: bytes) -> dict[str, bytes]:
    if not payload or len(payload) > 384 * 1024:
        raise CodingRuntimeError("SOURCE_BUNDLE_SIZE_INVALID")
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except (ValueError, zipfile.BadZipFile) as exc:
        raise CodingRuntimeError("SOURCE_BUNDLE_INVALID") from exc

    result: dict[str, bytes] = {}
    seen: set[str] = set()
    total = 0
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_SOURCE_FILES:
            raise CodingRuntimeError("SOURCE_BUNDLE_FILE_COUNT")
        for info in infos:
            name = info.filename
            path = PurePosixPath(name)
            mode = (info.external_attr >> 16) & 0xFFFF
            if (
                info.is_dir()
                or not name
                or name.startswith("/")
                or "\\" in name
                or "\x00" in name
                or any(part in {"", ".", ".."} for part in name.split("/"))
                or path.is_absolute()
                or path.as_posix() != name
                or (mode & 0o170000) not in {0, 0o100000}
                or name.casefold() in seen
            ):
                raise CodingRuntimeError("SOURCE_BUNDLE_PATH_INVALID")
            seen.add(name.casefold())
            total += info.file_size
            if total > MAX_SOURCE_BYTES or info.file_size > MAX_SOURCE_BYTES:
                raise CodingRuntimeError("SOURCE_BUNDLE_UNPACKED_SIZE")
            try:
                result[name] = archive.read(info)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise CodingRuntimeError("SOURCE_BUNDLE_INVALID") from exc

    required = {
        "frontend/index.html",
        "frontend/package.json",
        "frontend/src/api.ts",
        "backend/app/main.py",
        "backend/requirements.txt",
        "contracts/openapi.json",
    }
    if not required <= result.keys():
        raise CodingRuntimeError("FULLSTACK_SOURCE_INCOMPLETE")
    try:
        package = json.loads(result["frontend/package.json"])
        contract = json.loads(result["contracts/openapi.json"])
        paths = contract.get("paths", {})
        requirements = result["backend/requirements.txt"].decode("utf-8").lower()
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise CodingRuntimeError("FULLSTACK_SOURCE_INVALID") from exc
    scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
    api_source = result["frontend/src/api.ts"].decode("utf-8", errors="replace")
    if not isinstance(paths, dict) or not any(k.startswith("/api/") for k in paths):
        raise CodingRuntimeError("API_CONTRACT_INVALID")
    if not isinstance(scripts, dict) or not all(k in scripts for k in ("build", "preview")):
        raise CodingRuntimeError("FRONTEND_SCRIPTS_MISSING")
    if "fastapi" not in requirements or "uvicorn" not in requirements:
        raise CodingRuntimeError("BACKEND_RUNTIME_REQUIREMENTS_MISSING")
    if not re.search(r"(['\"`])/api(?:/|['\"`])", api_source):
        raise CodingRuntimeError("FRONTEND_API_CLIENT_MISSING")
    return result


def _validate_runtime_bundle(payload: bytes) -> None:
    if not payload.startswith(b"\x1f\x8b") or len(payload) > MAX_RUNTIME_BUNDLE_BYTES:
        raise CodingRuntimeError("RUNTIME_BUNDLE_SIZE_INVALID")
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
            members = archive.getmembers()
            if not members or len(members) > MAX_RUNTIME_ENTRIES:
                raise CodingRuntimeError("RUNTIME_BUNDLE_ENTRY_COUNT")
            names: set[str] = set()
            links: list[tuple[str, str]] = []
            total = 0
            for member in members:
                name = member.name
                path = PurePosixPath(name)
                if (
                    not name
                    or name.startswith("/")
                    or "\\" in name
                    or "\x00" in name
                    or any(part in {"", ".", ".."} for part in name.split("/"))
                    or path.is_absolute()
                    or path.as_posix() != name
                    or name.casefold() in names
                ):
                    raise CodingRuntimeError("RUNTIME_BUNDLE_PATH_INVALID")
                names.add(name.casefold())
                total += member.size
                if total > MAX_RUNTIME_UNPACKED_BYTES:
                    raise CodingRuntimeError("RUNTIME_BUNDLE_UNPACKED_SIZE")
                if member.issym():
                    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname))
                    if resolved == ".." or resolved.startswith("../") or resolved.startswith("/"):
                        raise CodingRuntimeError("RUNTIME_BUNDLE_LINK_INVALID")
                    links.append((name, member.linkname))
                elif not (member.isdir() or member.isfile()):
                    raise CodingRuntimeError("RUNTIME_BUNDLE_ENTRY_INVALID")
                elif member.islnk():
                    raise CodingRuntimeError("RUNTIME_BUNDLE_LINK_INVALID")
            for name, _target in links:
                parent = posixpath.dirname(name)
                while parent:
                    if parent.casefold() in {link.casefold() for link, _ in links}:
                        raise CodingRuntimeError("RUNTIME_BUNDLE_LINK_INVALID")
                    parent = posixpath.dirname(parent)
    except (OSError, tarfile.TarError, EOFError) as exc:
        raise CodingRuntimeError("RUNTIME_BUNDLE_INVALID") from exc


def _stage_files(files: dict[str, bytes], api_prefix: str) -> list[WriteEntry]:
    api_path_pattern = re.compile(r"(?P<quote>['\"`])(?P<path>/api)(?=[/'\"`?])")
    api_source = files["frontend/src/api.ts"].decode("utf-8")
    rewritten, count = api_path_pattern.subn(lambda match: f"{match.group('quote')}{api_prefix}", api_source)
    if count < 1:
        raise CodingRuntimeError("FRONTEND_API_REWRITE_FAILED")
    staged = dict(files)
    staged["frontend/src/api.ts"] = rewritten.encode("utf-8")
    entries: list[WriteEntry] = []
    for name, content in sorted(staged.items()):
        try:
            # Project source is text. Sending explicit UTF-8 text keeps the SDK's
            # multipart upload on the same path used by our already-verified
            # OpenSandbox file-write flow.
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CodingRuntimeError("SOURCE_FILE_ENCODING_INVALID") from exc
        # OpenSandbox's wire format expects octal digits as an integer (600),
        # not Python's converted decimal value 384 from 0o600.
        entries.append(WriteEntry(path=f"{APP_ROOT}/{name}", data=text, mode=600))
    return entries


async def _run_checked(
    sandbox: Sandbox,
    command: list[str],
    seconds: int,
    *,
    directory: str = APP_ROOT,
    background: bool = False,
) -> None:
    try:
        result = await asyncio.wait_for(
            sandbox.commands.run(
                command,
                opts=RunCommandOpts(
                    timeout=timedelta(seconds=seconds),
                    working_directory=directory,
                    background=background,
                ),
            ),
            timeout=seconds + 10,
        )
    except TimeoutError as exc:
        raise CodingRuntimeError("BUILD_COMMAND_TIMEOUT") from exc
    if result.error or result.exit_code not in (None, 0):
        raise CodingRuntimeError("BUILD_COMMAND_FAILED")


async def _destroy(sandbox: Sandbox | None) -> None:
    if sandbox is None:
        return
    try:
        await sandbox.destroy()
    except Exception:
        logger.warning("coding_sandbox_destroy_failed sandbox=%s", sandbox.id)
    finally:
        try:
            await sandbox.close()
        except Exception:
            pass


async def _probe(sandbox: Sandbox, port: int, path: str) -> bool:
    try:
        endpoint = await sandbox.get_endpoint(port)
        url = sandbox_endpoint_url(endpoint) + "/" + path.lstrip("/")
        async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
            response = await client.get(url, headers=endpoint.headers)
        return 200 <= response.status_code < 300
    except (httpx.HTTPError, Exception):
        return False


async def build_runtime_bundle(source_zip: bytes, run_id: str, user_id: str, tenant_id: str) -> bytes:
    """Install dependencies and test a source archive under registry-only egress."""
    files = _source_entries(source_zip)
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise CodingRuntimeError("RUN_ID_INVALID")

    sandbox: Sandbox | None = None
    try:
        sandbox = await Sandbox.create(
            IMAGE,
            timeout=timedelta(seconds=BUILD_LIMIT_SECONDS),
            ready_timeout=timedelta(seconds=120),
            connection_config=connection_config(),
            resource={"cpu": "1", "memory": "1Gi"},
            network_policy=NetworkPolicy(
                default_action="deny",
                egress=[
                    NetworkRule(action="allow", target="npmjs.org"),
                    NetworkRule(action="allow", target="*.npmjs.org"),
                    NetworkRule(action="allow", target="pypi.org"),
                    NetworkRule(action="allow", target="files.pythonhosted.org"),
                ],
            ),
            entrypoint=["sleep", str(BUILD_LIMIT_SECONDS)],
            metadata={
                "app": "enterprise-agent-os",
                "component": "coding-build",
                "run_id": run_id,
                "tenant_scope": hashlib.sha256(tenant_id.encode()).hexdigest()[:16],
                "owner_scope": hashlib.sha256(user_id.encode()).hexdigest()[:16],
            },
        )
        from packages.sandbox.ledger import safe_created
        await safe_created(
            sandbox_id=sandbox.id, tenant_id=tenant_id, owner_id=user_id,
            kind="coding_build", name=f"Coding 构建 {run_id[:8]}", image=IMAGE,
            cpu="1", memory="1Gi", ttl_seconds=BUILD_LIMIT_SECONDS, source_ref=run_id,
        )
        await sandbox.commands.run(
            ["mkdir", "-p", APP_ROOT],
            opts=RunCommandOpts(timeout=timedelta(seconds=10)),
        )
        await sandbox.files.write_files(_stage_files(files, f"/api/v1/coding-apps/{run_id}/preview/api"))
        build_script = f"""set -eu
cd {APP_ROOT}/frontend
if [ -f package-lock.json ]; then
  npm ci --ignore-scripts --no-audit --no-fund --fetch-retries=1
else
  npm install --ignore-scripts --no-audit --no-fund --fetch-retries=1
fi
npm run build -- --base=/api/v1/coding-apps/{run_id}/preview/
python3 -m venv --copies {APP_ROOT}/backend/.venv
{APP_ROOT}/backend/.venv/bin/pip install --no-cache-dir --prefer-binary -r {APP_ROOT}/backend/requirements.txt
PYTHONPATH={APP_ROOT}/backend {APP_ROOT}/backend/.venv/bin/python -m pytest -q {APP_ROOT}/backend/tests
tar -czf /workspace/runtime.tgz -C {APP_ROOT} \\
  frontend/package.json frontend/vite.config.ts frontend/package-lock.json \\
  frontend/node_modules frontend/dist backend/app backend/.venv
"""
        await _run_checked(sandbox, ["sh", "-lc", build_script], BUILD_LIMIT_SECONDS)
        try:
            payload = await sandbox.files.read_bytes("/workspace/runtime.tgz")
        except Exception as exc:
            raise CodingRuntimeError("RUNTIME_BUNDLE_READ_FAILED") from exc
        _validate_runtime_bundle(payload)
        return payload
    except CodingRuntimeError:
        raise
    except Exception as exc:
        logger.warning("coding_build_sandbox_failed error_type=%s", type(exc).__name__)
        raise CodingRuntimeError("BUILD_SANDBOX_UNAVAILABLE") from exc
    finally:
        sandbox_id = sandbox.id if sandbox is not None else None
        await _destroy(sandbox)
        from packages.sandbox.ledger import safe_destroyed
        await safe_destroyed(sandbox_id)


def _runtime_extract_script() -> str:
    return r'''import posixpath, tarfile
from pathlib import Path

archive_path = Path("/workspace/runtime.tgz")
root = Path("/workspace/app").resolve()
root.mkdir(parents=True, exist_ok=True)
with tarfile.open(archive_path, "r:gz") as archive:
    members = archive.getmembers()
    links = {m.name for m in members if m.issym()}
    for m in members:
        parts = m.name.split("/")
        if not m.name or m.name.startswith("/") or "\\" in m.name or any(p in {"", ".", ".."} for p in parts):
            raise ValueError("invalid path")
        if not (m.isfile() or m.isdir() or m.issym()) or m.islnk():
            raise ValueError("invalid member")
        p = root.joinpath(*parts)
        if not p.resolve(strict=False).is_relative_to(root):
            raise ValueError("path escapes root")
        if m.issym():
            target = posixpath.normpath(posixpath.join(posixpath.dirname(m.name), m.linkname))
            if target == ".." or target.startswith("../") or target.startswith("/"):
                raise ValueError("link escapes root")
        parent = posixpath.dirname(m.name)
        while parent:
            if parent in links:
                raise ValueError("entry descends through a symlink")
            parent = posixpath.dirname(parent)
    for m in members:
        p = root.joinpath(*m.name.split("/"))
        if m.isdir():
            p.mkdir(parents=True, exist_ok=True)
        elif m.issym():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.symlink_to(m.linkname)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(m)
            if source is None:
                raise ValueError("missing content")
            with source, p.open("xb") as destination:
                while chunk := source.read(1024 * 1024):
                    destination.write(chunk)
            p.chmod(m.mode & 0o755 or 0o600)
archive_path.unlink()
'''


async def start_runtime(bundle: bytes, run_id: str, user_id: str, tenant_id: str) -> str:
    """Start the already-built app in a second no-egress sandbox."""
    _validate_runtime_bundle(bundle)
    sandbox: Sandbox | None = None
    try:
        sandbox = await Sandbox.create(
            IMAGE,
            timeout=timedelta(seconds=RUN_LIMIT_SECONDS),
            ready_timeout=timedelta(seconds=120),
            connection_config=connection_config(),
            resource={"cpu": "1", "memory": "768Mi"},
            network_policy=NetworkPolicy(default_action="deny", egress=[]),
            entrypoint=["sleep", str(RUN_LIMIT_SECONDS)],
            metadata={
                "app": "enterprise-agent-os",
                "component": "coding-preview",
                "run_id": run_id,
                "tenant_scope": hashlib.sha256(tenant_id.encode()).hexdigest()[:16],
                "owner_scope": hashlib.sha256(user_id.encode()).hexdigest()[:16],
            },
        )
        from packages.sandbox.ledger import safe_created
        await safe_created(
            sandbox_id=sandbox.id, tenant_id=tenant_id, owner_id=user_id,
            kind="coding_preview", name=f"Coding 预览 {run_id[:8]}", image=IMAGE,
            cpu="1", memory="768Mi", ttl_seconds=RUN_LIMIT_SECONDS, source_ref=run_id,
        )
        await sandbox.files.write_file("/workspace/runtime.tgz", bundle, mode=600)
        await _run_checked(sandbox, ["python3", "-c", _runtime_extract_script()], 30, directory="/workspace")
        await _run_checked(
            sandbox,
            [
                "/workspace/app/backend/.venv/bin/uvicorn", "app.main:app",
                "--host", "0.0.0.0", "--port", "8000", "--no-access-log",
            ],
            RUN_LIMIT_SECONDS,
            directory="/workspace/app/backend",
            background=True,
        )
        await _run_checked(
            sandbox,
            [
                "/usr/local/bin/npm", "run", "preview", "--", "--host", "0.0.0.0",
                "--port", "4173", "--strictPort",
            ],
            RUN_LIMIT_SECONDS,
            directory="/workspace/app/frontend",
            background=True,
        )
        for _ in range(30):
            if await _probe(sandbox, 8000, "api/items") and await _probe(sandbox, 4173, ""):
                sandbox_id = sandbox.id
                await sandbox.close()
                sandbox = None
                return sandbox_id
            await asyncio.sleep(0.5)
        raise CodingRuntimeError("APP_HEALTH_CHECK_FAILED")
    except CodingRuntimeError:
        raise
    except Exception as exc:
        logger.warning("coding_runtime_start_failed error_type=%s", type(exc).__name__)
        raise CodingRuntimeError("RUNTIME_SANDBOX_UNAVAILABLE") from exc
    finally:
        if sandbox is not None:
            sandbox_id = sandbox.id
            await _destroy(sandbox)
            from packages.sandbox.ledger import safe_destroyed
            await safe_destroyed(sandbox_id, status="failed")


async def stop_runtime(sandbox_id: str) -> None:
    sandbox = await Sandbox.connect(sandbox_id, connection_config=connection_config())
    await _destroy(sandbox)
    from packages.sandbox.ledger import safe_destroyed
    await safe_destroyed(sandbox_id)
