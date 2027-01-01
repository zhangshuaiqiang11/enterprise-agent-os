"""Select source passages for specific personnel questions without inventing facts."""

import re
from typing import Literal


PersonField = Literal["skills", "responsibilities"]

_SKILLS = re.compile(r"技术栈|技术能力|技术方面|专业技能|技能|(?:会|懂|掌握|擅长|熟悉|精通|用了?|使用)(?:过)?(?:哪[些种]|什么|啥)"
                     r"\s*(?:技术|工具|框架|语言|平台|中间件)|(?:哪些|什么|啥)(?:技术|工具|框架|语言)")
_DUTIES = re.compile(r"职责|分工|工作内容|(?:主要|具体)?(?:负责|承担|主导|牵头)(?:了|过)?(?:哪些|什么|啥)|主要做什么|担当什么")
_SECTIONS = {
    "skills": {"专业技能", "技术栈", "技术能力", "职业技能", "技术专长", "技能"},
    "responsibilities": {"工作内容", "主要工作", "岗位职责", "工作职责", "主要职责", "职责", "职责分工", "项目职责"},
}
_OTHER_SECTIONS = {"个人优势", "工作经历", "项目经历", "项目经验", "工作业绩", "项目背景", "项目成果",
                   "教育经历", "教育背景", "自我评价", "个人荣誉", "证书", "项目管理"}
_BULLET = re.compile(r"^\s*(?:[•●·▪*-]|\d+[.、)])\s*")
_DUTY_VERB = re.compile(r"^(?:[^，。；：]{1,28}(?:负责|主导|牵头|承担|推动|参与|担任)|负责|主导|牵头|承担|推动|参与|担任)")
_SKILL_CLAIM = re.compile(r"技术栈|专业技能|熟悉|擅长|精通|掌握|能够使用|开发框架|编程语言")
_PROFILE_FIELDS = re.compile(r"^(?:姓名|电话|手机|邮箱|求职意向|工作经验|工作年限|性别|年龄|出生|微信|所在城市)\s*[：:]")
_ROLE_LINE = re.compile(r"\s{2,}\S.{0,45}\s{2,}\d{4}[.年/-]\d{1,2}月?\s*[-–—至]")
_OVERVIEW = {
    "skills": re.compile(
        r"(?:的)?(?:主要)?(?:技术栈|技术能力|技术方面|专业技能|技能)(?:是什么|怎么样|有哪些|有什么|呢)?|"
        r"(?:会|懂|掌握|擅长|熟悉|精通|具备|用|使用|用了|有哪些)(?:了?|过)?(?:哪些|哪几种|什么|啥)?"
        r"(?:技术(?:栈|能力)?|专业技能|技能|工具|框架|语言|平台|中间件)"
    ),
    "responsibilities": re.compile(
        r"(?:的)?(?:主要|具体)?(?:工作内容|工作职责|岗位职责|职责|分工)(?:是什么|怎么样|有哪些|呢)?|"
        r"(?:负责|做|承担|主导|牵头)(?:了?|过)?(?:哪些|什么|啥)(?:工作|事|内容)?"
    ),
}


def person_field(text: str) -> PersonField | None:
    """Choose the aspect requested in the current utterance, if unambiguous."""
    skills = bool(_SKILLS.search(text))
    duties = bool(_DUTIES.search(text))
    if skills != duties:
        return "skills" if skills else "responsibilities"
    return None


def field_overview(question: str, subject: str, field: PersonField) -> bool:
    text = re.sub(r"\s+", "", question).strip("。？！?!")
    text = re.sub(r"^(?:请问|请|那|另外)?(?:" + re.escape(subject) + r"|他|她|这位(?:同事|工程师)?|这个人)?"
                  r"(?:还|主要|具体|都|分别)*", "", text, count=1)
    return bool(_OVERVIEW[field].fullmatch(text))


def _entries(text):
    """Preserve bullets and the wrapped lines from their own passage."""
    buffer = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        head = line.strip(":：")
        bullet = _BULLET.match(line)
        if head in _SECTIONS["skills"] | _SECTIONS["responsibilities"] | _OTHER_SECTIONS or _ROLE_LINE.search(raw_line):
            if buffer:
                yield buffer
                buffer = ""
            yield line
        elif bullet:
            if buffer:
                yield buffer
            buffer = line[bullet.end():]
        elif buffer and raw_line[:1].isspace() and not _PROFILE_FIELDS.match(line):
            buffer += " " + line
        else:
            if buffer:
                yield buffer
                buffer = ""
            yield line
    if buffer:
        yield buffer


def field_passages(rows: list[dict], field: PersonField) -> list[dict]:
    """Apply field scoping in source order before ranking the authorized passages."""
    selected = []
    fallback = []
    current_doc = None
    active_section = False
    headings = _SECTIONS[field]
    boundaries = _OTHER_SECTIONS | _SECTIONS["skills"] | _SECTIONS["responsibilities"]
    for row in sorted(rows, key=lambda item: (item["document_id"], item["index"])):
        if row["document_id"] != current_doc:
            current_doc = row["document_id"]
            active_section = False
        scoped = []
        alternatives = []
        for entry in _entries(row["text"]):
            heading = entry.strip(":：")
            if heading in boundaries or _ROLE_LINE.search(entry):
                active_section = heading in headings
                continue
            if _PROFILE_FIELDS.match(entry):
                continue
            entry = re.sub(r"[ \t]+", " ", entry).strip()
            if field == "skills":
                if active_section and re.search(r"[:：]", entry) and not entry.startswith("项目管理"):
                    scoped.append(entry)
                elif _SKILL_CLAIM.search(entry) and not entry.startswith("项目管理"):
                    alternatives.append(entry)
            elif _DUTY_VERB.match(entry):
                if active_section:
                    scoped.append(entry)
                else:
                    alternatives.append(entry)
        if scoped:
            selected.append({**row, "text": "\n".join(dict.fromkeys(scoped)), "context": None})
        if alternatives:
            fallback.append({**row, "text": "\n".join(dict.fromkeys(alternatives)), "context": None})

    # Prefer labelled sections for each document. Other documents may supply a
    # direct, attributable sentence even when they have no resume headings.
    structured = {row["document_id"] for row in selected}
    return selected + [row for row in fallback if row["document_id"] not in structured]
