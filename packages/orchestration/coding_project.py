"""Generate a private source archive without running generated code on the host."""

import ast
import io
import json
from pathlib import PurePosixPath
import re
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.orchestration.chat_progress import progress_step
from packages.orchestration.coding_intent import CodingPlan, plan_coding
from packages.storage.coding_artifacts import ZIP_KIND as ARTIFACT_KIND, ZIP_PROJECT as PROJECT


LEGACY_ARTIFACT_KIND = "studio-coding-source-v1"
MAX_SOURCE_BYTES = 192 * 1024
_PATH_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,55}\Z")
_FILE_TYPES = {".html", ".css", ".js", ".jsx", ".ts", ".tsx", ".vue", ".json", ".py", ".txt", ".md", ".toml"}
_WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


class SourceFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(max_length=160)
    content: str = Field(min_length=1, max_length=24000)


class SourceProject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    files: list[SourceFile] = Field(min_length=1, max_length=32)


def required_files(plan: CodingPlan) -> tuple[str, ...]:
    if plan.kind == "component":
        return ("README.md", "src/Component.vue" if plan.frontend == "vue" else "src/Component.tsx")
    if plan.kind == "desktop":
        return ("README.md", "main.py", "requirements.txt")
    if plan.kind == "backend":
        return ("README.md", "app/main.py", "requirements.txt", "contracts/openapi.json", "tests/test_api.py")
    if plan.kind == "fullstack":
        entry = "App.vue" if plan.frontend == "vue" else "App.tsx"
        return (
            "README.md", "contracts/openapi.json", "backend/app/main.py", "backend/requirements.txt",
            "backend/tests/test_api.py", "frontend/package.json", "frontend/index.html",
            f"frontend/src/{entry}", "frontend/src/api.ts",
        )
    if plan.frontend == "html":
        return ("README.md", "index.html")
    entry = "App.vue" if plan.frontend == "vue" else "App.tsx"
    return ("README.md", "package.json", "index.html", f"src/{entry}")


def _validated_files(bundle: SourceProject) -> dict[str, str]:
    files = {}
    seen = set()
    size = 0
    for item in bundle.files:
        path = item.path
        segments = path.split("/")
        if (not 1 <= len(segments) <= 6
                or any(not _PATH_PART.fullmatch(part) or part.endswith(".")
                       or _WINDOWS_DEVICE.match(part) for part in segments)
                or PurePosixPath(path).suffix.lower() not in _FILE_TYPES
                or path.casefold() in seen
                or "\x00" in item.content):
            raise ValueError("unsupported or duplicate source file")
        seen.add(path.casefold())
        size += len(item.content.encode("utf-8"))
        if size > MAX_SOURCE_BYTES:
            raise ValueError("source bundle too large")
        if path.endswith(".py"):
            ast.parse(item.content, filename=path)
        if path.endswith(".json"):
            json.loads(item.content)
        files[path] = item.content
    if any(parent.as_posix().casefold() in seen for path in files
           for parent in PurePosixPath(path).parents if parent != PurePosixPath(".")):
        raise ValueError("file path also used as a directory")
    return files


def _validate_delivery(plan: CodingPlan, bundle: SourceProject) -> dict[str, str]:
    files = _validated_files(bundle)
    missing = sorted(set(required_files(plan)) - files.keys())
    if missing:
        raise ValueError("required source files missing")
    if plan.kind in {"backend", "fullstack"}:
        schema = json.loads(files["contracts/openapi.json"])
        paths = schema.get("paths", {}) if isinstance(schema, dict) else {}
        if not isinstance(paths, dict) or not paths:
            raise ValueError("no API contract")
        if plan.kind == "fullstack":
            client = files["frontend/src/api.ts"]
            if not any(path.startswith("/api/") and path.split("{", 1)[0] in client for path in paths):
                raise ValueError("frontend does not reference the API contract")
    return files


def make_source_zip(bundle: SourceProject) -> bytes:
    files = _validated_files(bundle)
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for path, content in sorted(files.items()):
            archive.writestr(path, content.encode("utf-8"))
    return buffer.getvalue()


def _instructions(plan: CodingPlan) -> str:
    return (
        "按给定的软件计划编写一份可交付的源码目录。只输出 JSON，形如 "
        '{"files":[{"path":"README.md","content":"文件内容"}]}。'
        "必需文件：" + "、".join(required_files(plan)) + "。"
        "每个文件用相对路径，交付源码和说明。模型环境不执行安装、构建、部署、访问企业系统或签名。"
        "禁止使用真实凭据或内部地址。独立后端用 FastAPI。共享状态使用项目隔离的本地存储。"
        "连接企业数据时只写清晰的配置位和样例，默认不开启连接。"
        "全栈的 OpenAPI 路径以 /api/ 开头，前端统一通过 src/api.ts 的相对 URL 调用，"
        "Vite 开发代理和生产路由说明都要与契约一致。"
        "README 写清依赖、启动、验证、已知限制、数据是否为样例。"
        f"计划 类型 {plan.kind}，前端 {plan.frontend}，数据 {plan.data}，目标平台 {plan.target_platform}。"
    )


