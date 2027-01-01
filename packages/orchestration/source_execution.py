"""Execute an explicit source decision without cross-source data egress."""

import asyncio

from fastapi import HTTPException
from sqlalchemy import select

from packages.orchestration.chat_progress import progress_step


def _plain(value):
    return str(value).replace("\n", " ").translate(str.maketrans("[]<>\\`*#_|", "［］＜＞＼｀＊＃＿｜"))


async def read_database(user, question):
    from packages.data_sources.models import DataSource
    from packages.data_sources.query_plan import Rejected, parse
    from packages.data_sources.query_service import ask
    from packages.data_sources.service import authorized_source_ids
    from packages.database.session import SessionLocal
    from packages.governance.asset_runtime import fresh

    meta = {"source": "governed", "outcome": "stopped"}
    try:
        parse(question)
    except Rejected as exc:
        message = str(exc)
        if exc.code == "unsupported":
            message = "当前结构化数据库入口只接入已授权的报价及文件统计，人员和项目资料尚未接入此查询口径。"
        return message, {**meta, "error_code": exc.code}
    current = await fresh(user)
    async with SessionLocal() as db:
        with progress_step("auth.resource", "确认授权的结构化数据源") as step:
            authorized = await authorized_source_ids(db, current, kind="postgresql")
            ids = (await db.scalars(select(DataSource.id).where(
                DataSource.tenant_id == current.tenant_id, DataSource.connection_ref == "platform",
                DataSource.id.in_(authorized),
            ))).all()
            if len(ids) != 1:
                step["status"] = "waiting"
                return "当前账号没有可用于这项统计的已授权、就绪的数据源。", {
                    **meta, "error_code": "DATABASE_SOURCE_UNAVAILABLE"}
        with progress_step("database", "执行授权数据库的只读查询") as step:
            try:
                result = await ask(db, current, ids[0], question)
            except HTTPException as exc:
                step["status"] = "denied" if exc.status_code in {401, 403, 404} else "failed"
                return str(exc.detail), {**meta, "error_code": f"DATABASE_HTTP_{exc.status_code}"}

    rows = result["rows"]
    columns = result["columns"]
    lines = [f"查询范围：{_plain(result['scope'])}"]
    if rows:
        lines.extend("- " + " · ".join(f"{_plain(col)} {_plain(value) if value is not None else '无'}"
                                      for col, value in zip(columns, row, strict=True)) for row in rows)
    else:
        lines.append("查询已完成，范围内没有匹配的数据。")
    if result["truncated"]:
        lines.append("已达到单次返回行数上限。")
    lines.append(f"审计编号 {result['trace_id']}")
    return "\n".join(lines), {"source": "governed", "outcome": "completed", "result_count": len(rows),
                             "database_trace_id": result["trace_id"], "live_result_only": True}


def _draft(topic, evidence, public_evidence):
    title = f"{topic}试点建议" if topic else "试点建议"
    basis = "把已查到的制度条款逐条映射到试点流程。" if evidence else "先由业务负责人确认现行制度和执行范围。"
    design = {
        "报销自动化": "先试点票据和申请单核对，缺件与例外由经办人复核。记录处理时长、退单率和人工复核量。",
        "采购与对账自动化": "先试点订单、收货与发票匹配。金额或供应商不一致时转人工，记录差异发现率和处理时长。",
        "软件研发提效": "先选一条可回滚的代码评审或测试生成流程，记录人工复核量、返工率和交付时间。",
        "企业知识管理": "先选一类高频资料做检索试点，记录引用准确率、无证据拒答率和人工接手量。",
        "智能客服": "先选一类高频问答，保留工单转人工路径，记录引用准确率、升级率和处理时间。",
        "合同审核自动化": "先试点条款提取和标注，例外条款交法务复核，记录误报和漏报。",
        "员工入职与培训": "先试点资料校验与问答，业务权限仍由负责人审批，记录缺件识别率和完成时长。",
    }.get(topic, "先选一个边界清楚的流程，用已核实的样本记录处理时间、错误率和人工复核量。")
    use_public = "把公开案例作为对照，单独验证哪些做法适用于本企业。" if public_evidence else "公开经验与预期收益待验证。"
    return f"### {title}（待业务确认）\n1. {basis}\n2. {design}\n3. {use_public} 试点达标后，再决定是否扩大范围。"


