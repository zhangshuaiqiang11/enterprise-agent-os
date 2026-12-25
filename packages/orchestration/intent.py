import logging
import os
import re
from typing import Any, Literal

from openai import AsyncOpenAI

from packages.orchestration.onboarding import identify

logger = logging.getLogger(__name__)

IntentKind = Literal[
    "greeting",
    "onboarding",
    "onboarding_ambiguous",
    "file_audit",
    "review",
    "patent",
    "general_qa",
]

GREETING_RE = re.compile(
    r"^(?:(?:你|还)?在(?:吗|不在|么)|你好|您好|嗨|哈喽|早|早上好|下午好|晚上好|hi|hello|hey|test|测试一下|测试|有人吗|能用吗)[!！。,.，~～？?]*$",
    re.IGNORECASE,
)

FILE_AUDIT_RE = re.compile(
    r"(分镜|多模态|附件|配音|角色图片|角色图|minio|上传文件|文件核对|沙箱核对|交付清单|沙箱统计|镜头数)",
    re.IGNORECASE,
)

REVIEW_RE = re.compile(
    r"(审批|复核|批准|驳回|待审核|review-\d+)",
    re.IGNORECASE,
)

PATENT_RE = re.compile(
    r"(专利|权利要求|现有技术|技术方案|交底书|专利检索)",
    re.IGNORECASE,
)

ONBOARDING_HINT_RE = re.compile(
    r"(入职|报到|新员工|新人|开户|办账号|领设备|只要账号|只要设备|不要设备|不要账号|知识库建议)",
    re.IGNORECASE,
)


def classify_intent(text: str) -> dict[str, Any]:
    """Classify ANY free-form user message without rejecting or rewriting raw_text."""
    raw = text.strip()

    if GREETING_RE.match(raw):
        return {
            "intent": "greeting",
            "label": "日常问候 / 在线确认",
            "confidence": "high",
            "raw_text": raw,
            "reason": "命中问候或在线探测表达，无需进入规划 DAG。",
            "suggested_route": "chat",
            "slots": {},
        }

    # 文件与多模态附件核对意图
    if FILE_AUDIT_RE.search(raw):
        return {
            "intent": "file_audit",
            "label": "文件与多模态沙箱核对",
            "confidence": "high",
            "raw_text": raw,
            "reason": "识别到分镜/附件/配音/MinIO/沙箱等关键词。",
            "suggested_route": "files",
            "slots": {},
        }

    # 审批与复核意图
    if REVIEW_RE.search(raw) and not ONBOARDING_HINT_RE.search(raw):
        return {
            "intent": "review",
            "label": "人工审批 / 复核查询",
            "confidence": "medium",
            "raw_text": raw,
            "reason": "识别到审批或复核关键词。",
            "suggested_route": "reviews",
            "slots": {},
        }

    # 尝试入职规划槽位解析：只有命中入职线索，或精确解析出唯一岗位时才归入 onboarding
    has_onboarding_hint = bool(ONBOARDING_HINT_RE.search(raw))
    try:
        info, rest = identify(raw)
        if has_onboarding_hint or info.get("position") or info.get("positions"):
            return {
                "intent": "onboarding",
                "label": "入职规划",
                "confidence": "high" if has_onboarding_hint else "medium",
                "raw_text": raw,
                "reason": "成功解析入职岗位槽位，可直接进入规划确认。",
                "suggested_route": "plan",
                "slots": {
                    "position": info.get("position"),
                    "department": info.get("department"),
                    "grade": info.get("grade"),
                    "delegated": info.get("delegated", False),
                    "positions_count": len(info.get("positions") or []),
                    "goal_hint": rest,
                },
            }
    except ValueError as exc:
        if has_onboarding_hint:
            # 用户确实想办入职，但有多个岗位或职级冲突 -> 温和反问，绝不抛 422 拦死输入框
            return {
                "intent": "onboarding_ambiguous",
                "label": "入职规划（需补充确认）",
                "confidence": "medium",
                "raw_text": raw,
                "reason": str(exc),
                "suggested_route": "chat",
                "slots": {},
            }

    # 专利领域意图
    if PATENT_RE.search(raw):
        return {
            "intent": "patent",
            "label": "专利分析 / 检索规划",
            "confidence": "medium",
            "raw_text": raw,
            "reason": "识别到专利领域关键词。",
            "suggested_route": "patent-planner",
            "slots": {},
        }

    return {
        "intent": "general_qa",
        "label": "通用咨询 / 自由对话",
        "confidence": "low",
        "raw_text": raw,
        "reason": "未命中特定工作流规则，先按通用对话接收并保留原文与 Trace。",
        "suggested_route": "chat",
        "slots": {},
    }


def extract_chat_history(events: list[dict[str, Any]], max_turns: int = 12) -> list[dict[str, str]]:
    """Build OpenAI-style multi-turn messages from StudioRun events."""
    messages: list[dict[str, str]] = []
    for ev in events:
        kind = ev.get("kind")
        snap = ev.get("snapshot") or {}
        if kind in ("start", "chat.user"):
            content = str(snap.get("raw_text") or snap.get("text") or "").strip()
            if content:
                messages.append({"role": "user", "content": content})
        elif kind == "chat.reply":
            answer = str(snap.get("answer") or "").strip()
            if answer:
                messages.append({"role": "assistant", "content": answer})
    return messages[-(max_turns * 2) :]


def _recall_self_name(history: list[dict[str, str]]) -> str | None:
    for msg in reversed(history):
        if msg["role"] != "user":
            continue
        m = re.search(r"(?:我叫|我是|名字是)\s*([A-Za-z0-9_\u4e00-\u9fa5]{1,24})", msg["content"])
        if m:
            name = re.sub(r"(?:知道吗|对吗|吗|呀|啊|呢)$", "", m.group(1)).strip()
            if name and name not in ("谁", "哪位"):
                return name
    return None


