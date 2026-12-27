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
        cleaned,
    )
    if comparison and ("分别" in cleaned or "对比" in cleaned):
        subjects = comparison[1].split("、")
        if len(subjects) > 3:
            return RetrievalPlan("clarify", [], "一次最多比较三个对象，请分开提问", 1)
        return RetrievalPlan("multi_hop", [name + " " + comparison[2] for name in subjects],
                             "逐个检索比较对象，保留同一组条件", 4, tuple(subjects))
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
    match = re.search(r"([一-鿿]{2}(?:编号|序号|抬头|税号|账号|工号|号码))(?:是|为|有|多少|[？?]|$)", query)
    return match[1] if match else None