async def deliver_coding(user, text: str, prior_artifact: dict | None = None):
    from packages.database.session import SessionLocal
    from packages.governance import model_gateway
    from packages.governance.asset_runtime import fresh
    from packages.services.file_service import FileService, FileServiceError
    from packages.storage.object_store import get_coding_object_store, get_object_store
    from asyncio import to_thread

    with progress_step("coding.plan", "判断交付类型和数据范围"):
        plan = plan_coding(text)
        if not plan:
            raise HTTPException(422, "请说明要创建的网页、应用或软件。")
    if plan.kind == "deploy_existing":
        if prior_artifact:
            with progress_step("coding.authorize", "复核上轮项目版本权限"):
                try:
                    async with SessionLocal() as db:
                        actor = await fresh(user)
                        handle = await FileService(db, get_object_store()).open_download(
                            actor, prior_artifact["file_id"], prior_artifact["version"],
                        )
                        if handle.version.metadata_json.get("artifact_kind") != prior_artifact["type"]:
                            raise HTTPException(404, "项目制品已不可用。")
                except FileServiceError as exc:
                    raise HTTPException(exc.status_code, exc.message) from exc
            return (
                "已找到并复核上轮项目的源码版本。当前工作台未配置部署执行器，本轮未部署。",
                {"source": "governed", "outcome": "stopped", "coding_artifact": prior_artifact},
            )
        return (
            "已识别为部署已有项目。目前缺少可部署的项目版本和目标环境，未开始部署。",
            {"source": "governed", "outcome": "stopped"},
        )
    if not {"agent:invoke", "file:read", "file:write"} <= set(user.permissions):
        raise HTTPException(403, "生成源码包需要模型调用及文件读写权限。")
    with progress_step("coding.storage", "确认私有 MinIO 可用"):
        try:
            store = get_coding_object_store()
            await to_thread(store.ensure_bucket)
        except Exception:
            raise HTTPException(503, "私有 MinIO 暂不可用，本次尚未生成源码。") from None
    with progress_step("coding.generate", "按项目清单生成源码"):
        response = await model_gateway.generate(
            user, text, system=_instructions(plan), direct_json=True, stage="coding_source_generation",
        )
    with progress_step("coding.validate", "核对源码清单和接口引用"):
        try:
            bundle = SourceProject.model_validate_json(response["answer"])
            files = _validate_delivery(plan, bundle)
            payload = make_source_zip(bundle)
        except (ValueError, SyntaxError):
            raise HTTPException(422, "生成的项目没有通过文件清单、语法或接口引用检查，本轮未发布源码包。") from None
    with progress_step("coding.store", "保存私有源码版本"):
        actor = await fresh(user)
        if not {"file:read", "file:write"} <= set(actor.permissions):
            raise HTTPException(403, "文件权限已变化。")
        try:
            async with SessionLocal.begin() as db:
                file, version = await FileService(db, store).upload(
                    actor, PROJECT, "source.zip", payload, "application/zip",
                    artifact_kind=ARTIFACT_KIND,
                )
                file_id, number = file.id, version.version
        except FileServiceError as exc:
            raise HTTPException(exc.status_code, exc.message) from exc
        except Exception:
            raise HTTPException(503, "项目已生成，但私有对象存储保存失败。") from None
    notes = [f"已生成 {len(files)} 个源码文件并保存到私有 MinIO。[下载源码 ZIP](/studio/source/{file_id}/{number}?download=1)",
             "已检查目录、Python 语法和 JSON 格式，尚未在运行环境构建或启动。"]
    app_run = None
    if plan.kind == "fullstack":
        with progress_step("coding.build", "隔离构建前端与后端并验证接口"):
            try:
                from packages.services.coding_apps import launch_coding_app

                async with SessionLocal() as db:
                    app_run = await launch_coding_app(db, await fresh(user), file_id, number)
                notes[1] = "隔离构建与后端测试已通过，后端 API 和前端预览运行在独立实例中。"
                notes.append(f"[打开私有应用预览](/studio/apps/{app_run.id})")
                notes.append("预览地址只对项目所有者开放，运行实例将在 10 分钟后回收。该示例的数据随预览实例保存，到期后回收。")
            except HTTPException:
                notes[1] = "源码包已私有保存。隔离构建或预览启动没有通过，本轮没有生成可打开的预览地址。"
                notes.append("可在文件与附件中查看源码包，或稍后重试运行。")
    if plan.data == "enterprise":
        notes.append("企业数据连接尚未启用，源码只包含配置方式及样例。")
    if plan.deployment_requested:
        notes.append("本轮未部署，暂无部署地址。")
    if plan.binary_requested:
        target = {"windows": "Windows", "macos": "macOS", "linux": "Linux"}.get(plan.target_platform)
        notes.append(f"当前提供桌面源码。{'目标平台 ' + target + ' 的' if target else '目标平台的'}构建与安装包尚未生成。")
    return "\n\n".join(notes), {
        "source": "governed", "outcome": "partial",
        "coding_artifact": {"file_id": file_id, "version": number, "type": ARTIFACT_KIND},
        **({"coding_app_run_id": app_run.id} if app_run else {}),
    }
