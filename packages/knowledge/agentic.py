"""Small, bounded Agentic RAG planner with inspectable routing decisions."""

import re
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class RetrievalPlan:
    route: str
    subqueries: list[str]
    reason: str
    max_steps: int
    subjects: tuple[str, ...] = ()


_MULTI_PART = re.compile(r"(?:，|；|;|\n|以及|并且|然后)")
_TABLE_HINTS = re.compile(
    r"(多少|金额|费率|比例|上限|下限|参数|规格|分辨率|帧率|像素|重量|表格|哪一列|哪一行|税率)"
)
_GRAPH_HINTS = re.compile(r"(关系|关联|依赖|替代|影响|引用|前后|流程|版本|为什么从|因为什么)")
_VAGUE = {"政策", "制度", "规定", "怎么操作", "流程", "参数", "帮我查一下", "有什么要求"}


def plan_query(query: str) -> RetrievalPlan:
    cleaned = " ".join(query.split())
    if cleaned.casefold() in _VAGUE:
        return RetrievalPlan("clarify", [], "问题范围过宽，需要补充领域或对象", 1)

    # Preserve compounds such as 同时处理请求数. Carry the shared predicate
    # into each lookup instead of splitting the predicate into separate searches.
    comparison = re.fullmatch(
        r"([^，。？、]{2,20}(?:、[^，。？、]{2,20}?)+?)(?:[两二三四五六七八九十0-9]+(?:个|家|款|种)(?:客户|产品|设备|公司|型号)|的)(.+)",
        re.sub(r"^(?:请问|请帮我查询|请查询|帮我查一下)\s*", "", cleaned),
    )
    if comparison and ("分别" in cleaned or "对比" in cleaned):
        subjects = comparison[1].split("、")
        if len(subjects) > 3:
            return RetrievalPlan("clarify", [], "一次最多比较三个对象，请分开提问", 1)
        return RetrievalPlan("multi_hop", [name + " " + comparison[2] for name in subjects],
                             "逐个检索比较对象，保留同一组条件", 4, tuple(subjects))
    questions = [part.strip() for part in re.split(r"[？?]+", cleaned) if part.strip()]
    # Follow-up clauses about the same article need the shared title and article number.
    shared_article = re.search(r"第[一二三四五六七八九十百零0-9]+条", cleaned)
    if cleaned.endswith(("？", "?")) and len(questions) > 1 and not shared_article:
        if len(questions) > 3:
            return RetrievalPlan("clarify", [], "一次最多处理三个子问题，请分开提问", 1)
        return RetrievalPlan("multi_hop", questions, "逐问检索并保留各自的条件", 4)
    # A comma often separates scope from a predicate, not two questions.
    if "，" in cleaned and not re.search(r"以及|并且|然后|[？?]|为什么|如何|什么|多少", cleaned.split("，")[0]):
        cleaned = re.sub(r"，(?!以及|并且|然后)", " ", cleaned)
    parts = [part.strip(" ：:？?。 ") for part in _MULTI_PART.split(cleaned) if part.strip(" ：:？?。 ")]
    if len(parts) > 3:
        return RetrievalPlan("clarify", [], "一次最多处理三个子问题，请分开提问", 1)
    if len(parts) > 1 and any(len(part) >= 4 for part in parts):
        return RetrievalPlan("multi_hop", parts[:3], "问题包含多个证据子目标", 4)
    if _TABLE_HINTS.search(cleaned):
        return RetrievalPlan("table", [cleaned], "问题需要数值、参数或表格证据", 2)
    if _GRAPH_HINTS.search(cleaned):
        return RetrievalPlan("graph", [cleaned], "问题涉及实体关系、版本或因果线索", 3)
    return RetrievalPlan("hybrid", [cleaned], "使用关键词与向量混合检索", 2)


def as_trace(plan: RetrievalPlan) -> dict:
    return asdict(plan)


def required_field(query: str) -> str | None:
    """Conservative guard for explicit identifiers and billing attributes."""
    match = re.search(r"([一-鿿]{0,2}(?:编号|序号|抬头|税号|账号|工号|号码))(?:是|为|有|多少|[？?]|$)", query)
    if not match:
        return None
    return match[1].split("的")[-1]


