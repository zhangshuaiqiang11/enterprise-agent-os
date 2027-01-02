"""Project quote analysis. The manifest supplies period membership; quote prices come from PostgreSQL."""
import asyncio
import hashlib
import json
import re
from decimal import Decimal
from datetime import datetime, timezone
from typing import TypedDict
from uuid import uuid4

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from packages.data_sources import query_service as sql
from packages.data_sources.models import QueryEvent
from packages.data_sources.query_plan import Rejected
from packages.database.session import SessionLocal
from packages.knowledge import service as rag
from packages.quote_analysis.evaluation import grade_report
from packages.quote_analysis.observation import measure_stage
from packages.sandbox.opensandbox_runtime import SandboxAttachment, run_attachment_audit
from packages.security.policy import effective_permissions
from packages.services.file_service import FileServiceError

MODE = "quote-analysis"
POLICY_QUERY = "摄影摄像报价复核阈值是多少元？"
RULE = re.compile(r"摄影摄像报价复核阈值\s*[：:]\s*(\d{1,7}(?:\.\d{1,2})?)\s*元(?![\d.])")
IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]{1,64}\Z")

QUOTE_SQL = """
SELECT q.id, q.price_cents
FROM iam.quotes q
WHERE q.tenant_id = :tenant AND q.id = ANY(:ids) AND q.status = 'published'
  AND EXISTS (SELECT 1 FROM iam.quote_grants g WHERE g.quote_id = q.id
              AND g.user_id = :actor AND g.action = 'quote:read')
ORDER BY q.id
LIMIT 50
"""