async def execute_source_plan(user, question, selected, *, time_zone=None):
    if selected["action"] == "database":
        return await read_database(user, question)
    if selected["action"] == "scope_required":
        return ("可以查授权数据库。请补充要查的对象，例如「只查数据库，统计我可见的报价总金额」。",
                {"source": "governed", "need_scope": True})

    from apps.admin_api.routers.studio import answer_public_search_chat
    from packages.orchestration.internal_knowledge import lookup

    async def internal():
        with progress_step("knowledge", "查询企业内部证据") as step:
            try:
                answer, meta = await lookup(user, question, selected.get("subject"))
            except HTTPException as exc:
                step["status"] = "failed"
                return "内部证据当前无法访问或权限已变化。", {"outcome": "stopped", "error_code": f"KNOWLEDGE_HTTP_{exc.status_code}"}
            step["status"] = {"partial": "partial", "stopped": "failed"}.get(meta.get("outcome"), "completed")
            return answer, meta

    async def external():
        if not selected.get("public_query"):
            return "还缺少可以公开检索的行业主题。", {"need_scope": True}
        with progress_step("search.public", "查询独立的公开行业资料") as step:
            answer, meta = await answer_public_search_chat({
                "slots": {"tool": "public_web_search", "query": selected["public_query"]},
                "time_zone": time_zone,
            }, user)
            if meta.get("allowed") is False:
                step["status"] = "denied"
            elif meta.get("outcome") == "stopped":
                step["status"] = "failed"
            return answer, meta

    mixed = selected["action"] == "mixed"
    if mixed:
        (inside, kb), (outside, web) = await asyncio.gather(internal(), external())
    else:
        inside, kb = await internal()
        outside, web = "", {}

    refs = list(kb.get("governance_refs", []))
    has_web = bool(mixed and web.get("allowed") and not web.get("need_scope")
                   and web.get("outcome") != "stopped" and web.get("result_count", 1) != 0)
    if has_web:
        refs.append({"kind": "public", "id": "public_web_search"})
    if refs:
        # Verify again after both branches complete. Neither branch can use the other's output.
        from packages.database.session import SessionLocal
        from packages.governance.asset_runtime import check_refs, fresh
        with progress_step("auth.resource", "复核本轮证据的访问权限"):
            current = await fresh(user)
            async with SessionLocal() as db:
                await check_refs(db, current, refs)

    blocks = [f"### 企业内部资料\n{inside}"]
    if mixed:
        blocks.append(f"### 公开资料\n{outside}")
    if not mixed or selected.get("draft"):
        blocks.append(_draft(selected.get("topic"), bool(kb.get("result_count")), has_web))
    complete = kb.get("outcome") == "completed" and (not mixed or has_web)
    source_results = {"knowledge": {"status": kb.get("lookup_state", kb.get("outcome")),
                                    "hits": kb.get("result_count", 0), "error_code": kb.get("error_code")}}
    if mixed:
        web_status = "unavailable"
        if has_web:
            web_status = "completed"
        elif web.get("allowed") is False:
            web_status = "denied"
        elif web.get("need_scope"):
            web_status = "scope_required"
        elif web.get("result_count") == 0:
            web_status = "no_evidence"
        source_results["public"] = {"status": web_status, "error_code": web.get("error_code")}
    return "\n\n".join(blocks), {"source": "governed", "outcome": "completed" if complete else "partial",
                                  "governance_refs": refs, "rag": kb.get("rag"),
                                  "source_results": source_results}