def field_span(query: str, field: str, text: str) -> str | None:
    """A named company and its attribute must share a sentence or table row."""
    subject = re.search(r"([一-鿿A-Za-z0-9]{1,16}公司)的?" + re.escape(field), query)
    name = re.sub(r"^(?:请问|请查询|查询|帮我查一下)", "", subject[1]) if subject else ""
    for span in re.split(r"[。！？；\n]" if "|" in text else r"[。！？；]", text):
        compact = "".join(span.split())
        if field in compact and (not name or name in compact):
            if name and "公司" in compact.split(name, 1)[1].split(field, 1)[0]:
                continue
            return span.strip()
    return None


def record_requirements(query: str) -> tuple[str, ...]:
    """Explicit record attributes require direct evidence, even for similar products."""
    terms = []
    for word in ("到账", "签收", "实付", "报销单号", "流水号", "序列号", "保修截止日"):
        if word in query:
            terms.append(word)
    for match in re.finditer(r"([一-鿿]{0,2}(?:补贴|津贴|补助))", query):
        terms.append(match[1].split("的")[-1])
    if "品牌" in query and re.search(r"哪个|什么|哪一?种|品牌是|品牌为", query):
        terms.append("品牌")
        device = re.search(r"存储卡|镜头|相机|麦克风|硬盘", query[query.index("品牌"):])
        if device:
            terms.append(device[0])
    return tuple(terms)


def record_span(required: tuple[str, ...], text: str) -> str | None:
    for line in re.split(r"[。！？；\n]" if "|" in text else r"[。！？；]", text):
        flat = "".join(line.split())
        if not all(term in flat for term in required):
            continue
        # A list of factors ("品牌、感光度…") does not report a brand value.
        if "品牌" in required and not re.search(r"品牌(?:是|为|[:：|])[^，、。|\s]+", flat):
            continue
        return line.strip()
    return None


def evidence_constraint(query: str) -> str | None:
    """Select the evidence required to support narrow, verifiable claims."""
    if (_FORMAT.search(query) and re.search(r"大尺寸|中尺寸", query)
            and re.search(r"优质|普通", query) and re.search(r"几张|张数|文件大小|多大", query)):
        return "image_quality_row"
    if re.search(r"多少\s*dB[？?。 ]*$", query, re.I):
        return "decibel_value"
    if _CATALOG_ITEM.search(query):
        return "catalog_line"
    if "端到端" in query and "实测" in query:
        return "end_to_end_measurement"
    if "正式" in query and "发布" in query and re.search(r"日期|哪天|何时", query):
        return "release_date"
    if "产品型号" in query and re.search(r"测试卡|存储卡", query):
        return "card_model"
    if "获批" in query and "折扣" in query:
        return "approved_discount"
    if re.search(r"实际.*(?:哪天|哪一天|何时|日期).*(?:交给|交付|提交|提供)", query):
        return "completed_delivery"
    if re.search(r"目录价|价格表", query) and _DAY.search(query):
        return "effective_price"
    if "实测" in query and "P95" in query.upper() and _LOAD.search(query) and _PARALLEL.search(query):
        return "measured_load"
    return None


_CATALOG_ITEM = re.compile(r"一(?:个|项|套)([^，。？、]{2,24}?)的(?:含税)?目录单价")
_FORMAT = re.compile(r"\b(?:JPEG|HEIF)\b", re.I | re.ASCII)
_DAY = re.compile(r"(\d{4})\s*[-年]\s*(\d{1,2})\s*[-月]\s*(\d{1,2})日?")
_LOAD = re.compile(r"输入(?:长度)?\s*(\d+)\s*tokens?", re.I)
_PARALLEL = re.compile(r"(?:同时处理|并发)\s*([一二三四五六七八九十]|\d+)\s*个?请求")


def _day(match):
    from datetime import date
    try:
        return date(*map(int, match.groups()))
    except ValueError:
        return None


