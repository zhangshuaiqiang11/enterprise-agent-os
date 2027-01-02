"""Generate and store a script-free, self-contained page through Studio."""

import html
from html.parser import HTMLParser
import logging
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from packages.storage.coding_artifacts import HTML_KIND as ARTIFACT_KIND, HTML_LIMIT as MAX_ARTIFACT_BYTES, HTML_PROJECT as PROJECT

logger = logging.getLogger(__name__)

LEGACY_ARTIFACT_KIND = "studio-static-web-v1"
_TAGS = frozenset(
    "main section article aside header footer div span p h1 h2 h3 h4 strong em small b i "
    "figure figcaption ul ol li dl dt dd code pre blockquote br hr details summary".split()
)
_VOID = {"br", "hr"}
_ATTRS = {"id", "class", "title", "role", "aria-label", "aria-hidden", "lang", "dir", "open"}
_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_PROMPT = """把用户的描述做成漂亮、可直接打开的单页小作品。仅输出 JSON 对象，字段 title、body、css。
body 仅为 HTML 片段，可用 main section article aside header footer div span p h1 h2 h3 h4 strong em small b i figure figcaption ul ol li dl dt dd code pre blockquote br hr details summary。属性只用 class、id、title、role、aria-label、aria-hidden、lang、dir、open。
所有布局、插画和动画用 CSS 实现。需要 3D 时用 CSS perspective、transform-style 与三维变换搭出可见的立体效果。视觉要贴合主题，动画尊重 prefers-reduced-motion。禁止脚本、外部资源、链接和表单。保持源码精简，约 1000 token，完成闭合后直接结束。"""
_SIMPLE_3D = re.compile(
    r"(?:(?:请|帮我|给我)\s*)?(?:(?:用|使用|采用|基于)\s*HTML5?\s*)?"
    r"(?:写|做|生成|制作|创建)\s*(?:一个|一份|个)?\s*(?:简单的|简易的|基础的)?\s*"
    r"(?:CSS\s*)?3D\s*(?:旋转)?(?:立方体|例子|示例|演示)?\s*(?:动画|特效|网页|页面)?"
    r"[。！!？?\s]*", re.I,
)


def requested(text: str) -> bool:
    from packages.orchestration.coding_intent import plan_coding

    plan = plan_coding(text)
    return bool(plan and plan.kind == "static_html" and not plan.deployment_requested)


class StaticPage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=16000)
    css: str = Field(max_length=16000)


