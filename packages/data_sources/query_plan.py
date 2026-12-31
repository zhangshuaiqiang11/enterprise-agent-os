"""Small Chinese grammar -> typed analytics plan -> parameterized PostgreSQL.

Only complete matches are accepted. In particular an unknown qualifier must never
silently disappear and turn a scoped question into a broader statistic.
"""
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from packages.security.policy import DEFAULT_FILE_CHAIN, effective_permissions

MAX_ROWS = 50


class Rejected(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


class Metric(StrEnum):
    COUNT = "quote_count"
    SUM = "quote_sum"
    AVG = "quote_avg"
    TOP = "quote_top"
    FILES = "file_count"
    TYPES = "file_types"


@dataclass(frozen=True)
class Plan:
    metric: Metric
    limit: int = MAX_ROWS
    above_cents: int | None = None


@dataclass(frozen=True)
class Query:
    sql: str
    columns: tuple[str, ...]
    scope: str
    params: dict


_COUNT = r"(?:一共|总共|共有|有)?(?:多少(?:条|个|份|张|笔)|几[条个份张笔]|数量|总数)"
_QUOTE = r"(?:我(?:能|可以|可)(?:查看|见)的?)?(?:已发布的?)?报价(?:单)?"


def parse(question: str) -> Plan:
    normalized = unicodedata.normalize("NFKC", question)
    if re.search(r"[0-9.]\s+[0-9.]", normalized):
        raise Rejected("ambiguous_number", "请不要在一个数字中间插入空格")
    q = re.sub(r"\s+", "", normalized).rstrip("?。")
    q = re.sub(r"^(?:请问|请帮我|帮我|请)?(?:查一下|查询|统计一下|统计)?", "", q)
    files = r"我的?(?:已发布的?)?文件"
    if re.fullmatch(files + "(?:" + _COUNT + "|有?多少)", q):
        return Plan(Metric.FILES)
    if re.fullmatch(files + r"按(?:文件)?类型(?:分组)?统计(?:数量)?", q):
        return Plan(Metric.TYPES)
    top = re.fullmatch(r"(?:金额|价格)最高的?前([1-9][0-9]{0,3})(?:条|份|笔|张)?" + _QUOTE, q)
    if top:
        limit = int(top[1])
        if limit > MAX_ROWS:
            raise Rejected("row_budget", "单次最多查询 50 条，请缩小排名范围")
        return Plan(Metric.TOP, limit=limit)
    if re.fullmatch(_QUOTE + r"有?多少", q):
        raise Rejected("ambiguous", "你想查报价数量、总金额还是平均金额？")
    match = re.fullmatch(
        r"(?:(?:金额)?(?:超过|大于)([0-9]{1,7}(?:\.[0-9]{1,2})?)元的)?" + _QUOTE
        + r"(?:的)?(?P<measure>总金额|金额合计|平均金额|平均价格|" + _COUNT + r")(?:是多少)?", q
    )
    if not match:
        raise Rejected("unsupported", "请明确查询已发布报价的数量、金额、排名，或我的文件数量、类型。暂不支持其他条件")
    metric = {"总金额": Metric.SUM, "金额合计": Metric.SUM,
              "平均金额": Metric.AVG, "平均价格": Metric.AVG}.get(match["measure"], Metric.COUNT)
    return Plan(metric, above_cents=int(Decimal(match[1]) * 100) if match[1] else None)


def compile_query(plan: Plan, snapshot: list[dict], user) -> Query:
    if not isinstance(plan.metric, Metric):
        raise Rejected("invalid_metric", "未知查询指标")
    if type(plan.limit) is not int or not 1 <= plan.limit <= MAX_ROWS:
        raise Rejected("row_budget", "查询行数超出预算")
    is_file = plan.metric in (Metric.FILES, Metric.TYPES)
    if plan.above_cents is not None and (
        is_file or type(plan.above_cents) is not int or not 0 <= plan.above_cents <= 999_999_999
    ):
        raise Rejected("invalid_filter", "金额筛选条件无效")
    if is_file:
        table, permission, chain = "asset_files", "file:read", DEFAULT_FILE_CHAIN
        required = {"tenant_id", "owner_id", "status"}
        if plan.metric == Metric.TYPES:
            required.add("media_kind")
    else:
        table, permission, chain = "quotes", "quote:read", ("customer-service", "pricing-agent")
        required = {"id", "tenant_id", "status"}
        if plan.metric != Metric.COUNT or plan.above_cents is not None:
            required.add("price_cents")
        if plan.metric == Metric.TOP:
            required.add("title")
    if permission not in effective_permissions(user.permissions, chain):
        raise Rejected("business_denied", "缺少对应的业务查询权限", 403)
    if not any(t["name"] == table and required <= {c["name"] for c in t["columns"]} for t in snapshot):
        raise Rejected("schema_changed", "目录缺少所需字段，请重新发现数据源结构", 409)

    params = {"tenant": user.tenant_id, "actor": user.user_id, "fetch": plan.limit + 1}
    group = ""
    if is_file:
        scope = "仅本人已发布的文件"
        projection, columns = "count(*)", ("文件数",)
        if plan.metric == Metric.TYPES:
            projection, columns = "f.media_kind, count(*)", ("文件类型", "文件数")
            group = " GROUP BY f.media_kind ORDER BY f.media_kind"
        source = ("iam.asset_files AS f WHERE f.tenant_id = :tenant "
                  "AND f.owner_id = :actor AND f.status = 'published'")
    else:
        scope = "仅当前租户中本人获逐条授权的已发布报价"
        projection, columns = {
            Metric.COUNT: ("count(*)", ("报价数",)),
            Metric.SUM: ("round(sum(q.price_cents) / 100.0, 2)", ("总金额（元）",)),
            Metric.AVG: ("round(avg(q.price_cents) / 100.0, 2)", ("平均金额（元）",)),
            Metric.TOP: ("q.title, round(q.price_cents / 100.0, 2)", ("报价名称", "金额（元）")),
        }[plan.metric]
        source = ("iam.quotes AS q WHERE q.tenant_id = :tenant AND q.status = 'published' "
                  "AND EXISTS (SELECT 1 FROM iam.quote_grants AS a WHERE a.quote_id = q.id "
                  "AND a.user_id = :actor AND a.action = 'quote:read')")
        if plan.above_cents is not None:
            params["above"] = plan.above_cents
            source += " AND q.price_cents > :above"
            scope += f"，金额大于 {Decimal(plan.above_cents) / 100:.2f} 元"
        if plan.metric == Metric.TOP:
            group = " ORDER BY q.price_cents DESC, q.id"
    sql = f"SELECT {projection} FROM {source}{group} LIMIT :fetch"
    return Query(sql, columns, scope, params)