def constraint_span(kind: str, query: str, text: str, filename: str = "") -> str | None:
    """Return a contiguous excerpt, never combine conditions from unrelated rows."""
    if kind == "catalog_line":
        item = _CATALOG_ITEM.search(query)
        if item:
            for line in text.splitlines():
                if item[1] in line and re.search(r"\|\s*\d+(?:\.\d+)?\s*\|", line):
                    return line.strip()
        return None
    if kind == "image_quality_row":
        fmt = _FORMAT.search(query)[0].upper()
        quality = "优" if "优质" in query else "普通"
        size = re.search(r"([大中小])尺寸", query)[1]
        header, in_format = None, False
        for line in re.finditer(r"[^\r\n]+", text):
            if "文件大小" in line[0] and "可拍摄张数" in line[0]:
                header, in_format = line.start(), False
            if _FORMAT.search(line[0]):
                in_format = _FORMAT.search(line[0])[0].upper() == fmt
            if (header is not None and in_format
                    and f"【{quality}】【{size}】" in line[0] and line[0].count("|") >= 2):
                return text[header:line.end()]
        return None
    if kind == "effective_price":
        day = _day(_DAY.search(query))
        period = re.search(r"适用期间[：:]\s*([^\n]+)", text)
        start = re.search(r"生效日期[：:]\s*([^\n]+)", text)
        end = re.search(r"截至\s*([^\n]+?)\s*有效", text)
        if period:
            bounds = [_day(m) for m in _DAY.finditer(period[1])]
        elif start and end:
            bounds = [_day(m) for line in (start[1], end[1]) for m in _DAY.finditer(line)]
        else:
            return None
        if day and len(bounds) == 2 and all(bounds) and bounds[0] <= day <= bounds[1]:
            if "目录价" in text and re.search(r"\|[^\n]+\|\s*\d+\s*\|", text):
                return text.strip()
        return None
    if kind == "measured_load":
        load, count = _LOAD.search(query)[1], _PARALLEL.search(query)[1]
        count = count if count.isdigit() else str("零一二三四五六七八九十".index(count))
        # Restrict to an explicitly documented configuration.
        output = re.search(r"输出\s*(\d+)\s*tokens?", query, re.I)
        if output and not re.search(r"输出\s*" + output[1] + r"\s*tokens?", text, re.I):
            return None
        for token in re.findall(r"(?<![a-z0-9])(?:Q\d+|FP\d+)(?![a-z0-9])", query, re.I):
            if not re.search(r"(?:使用|采用|配置为)\s*" + token + r"(?!\d)", text, re.I):
                return None
        header = None
        for match in re.finditer(r"[^\r\n]+", text):
            row = match[0]
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            if "P95" in row.upper() and "输入" in row and "请求" in row:
                header, start_at = cells, match.start()
                continue
            if header and len(cells) == len(header):
                fields = dict(zip(header, cells))
                if (any("输入" in k and v == load for k, v in fields.items())
                        and any("请求" in k and v == count for k, v in fields.items())
                        and any("P95" in k.upper() and re.fullmatch(r"\d+(?:\.\d+)?", v)
                                for k, v in fields.items())):
                    return text[start_at:match.end()]
        return None
    for line in re.split(r"[。！？；\n]", text):
        if re.search(r"待|尚未|未获|未批|未通过|计划|预计|拟于|未交|未提|如果|假如|未完成", line):
            continue
        if kind == "decibel_value" and re.search(r"[-+]?\d+(?:\.\d+)?\s*dB(?![A-Za-z])", line, re.I):
            return line.strip()
        if kind == "end_to_end_measurement" and re.search(r"端到端|完整应用|全链路", line):
            project = re.match(r"(?:请问|查询)?([一-鿿A-Za-z0-9]{2,12}?)项目", query)
            if project and project[1] not in filename and project[1] not in line:
                continue
            if re.search(r"实测|测得|记录为", line) and re.search(r"\d+(?:\.\d+)?\s*(?:ms|秒|毫秒)", line):
                return line.strip()
        if kind == "release_date" and re.search(r"正式发布|正式对外发布|正式上线", line):
            version = re.findall(r"(?<![.\d])\d+(?:\.\d+)+(?![.\d])", query)
            if _DAY.search(line) and (not version or version[-1] in line):
                return line.strip()
        if kind == "card_model" and re.search(r"存储卡|测试卡", line) and re.search(r"型号[:：为是]\s*[A-Za-z0-9]", line):
            return line.strip()
        if kind == "approved_discount" and re.search(r"获批|审批通过|已批准", line) and re.search(r"\d+%", line):
            return line.strip()
        if kind == "completed_delivery" and _DAY.search(line) and _day(_DAY.search(line)) and re.search(r"已(?:于.*)?(?:交付|提供|提交|交给)|完成交付|实际交付", line):
            return line.strip()
    return None
