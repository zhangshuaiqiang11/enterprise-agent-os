"""Generate and store a script-free, self-contained page through Studio."""

import html
from html.parser import HTMLParser
import logging
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

PROJECT = "studio-static-web"
ARTIFACT_KIND = "studio-static-web-v1"
MAX_ARTIFACT_BYTES = 64 * 1024
_REQUEST = re.compile(
    r"^(?:(?:请|帮我|麻烦|我想要|我想|给我|直接|现在)\s*)*"
    r"(?:写|做|生成|创建|设计|制作|开发|实现|搭建).{0,180}(?:网页|HTML\b|页面|静态网站)",
    re.I | re.S,
)
_OUTSIDE_V1 = re.compile(r"\b(?:vue|react|vite|javascript|node\.js)\b|后端|数据库|登录系统|知识库|附件", re.I)
_TAGS = frozenset(
    "main section article aside header footer div span p h1 h2 h3 h4 strong em small b i "
    "figure figcaption ul ol li dl dt dd code pre blockquote br hr details summary".split()
)
_VOID = {"br", "hr"}
_ATTRS = {"id", "class", "title", "role", "aria-label", "aria-hidden", "lang", "dir", "open"}
_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_PROMPT = """把用户的描述做成漂亮、可直接打开的单页小作品。仅输出 JSON 对象，字段 title、body、css。
body 仅为 HTML 片段，可用 main section article aside header footer div span p h1 h2 h3 h4 strong em small b i figure figcaption ul ol li dl dt dd code pre blockquote br hr details summary。属性只用 class、id、title、role、aria-label、aria-hidden、lang、dir、open。
所有布局、插画和动画用 CSS 实现。视觉要贴合主题，动画尊重 prefers-reduced-motion。禁止脚本、外部资源、链接和表单。保持源码精简，约 1000 token，完成闭合后直接结束。"""


def requested(text: str) -> bool:
    return bool(_REQUEST.search(text) and not _OUTSIDE_V1.search(text))


class StaticPage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=16000)
    css: str = Field(max_length=16000)


class _FragmentValidator(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in _TAGS or any(name not in _ATTRS for name, _ in attrs):
            raise ValueError("unsupported HTML element or attribute")
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            raise ValueError("unbalanced HTML")

    def handle_startendtag(self, tag, attrs):
        if tag not in _VOID:
            raise ValueError("unsupported self-closing HTML element")
        self.handle_starttag(tag, attrs)

    def handle_decl(self, decl):
        raise ValueError("unsupported HTML declaration")

    def unknown_decl(self, decl):
        raise ValueError("unsupported HTML declaration")

    def handle_pi(self, data):
        raise ValueError("unsupported HTML processing instruction")


def render_page(page: StaticPage) -> str:
    parser = _FragmentValidator()
    parser.feed(page.body)
    parser.close()
    if parser.stack or "<" in page.css or "\x00" in page.body + page.css:
        raise ValueError("incomplete or unsafe page")
    title = html.escape(page.title)
    return (
        f'<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{page.css}</style></head>"
        f"<body>{page.body}</body></html>"
    )


async def generate_page(user, text: str):
    from packages.database.session import SessionLocal
    from packages.governance import model_gateway
    from packages.governance.asset_runtime import fresh
    from packages.orchestration.chat_progress import progress_step
    from packages.services.file_service import FileService, FileServiceError
    from packages.storage.object_store import get_object_store

    def authorize(actor):
        if not {"agent:invoke", "file:read", "file:write"} <= set(actor.permissions):
            raise HTTPException(403, "生成网页需要模型调用及文件读写权限。")

    authorize(user)
    with progress_step("web.generate", "生成单页 HTML"):
        result = await model_gateway.generate(
            user, text, system=_PROMPT, stage="static_web_generation", direct_json=True,
        )
    with progress_step("web.validate", "检查网页结构和资源"):
        answer = result["answer"].strip()
        if answer.startswith("```") and answer.endswith("```"):
            answer = answer.partition("\n")[2][:-3].strip()
        try:
            page = StaticPage.model_validate_json(answer)
            render_page(page)
        except ValueError:
            raise HTTPException(503, "网页内容未通过结构检查。请缩小页面范围后重试。") from None
    with progress_step("web.save", "保存私有网页"):
        actor = await fresh(user)
        authorize(actor)
        try:
            async with SessionLocal.begin() as db:
                service = FileService(db, get_object_store())
                file, version = await service.upload(
                    actor, PROJECT, "web-page.json", page.model_dump_json().encode("utf-8"),
                    "application/json", artifact_kind=ARTIFACT_KIND,
                )
                file_id, version_number = file.id, version.version
        except FileServiceError as exc:
            raise HTTPException(exc.status_code, exc.message) from exc
        except Exception as exc:
            logger.warning("static_web_save_failed error_type=%s", type(exc).__name__)
            raise HTTPException(503, "网页已经生成，文件保存失败。请检查对象存储服务。") from None
    link = f"/studio/web/{file_id}/{version_number}"
    return (
        f"已生成单页网页。[打开预览]({link})\n\n预览页也可以下载 HTML 源码。",
        {"source": "governed", "outcome": "completed"},
    )