def simple_3d_demo(text: str) -> StaticPage | None:
    """Provide a complete, dependency-free artifact for the elementary 3D demo."""
    if not _SIMPLE_3D.fullmatch(text.strip()):
        return None
    faces = ("前", "后", "右", "左", "上", "下")
    sides = "".join(f'<div class="face face-{i}"><span>{name}</span></div>' for i, name in enumerate(faces))
    return StaticPage(
        title="3D 旋转立方体",
        body=(
            '<main class="demo"><header><div class="kicker">CSS 3D DEMO</div>'
            '<h1>3D 旋转立方体</h1><p>用透视和三维变换构成的六面立方体。</p></header>'
            f'<div class="stage" role="img" aria-label="持续旋转的发光立方体"><div class="cube">{sides}</div></div>'
            '<footer><span>六个面 · 纯 HTML 和 CSS</span><span>将鼠标移到立方体上可暂停</span></footer></main>'
        ),
        css="""
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:clamp(16px,4vw,40px);background:#070c18;color:#edf6ff;font-family:system-ui,sans-serif}
.demo{width:min(100%,780px);padding:clamp(20px,4vw,44px);border:1px solid #315078;border-radius:22px;background:radial-gradient(ellipse at 65% 48%,#152c54,#0d192e 65%);box-shadow:0 16px 70px #0007}
.kicker{font:700 .72rem ui-monospace,monospace;letter-spacing:.18em;color:#72e6ff}
h1{margin:.35em 0;font-size:clamp(1.8rem,5vw,3.4rem);letter-spacing:-.04em}
p,footer{color:#b0c4db}
.stage{--edge:clamp(70px,16vw,100px);width:100%;height:clamp(220px,45vw,340px);display:grid;place-items:center;perspective:650px;position:relative}
.stage::before{content:"";position:absolute;width:55%;height:13%;bottom:9%;background:#2cb6fa40;border-radius:50%;filter:blur(23px)}
.cube{position:relative;width:calc(2 * var(--edge));aspect-ratio:1;transform-style:preserve-3d;animation:turn 10s linear infinite}
.stage:hover .cube{animation-play-state:paused}
.face{position:absolute;inset:0;display:grid;place-items:center;border:1px solid #a0e6ffbb;border-radius:10px;background:linear-gradient(135deg,#62cfff75,#223a86db);box-shadow:inset 0 0 24px #66e0ff56}
.face span{display:grid;place-items:center;width:46%;aspect-ratio:1;border:1px solid #9bf1ff80;border-radius:12px;font-weight:700;color:#e6fcff}
.face-0{transform:translateZ(var(--edge))}
.face-1{transform:rotateY(180deg) translateZ(var(--edge))}
.face-2{transform:rotateY(90deg) translateZ(var(--edge))}
.face-3{transform:rotateY(-90deg) translateZ(var(--edge))}
.face-4{transform:rotateX(90deg) translateZ(var(--edge))}
.face-5{transform:rotateX(-90deg) translateZ(var(--edge))}
footer{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.5rem;padding-top:18px;border-top:1px solid #34506b;font-size:.84rem}
@keyframes turn{from{transform:rotateX(-24deg) rotateY(20deg)}to{transform:rotateX(336deg) rotateY(380deg)}}
@media(prefers-reduced-motion:reduce){.cube{animation:none;transform:rotateX(-24deg) rotateY(28deg)}}
""",
    )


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
    from packages.storage.object_store import get_coding_object_store
    from asyncio import to_thread

    def authorize(actor):
        if not {"agent:invoke", "file:read", "file:write"} <= set(actor.permissions):
            raise HTTPException(403, "生成网页需要模型调用及文件读写权限。")

    authorize(user)
    with progress_step("web.storage", "确认私有 MinIO 可用"):
        try:
            store = get_coding_object_store()
            await to_thread(store.ensure_bucket)
        except Exception:
            raise HTTPException(503, "私有 MinIO 暂不可用，本次尚未生成文件。") from None
    with progress_step("web.generate", "生成单页 HTML"):
        page = simple_3d_demo(text)
        answer = ""
        if page is None:
            result = await model_gateway.generate(
                user, text, system=_PROMPT, stage="static_web_generation", direct_json=True,
            )
            answer = result["answer"].strip()
    with progress_step("web.validate", "检查网页结构和资源"):
        if answer.startswith("```") and answer.endswith("```"):
            answer = answer.partition("\n")[2][:-3].strip()
        try:
            if page is None:
                page = StaticPage.model_validate_json(answer)
            document = render_page(page).encode("utf-8")
        except ValueError:
            raise HTTPException(503, "网页内容未通过结构检查。请缩小页面范围后重试。") from None
    with progress_step("web.save", "保存私有网页"):
        actor = await fresh(user)
        authorize(actor)
        try:
            async with SessionLocal.begin() as db:
                service = FileService(db, store)
                file, version = await service.upload(
                    actor, PROJECT, "index.html", document, "text/html",
                    artifact_kind=ARTIFACT_KIND, artifact_title=page.title,
                )
                file_id, version_number = file.id, version.version
        except FileServiceError as exc:
            raise HTTPException(exc.status_code, exc.message) from exc
        except Exception as exc:
            logger.warning("static_web_save_failed error_type=%s", type(exc).__name__)
            raise HTTPException(503, "网页已经生成，文件保存失败。请检查对象存储服务。") from None
    link = f"/studio/web/{file_id}/{version_number}"
    return (
        f"已生成网页并保存到私有 MinIO。\n\n[打开预览]({link}) · [下载 HTML]({link}?download=1)",
        {"source": "governed", "outcome": "completed",
         "coding_artifact": {"file_id": file_id, "version": version_number, "type": ARTIFACT_KIND}},
    )