def build_chat_reply(
    parsed: dict[str, Any],
    history: list[dict[str, str]] | None = None,
    user_context: dict[str, Any] | None = None,
) -> str:
    """Clean, natural fallback reply when LLM is not configured or unreachable."""
    intent = parsed["intent"]
    raw = parsed["raw_text"]
    hist = history or []
    ctx = user_context or {}
    username = ctx.get("username", "")
    tenant = ctx.get("tenant_id", "")

    if intent == "greeting":
        return "在的，有什么我可以帮你的？你可以直接问我问题，也可以让我帮你处理入职规划、文件核对或审批。"

    if intent == "onboarding_ambiguous":
        return f"你想办理入职规划的话，还需要确认一下：{parsed['reason']}。你可以直接告诉我具体岗位和需求，比如「专利流程主管入职，只要账号」。"

    if intent == "file_audit":
        return "可以的。请从左侧「文件与附件」上传对应分镜、图片或配音并发布，绑定到当前对话编号后点「触发沙箱核对」，结果会同步回这里的执行记录。"

    if intent == "review":
        return "好的，你可以在左侧「审批中心」查看待处理审批，或切换到审批流程输入编号（例如 review-001）进行复核。"

    if intent == "patent":
        return "了解，涉及专利分析或检索规划的话，可以把顶部模式切到 patent-planner 直接发起任务，或者先告诉我你想调研的技术方向。"

    # 上下文记忆与身份问答兜底
    if re.search(r"我是谁|还记得我|我叫什么", raw):
        remembered = _recall_self_name(hist)
        account_info = f"当前登录账号是 {username}（租户 {tenant}）" if username else ""
        if remembered:
            return f"你是 {remembered}" + (f"，{account_info}。" if account_info else "。")
        if account_info:
            return f"你还没有在对话里告诉我名字，不过你的{account_info}。"
        return "你还没有在对话里告诉我你的名字，怎么称呼你？"

    m_intro = re.search(r"(?:我叫|我是)\s*([A-Za-z0-9_\u4e00-\u9fa5]{1,24})", raw)
    if m_intro and len(raw) <= 30:
        name = re.sub(r"(?:知道吗|对吗|吗|呀|啊|呢)$", "", m_intro.group(1)).strip()
        if name and name not in ("谁", "哪位"):
            return f"记住了，你好 {name}！有什么我可以帮你的吗？"

    return (
        "收到。目前这个对话窗口还没有连上在线大模型服务（或网关暂不可达），我暂时只能处理入职规划、文件核对、审批指引和基础上下文对话。"
        "如果你已经启动了 LiteLLM，检查一下 AGENT_LLM_BASE_URL 和 AGENT_LLM_API_KEY 后就能直接进行完整自然语言对话。"
    )


async def generate_chat_reply(
    parsed: dict[str, Any],
    history: list[dict[str, str]],
    user_context: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Use configured LLM (LiteLLM / OpenAI-compatible) for natural multi-turn replies, with graceful fallback."""
    intent = parsed["intent"]
    # 明确需要平台操作指引的领域意图，或者未配置大模型时，给出清晰自然的引导/上下文回复
    api_key = os.getenv("AGENT_LLM_API_KEY", "").strip()
    base_url = os.getenv("AGENT_LLM_BASE_URL", "").strip()
    model = os.getenv("AGENT_LLM_MODEL", "agent-fast").strip() or "agent-fast"

    if intent in ("file_audit", "review", "patent", "onboarding_ambiguous") or not (api_key and base_url):
        return build_chat_reply(parsed, history=history, user_context=user_context), {
            "source": "fallback",
            "model": None,
        }

    system_prompt = (
        "你是 Enterprise Agent OS 的企业智能助手。\n"
        f"当前登录用户：{user_context.get('username', '未知')}，"
        f"所属租户：{user_context.get('tenant_id', '未知')}，"
        f"角色：{', '.join(user_context.get('roles') or []) or '无'}。\n"
        "平台当前可用能力：入职规划（可写岗位与需求）、文件与多模态附件沙箱核对（左侧「文件与附件」）、"
        "人工审批复核（左侧「审批中心」）、租户权限管理（左侧「权限管理」）。\n"
        "回复要求：\n"
        "1. 像 Gemini / ChatGPT 一样自然、简洁、直接回答用户问题，记住前文对话里用户提到的信息。\n"
        "2. 不要在正文里暴露内部系统术语（如意图标签、Trace、Day 编号、正则规则等），也不要输出多余的 Markdown 星号。\n"
        "3. 如果用户只是闲聊或打招呼，自然回应即可；如果不知道某项未接入的外部实时信息，坦诚说明。"
    )

    llm_messages = [
        {"role": "system", "content": system_prompt},
        *history,
        {"role": "user", "content": parsed["raw_text"]},
    ]

    try:
        async with AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=20.0,
            max_retries=1,
        ) as client:
            resp = await client.chat.completions.create(
                model=model,
                messages=llm_messages,
                temperature=0.5,
                max_tokens=512,
            )
        text = (resp.choices[0].message.content or "").strip()
        if text:
            usage = resp.usage.model_dump() if getattr(resp, "usage", None) else {}
            return text, {"source": "llm", "model": model, "usage": usage}
    except Exception as exc:
        logger.warning("chat_llm_fallback error=%s", type(exc).__name__)

    return build_chat_reply(parsed, history=history, user_context=user_context), {
        "source": "fallback",
        "model": model,
    }