def manifest_ids(data, project, period):
    try:
        if len(data) > 8192:
            raise ValueError
        value = json.loads(data)
        ids = value["quote_ids"]
        if (set(value) != {"project_id", "period", "quote_ids"}
                or value["project_id"] != project or value["period"] != period
                or not isinstance(ids, list) or not 1 <= len(ids) <= 50
                or not all(isinstance(i, str) and IDENTIFIER.fullmatch(i) for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError
    except (ValueError, KeyError, UnicodeError, TypeError):
        raise FileServiceError("INVALID_MANIFEST", "报价清单格式、项目或月份不符", 422) from None
    return ids


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


async def quotes(user, source_id, ids, *, trace_id: str | None = None):
    """Revalidate catalog and published quote ACL. Persist an independent SQL audit."""
    failure = None
    metrics = {"metric": "project_quote_manifest"}
    trace = trace_id or uuid4().hex
    async with SessionLocal() as db:
        try:
            async with asyncio.timeout(5):
                await sql._source(db, user, source_id)
                if "quote:read" not in effective_permissions(user.permissions, ("customer-service", "pricing-agent")):
                    raise Rejected("business_denied", "缺少报价查看权限", 403)
                params = {"tenant": user.tenant_id, "actor": user.user_id, "ids": ids}
                async with sql.reader_engine.begin() as conn:
                    await sql.set_reader(conn)
                    plan = await conn.scalar(text("EXPLAIN (FORMAT JSON) " + QUOTE_SQL), params)
                    metrics["estimated_cost"] = plan[0]["Plan"]["Total Cost"]
                    if metrics["estimated_cost"] > sql.MAX_COST:
                        raise Rejected("cost_budget", "查询超出成本预算")
                    rows = [dict(r) for r in (await conn.execute(text(QUOTE_SQL), params)).mappings()]
                if len(rows) != len(ids):
                    raise Rejected("quote_scope_denied", "清单包含不可查看的报价", 403)
                metrics["rows"] = len(rows)
        except Rejected as exc:
            failure = FileServiceError(exc.code.upper(), "报价查询未通过", exc.status)
        except (SQLAlchemyError, TimeoutError, OSError) as exc:
            await db.rollback()
            timeout = isinstance(exc, TimeoutError) or getattr(getattr(exc, "orig", None), "sqlstate", None) in {"57014", "55P03"}
            failure = FileServiceError("QUOTE_SQL_TIMEOUT" if timeout else "QUOTE_SQL_UNAVAILABLE", "报价查询暂不可用", 503)
        db.add(QueryEvent(id=trace, tenant_id=user.tenant_id, actor_id=user.user_id, source_id=source_id,
                          outcome=failure.code if failure else "ok", metrics=metrics))
        try:
            async with asyncio.timeout(2):
                await db.execute(text("SET LOCAL lock_timeout = '300ms'"))
                await db.commit()
        except (SQLAlchemyError, TimeoutError, OSError):
            raise FileServiceError("QUOTE_AUDIT_UNAVAILABLE", "查询审计不可用", 503) from None
    if failure:
        raise failure
    return rows, trace


class Analysis(TypedDict, total=False):
    policy: dict
    rows: list
    sql_trace: str


async def prepare(user, config, ids, emit):
    async def policy_node(_state):
        async with measure_stage(emit, "rag") as observation:
            async with SessionLocal() as db:
                result = await rag.search(db, user, POLICY_QUERY, 10, config["project_id"],
                                          config["knowledge_source_id"], file_id=config["policy_file_id"])
            observation["trace_id"] = result["trace_id"]
            matches = [(c, m) for c in result["citations"] for m in RULE.finditer(c["text"])]
            # A retrieved passage supports this proposal. A human confirms policy applicability.
            if len({Decimal(match.group(1)) for _, match in matches}) != 1:
                raise FileServiceError("POLICY_INSUFFICIENT", "没有找到唯一明确的复核阈值", 422)
            hit, match = matches[0]
            amount = Decimal(match.group(1))
            return {"policy": {**{k: hit[k] for k in ("id", "file_id", "version", "sha256", "page")},
                               "threshold_cents": int(amount * 100), "excerpt": match.group(0),
                               "rag_trace": result["trace_id"]}}

    async def quote_node(_state):
        async with measure_stage(emit, "sql") as observation:
            trace = uuid4().hex
            try:
                rows, _ = await quotes(user, config["sql_source_id"], ids, trace_id=trace)
            except FileServiceError as exc:
                # The query audit is committed before a recorded query failure is raised.
                if exc.code != "QUOTE_AUDIT_UNAVAILABLE":
                    observation["trace_id"] = trace
                raise
            observation["trace_id"] = trace
            return {"rows": rows, "sql_trace": trace}

    graph = StateGraph(Analysis)
    graph.add_node("policy", policy_node)
    graph.add_node("quotes", quote_node)
    graph.add_edge(START, "policy")
    graph.add_edge("policy", "quotes")
    graph.add_edge("quotes", END)
    return await graph.compile().ainvoke({})


# This script is server owned. The staged JSON is parsed as data only.
ANALYSIS_CODE = """
import json
from pathlib import Path
entry = next(e for e in manifest if e["file_id"] == "internal-quote-input")
data = json.loads(Path(entry["path"]).read_text(encoding="utf-8"))
rows = data["rows"]
threshold = data["policy"]["threshold_cents"]
report["analysis"] = {
    "row_count": len(rows),
    "total_cents": sum(row["price_cents"] for row in rows),
    "review_quote_ids": [row["id"] for row in rows if row["price_cents"] > threshold],
}
"""


async def run(user, attachments, config, run_id, emit, tags):
    if len(attachments) != 1 or attachments[0].file_id != config["manifest_file_id"]:
        raise FileServiceError("INVALID_MANIFEST", "只允许冻结的报价清单附件", 422)
    ids = manifest_ids(attachments[0].data, config["project_id"], config["period"])
    prepared = await prepare(user, config, ids, emit)
    payload = canonical(prepared)
    internal = SandboxAttachment("internal-quote-input", 1, "quotes.json", "text", "text/plain",
                                 hashlib.sha256(payload).hexdigest(), payload)
    async with measure_stage(emit, "sandbox"):
        audited = await run_attachment_audit(
            [*attachments, internal], run_id, emit, tags=tags,
            defer_cleanup=True, postprocess=ANALYSIS_CODE,
            tenant_id=user.tenant_id, owner_id=user.user_id,
        )
    async with measure_stage(emit, "evaluation") as observation:
        evaluation = grade_report(prepared, ids, config["policy_file_id"], audited)
        observation["evaluation"] = evaluation.as_event()
        if not evaluation.passed:
            raise FileServiceError("REPORT_INVALID", "报告未通过完整性核验", 502)
    return {"file_count": 1, "total_shots": 0, "all_verified": True,
            "quote_analysis": {**prepared, **evaluation.expected, "project_id": config["project_id"],
                               "period": config["period"], "manifest_sha256": attachments[0].sha256,
                               "collected_at": datetime.now(timezone.utc).isoformat()}}
