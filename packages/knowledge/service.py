"""Only published versions visible through both the catalog and file ACL enter ranking."""

import asyncio
import hashlib
import json
import math
from datetime import UTC, datetime
import re
import time
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.data_sources.service import authorized_source_ids
from packages.database.models import AssetFile, AssetFileGrant, AssetFileVersion
from packages.knowledge import agentic, graph, retrieval
from packages.knowledge.models import (
    KnowledgeChunk as Chunk,
    KnowledgeEvaluationCase,
    KnowledgeEvaluationRun,
    KnowledgeTrace,
    KnowledgeReview,
)
from packages.security.policy import effective_permissions
from packages.services.file_service import (
    DEFAULT_FILE_CHAIN,
    FileService,
    FileServiceError,
    _has_admin_override,
)
from packages.services.user_service import Principal
from packages.storage.object_store import ObjectStore

MAX_CANDIDATES = 4096


async def _sources(db, user):
    if "file:read" not in effective_permissions(user.permissions, DEFAULT_FILE_CHAIN):
        raise HTTPException(403, "知识库需要 Agent 调用和文件读取权限")
    return await authorized_source_ids(db, user, kind="minio")


def _prepare(handle):
    try:
        data = bytearray()
        for part in handle.chunks:
            data.extend(part)
            if len(data) > handle.version.size_bytes:
                break
    except Exception as exc:
        raise HTTPException(502, "无法读取源文件，请检查对象存储") from exc
    if (
        len(data) != handle.version.size_bytes
        or hashlib.sha256(data).hexdigest() != handle.version.sha256
    ):
        raise HTTPException(409, "文件内容与登记的版本不一致，索引未更新")
    try:
        chunks = retrieval.parse_rich_document(bytes(data), handle.version.mime_type)
        vectors = retrieval.embed_many([chunk.text for chunk in chunks])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return list(zip(chunks, vectors, strict=True))


async def index_file(
    db: AsyncSession, user: Principal, store: ObjectStore, source_id: str, file_id: str
):
    if source_id not in await _sources(db, user):
        raise HTTPException(404, "数据源不可用或未授权")
    try:
        handle = await FileService(db, store).open_download(user, file_id, require_published=True)
    except FileServiceError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    if not _has_admin_override(user) and (
        handle.file.owner_id != user.user_id or "file:write" not in user.permissions
    ):
        raise HTTPException(403, "仅具备写权限的所有者或文件管理员可建立索引")
    if handle.file.media_kind not in {"text", "document"}:
        raise HTTPException(415, "知识库只支持文本和可提取文字的 PDF")
    version, sha = handle.version.version, handle.version.sha256
    pairs = await asyncio.to_thread(_prepare, handle)

    # Serialize with new uploads/reindex and re-read the version after expensive processing.
    current = await db.scalar(
        select(AssetFile.current_version)
        .where(
            AssetFile.id == file_id,
            AssetFile.tenant_id == user.tenant_id,
            AssetFile.status == "published",
        )
        .with_for_update()
    )
    if current != version or source_id not in await _sources(db, user):
        raise HTTPException(409, "文件版本或数据源授权已变化，请刷新")
    await db.execute(
        delete(Chunk).where(
            Chunk.tenant_id == user.tenant_id,
            Chunk.source_id == source_id,
            Chunk.file_id == file_id,
        )
    )
    model = retrieval.EMBEDDING_MODEL
    ids = {}
    for span, _vector in pairs:
        key = (
            f"{source_id}/{file_id}/{version}/{sha}/{span.page}/{span.index}/{span.start}/{span.end}/{span.element_type}/{span.text}"
        )
        ids[span.index] = hashlib.sha256(key.encode()).hexdigest()
    graph_rows = []
    for span, vector in pairs:
        chunk_id = ids[span.index]
        parent_id = ids.get(span.parent_index) if span.parent_index is not None else None
        db.add(
            Chunk(
                id=chunk_id,
                tenant_id=user.tenant_id,
                source_id=source_id,
                file_id=file_id,
                version=version,
                sha256=sha,
                page=span.page,
                start=span.start,
                end=span.end,
                position=span.index,
                parent_chunk_id=parent_id,
                element_type=span.element_type,
                metadata_json=span.metadata,
                text=span.text,
                embedding=vector,
                model=model,
            )
        )
        graph_rows.append(
            {
                "id": chunk_id,
                "page": span.page,
                "position": span.index,
                "element_type": span.element_type,
                "parent_id": parent_id,
                "text": span.text,
            }
        )
    await db.commit()
    try:
        graph_status = await asyncio.to_thread(
            graph.upsert_chunks,
            tenant_id=user.tenant_id,
            source_id=source_id,
            file_id=file_id,
            version=version,
            sha256=sha,
            rows=graph_rows,
        )
    except Exception as exc:
        graph_status = {"status": "failed", "error_code": type(exc).__name__}
    return {
        "file_id": file_id,
        "version": version,
        "sha256": sha,
        "chunks": len(pairs),
        "model": model,
        "graph": graph_status,
    }


async def _visible(db, user):
    sources = await _sources(db, user)
    stmt = (
        select(
            Chunk.id,
            Chunk.source_id,
            Chunk.file_id,
            Chunk.version,
            Chunk.sha256,
            Chunk.page,
            Chunk.start,
            Chunk.end,
            Chunk.position,
            Chunk.parent_chunk_id,
            Chunk.element_type,
            Chunk.metadata_json,
            Chunk.text,
            Chunk.model,
            AssetFile.filename,
            AssetFile.project_id,
        )
        .join(AssetFile, AssetFile.id == Chunk.file_id)
        .join(
            AssetFileVersion,
            (AssetFileVersion.file_id == Chunk.file_id)
            & (AssetFileVersion.version == Chunk.version),
        )
        .where(
            Chunk.tenant_id == user.tenant_id,
            Chunk.source_id.in_(sources),
            AssetFile.tenant_id == user.tenant_id,
            AssetFile.status == "published",
            AssetFile.current_version == Chunk.version,
            AssetFileVersion.tenant_id == user.tenant_id,
            AssetFileVersion.sha256 == Chunk.sha256,
        )
    )
    if not _has_admin_override(user):
        grants = select(AssetFileGrant.file_id).where(
            AssetFileGrant.user_id == user.user_id,
            AssetFileGrant.action == "file:read",
        )
        stmt = stmt.where(or_(AssetFile.owner_id == user.user_id, Chunk.file_id.in_(grants)))
    return stmt


async def evidence(db: AsyncSession, user: Principal, chunk_id: str):
    stmt = (await _visible(db, user)).where(Chunk.id == chunk_id)
    row = (await db.execute(stmt)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "引用已过期或无权访问")
    return dict(row)


def _answer(query, hits):
    """Extractive generation. Every sentence is a verbatim span with an evidence ID."""
    if not hits:
        return "当前可访问的资料中没有足够证据。"
    if all(hit.get("filename_match") for hit in hits):
        return "找到当前可访问且已索引的文件：\n" + "\n".join(
            f"{hit['filename']} [{i}]" for i, hit in enumerate(hits, 1)
        )
    # A matching document is not proof of a requested contact field. For a
    # uniquely named business record, require a contact value and that record
    # in the same authorized evidence chunk; otherwise abstain.
    identifiers = re.findall(r"(?i)(?<![a-z0-9_-])[a-z]{2,}-[a-z0-9]+(?:-[a-z0-9]+)*(?![a-z0-9_-])", query)
    if identifiers and re.search(r"联系电话|手机号码|联系方式|邮箱地址", query):
        contacts = []
        for i, hit in enumerate(hits, 1):
            text = str(hit.get("text") or "")
            if not all(re.search(r"(?<![a-z0-9_-])" + re.escape(key) + r"(?![a-z0-9_-])", text, re.I) for key in identifiers):
                continue
            for sentence in re.split(r"(?<=[。！？!?])|\n", text):
                if re.search(r"联系电话|手机号码|联系方式|邮箱地址|电话|邮箱", sentence) and re.search(
                    r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)\+?\d[\d ()-]{6,}\d(?!\d)", sentence
                ):
                    contacts.append(f"{sentence.strip()[:600]} [{i}]")
        return "\n".join(contacts) if contacts else "当前可访问的资料中没有该记录的明确联系方式。"
    terms = retrieval.terms_for_answer(query)
    lines = []
    current = _current_request(query)
    answered_subqueries = {
        part for hit in hits if current and _section_adjustment(hit, query) > 0
        for part in hit.get("matched_subqueries", [])
    }
    numbers = set(re.findall(r"\d+(?:\.\d+)?%", query))
    for i, hit in enumerate(hits, 1):
        subqueries = hit.get("matched_subqueries", [])
        if hit.get("record_span"):
            lines.append(f"{hit['record_span']} [{i}]")
            continue
        if current and hit.get("element_type") == "section":
            # Keep independent current sections even if they share a subquery.
            if (_section_adjustment(hit, query) < 0 and subqueries
                    and all(part in answered_subqueries for part in subqueries)):
                continue
            lines.append(f"{hit['text'].strip()} [{i}]")
            continue
        if current and subqueries and all(part in answered_subqueries for part in subqueries):
            if re.search(r"旧试点|已完成的试点|历史方案|待确认的最新|未确认的最新", hit["text"]) or any(
                _section_adjustment(s, query) > 0 and s.get("file_id") == hit.get("file_id")
                and (s["text"].strip() in hit["text"] or hit["text"].strip() in s["text"])
                for s in hits
            ):
                continue
        # Newlines in PDF prose are often soft wraps. Keep the condition and
        # its conclusion together, preserving the original page span.
        separator = r"(?<=[。！？!?])|\n" if "|" in hit["text"] else r"(?<=[。！？!?])|\n\s*\n"
        sentences = [s.strip() for s in re.split(separator, hit["text"]) if s.strip()]
        matches = [len(terms & retrieval.terms_for_answer(s)) if not s.startswith("#") else 0
                   for s in sentences]
        if "|" in hit["text"]:
            # Preserve the row that matches a named operation or an explicit rate.
            rate = re.search(r"\d+(?:\.\d+)?\s*帧/秒", query)
            row_key = "".join(rate[0].split()) if rate else None
            for n, line in enumerate(sentences):
                if "|" in line and ((row_key and row_key in "".join(line.split()))
                                    or ("联合审批" in query and "联合审批" in line)):
                    matches[n] += len(terms) + 1
        if numbers and "|" in hit["text"]:
            for n, line in enumerate(sentences):
                if "|" in line and numbers <= set(re.findall(r"\d+(?:\.\d+)?%", line)):
                    matches[n] += len(terms) + 1
        best = max(matches, default=0)
        # For a semantic-only hit or a tie preserve the surrounding context.
        sentence = (
            sentences[matches.index(best)]
            if best and matches.count(best) == 1
            else hit["text"].strip()
        )
        if best and matches.count(best) == 1 and "|" not in hit["text"]:
            pos = matches.index(best)
            if pos + 1 < len(sentences):
                following = sentences[pos + 1]
                if (following.startswith(("例如", "比如")) or
                        (len(following) <= 90 and terms & retrieval.terms_for_answer(following)
                         and not re.match(r"第.{1,6}[章条]", following))):
                    start = hit["text"].index(sentence)
                    end = hit["text"].index(following, start + len(sentence)) + len(following)
                    sentence = hit["text"][start:end]
        lines.append(f"{sentence[:600]}{'…' if len(sentence) > 600 else ''} [{i}]")
    return "\n".join(lines)


def _current_request(query: str) -> bool:
    """Only bias toward current sections for explicitly current-only requests."""
    return bool(re.search(r"最新|现行|当前|目前|现阶段", query)) and not bool(
        re.search(r"历史|旧版|之前|此前|原先|试点|对比|比较", query)
    )


def _section_adjustment(hit: dict, query: str) -> float:
    if hit.get("element_type") != "section" or not _current_request(query):
        return 0.0
    metadata = hit.get("metadata_json") or {}
    if metadata.get("level", 2) < 2:
        return 0.0
    title = metadata.get("section_title") or hit.get("text", "").partition("\n")[0]
    if re.search(r"待确认|尚未确认|未确认|作废|草案|历史|旧版|已完成|试点", title):
        return -0.15
    if re.search(r"新增|最新|现行|当前|现有|确认", title):
        return 0.20
    return 0.0


def _merge_hit(target: dict, hit: dict, subquery: str):
    current = target.setdefault(hit["id"], dict(hit, matched_subqueries=[], graph_score=0.0))
    if subquery not in current["matched_subqueries"]:
        current["matched_subqueries"].append(subquery)
    if hit["score"] > current["score"]:
        current.update(hit)


def _citation_summary(hit: dict) -> dict:
    return {
        "id": hit["id"],
        "file_id": hit["file_id"],
        "version": hit["version"],
        "page": hit["page"],
        "position": hit["position"],
        "score": hit.get("score", 0.0),
        **{key: hit.get(key) for key in ("lexical_score", "vector_score", "fusion_score", "graph_score", "matched_subqueries")},
    }


async def search(
    db: AsyncSession,
    user: Principal,
    query: str,
    top_k: int,
    project_id: str | None,
    source_id: str | None,
    *, variant: str = "agentic", file_id: str | None = None,
):
    started = time.perf_counter()
    await _sources(db, user)
    plan = (agentic.RetrievalPlan("hybrid", [query], "固定混合检索基线", 1)
            if variant == "hybrid" else agentic.plan_query(query))
    graph_calls = graph_matches = 0
    graph_ms = 0.0
    field = agentic.required_field(query)
    field_missing = False
    records = agentic.record_requirements(query)
    constraint = agentic.evidence_constraint(query)
    insufficient = False
    plan_ms = round((time.perf_counter() - started) * 1000, 2)
    retrieval_started = time.perf_counter()
    graph_status = "not_requested"
    rows: list[dict] = []
    merged: dict[str, dict] = {}
    if plan.route != "clarify":
        stmt = (await _visible(db, user)).where(Chunk.element_type != "parent").add_columns(Chunk.embedding)
        if not _current_request(query):
            stmt = stmt.where(Chunk.element_type != "section")
        if file_id:
            stmt = stmt.where(Chunk.file_id == file_id)
        if project_id:
            stmt = stmt.where(AssetFile.project_id == project_id)
        if source_id:
            stmt = stmt.where(Chunk.source_id == source_id)
        stmt = stmt.order_by(AssetFile.filename, Chunk.position, Chunk.file_id).limit(MAX_CANDIDATES + 1)
        rows = [dict(row) for row in (await db.execute(stmt)).mappings()]
        if len(rows) > MAX_CANDIDATES:
            raise HTTPException(413, "检索范围超过 4096 个切片，请按项目缩小范围")
        if any(row["model"] != retrieval.EMBEDDING_MODEL for row in rows):
            raise HTTPException(409, "向量模型已更换，请先用当前模型重新建立索引")

        wants_graph = variant == "agentic" and plan.route in {"graph", "multi_hop"}
        graph_status = "disabled" if wants_graph and not graph.configured() else (
            "skipped" if not wants_graph else "no_candidates"
        )
        for pos, subquery in enumerate(plan.subqueries[:3]):
            candidates = rows
            if plan.subjects:
                subject = plan.subjects[pos].casefold()
                candidates = [r for r in rows
                              if subject in r["filename"].casefold() or subject in r["text"].casefold()]
            try:
                local_hits = await asyncio.to_thread(
                    retrieval.rank,
                    subquery,
                    candidates,
                    top_k=max(top_k, 30 if constraint or _current_request(query) else 8),
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            for hit in local_hits:
                hit["score"] = round(max(0, min(1, hit["score"] + _section_adjustment(hit, query))), 6)
                _merge_hit(merged, hit, subquery)

        # One graph expansion per query, even when the route has three subgoals.
        if wants_graph and graph.configured() and rows:
            graph_calls += 1
            graph_start = time.perf_counter()
            try:
                graph_ids = await asyncio.to_thread(
                    graph.retrieve_ids, user.tenant_id, query, allowed_ids=[r["id"] for r in rows]
                )
                # A graph-only subset has different BM25 statistics. Never compare
                # those scores to scores from the complete authorized corpus.
                supports = {cid: 1 / pos for pos, cid in enumerate(graph_ids, 1) if cid in merged}
                graph_matches = len(supports)
                graph_status = "ready" if supports else "no_match"
                for cid, support in supports.items():
                    hit = merged[cid]
                    hit["graph_score"] = round(support, 6)
                    hit["score"] = round(min(1.0, hit["score"] + 0.06 * support), 6)
            except Exception as exc:
                graph_status = f"failed:{type(exc).__name__}"
            finally:
                graph_ms = round((time.perf_counter() - graph_start) * 1000, 2)

    retrieval_ms = round((time.perf_counter() - retrieval_started) * 1000, 2)
    if plan.route == "clarify":
        answer = plan.reason + "。请补充具体制度、文件或设备型号。"
        hits = []
    else:
        ranked = list(merged.values())
        # Alias lookups can require a catalog header and a separate mapping.
        catalog_lookup = (field and field.endswith("编号") and not records and "公司" not in query
                          and (field in {"配置编号", "组件编号"} or re.search(r"关联|对应|别名|简称", query)))
        if catalog_lookup:
            exact = [h for h in ranked if field in "".join(h["text"].split())]
            field_missing = not exact
            ranked = ranked if exact else []
        elif field or records:
            supported = []
            for hit in ranked:
                span = (agentic.field_span(query, field, hit["text"]) if field else hit["text"])
                if span and records:
                    span = agentic.record_span(records, span)
                if span:
                    supported.append(dict(hit, record_span=span))
            ranked = supported
            field_missing = bool(field and not ranked)
            insufficient = bool(records and not ranked)
        if constraint:
            ranked = [dict(hit, record_span=span) for hit in ranked
                      if (span := agentic.constraint_span(constraint, query, hit["text"], hit["filename"]))]
            insufficient = not ranked
        if plan.route == "table":
            for hit in ranked:
                if hit.get("element_type") == "table":
                    hit["score"] = round(min(1.0, hit["score"] + 0.05), 6)
        ranked.sort(key=lambda hit: hit["score"], reverse=True)
        # Reserve one result per subgoal before filling the remaining ranks.
        chosen = {}
        if catalog_lookup and ranked:
            first = next(h for h in ranked if field in "".join(h["text"].split()))
            chosen[first["id"]] = first
        if plan.route == "multi_hop":
            for i, part in enumerate(plan.subqueries):
                matching = [h for h in ranked if part in h["matched_subqueries"]]
                if plan.subjects:
                    matching.sort(key=lambda h: plan.subjects[i].casefold() not in h["filename"].casefold())
                match = next(iter(matching), None)
                if match:
                    chosen[match["id"]] = match
        chosen.update((h["id"], h) for h in ranked)
        hits = list(chosen.values())[:top_k]
        if hits:
            # The authoritative PostgreSQL/file ACL check closes the graph and generation race.
            check = (await _visible(db, user)).where(Chunk.id.in_([hit["id"] for hit in hits]))
            allowed = set(await db.scalars(check))
            hits = [hit for hit in hits if hit["id"] in allowed]
        if field and not any(field in "".join(h["text"].split()) for h in hits):
            hits, field_missing = [], True
        answer = _answer(query, hits)
        if hits and plan.route == "multi_hop":
            for part in plan.subqueries:
                if not any(part in hit["matched_subqueries"] for hit in hits):
                    answer += f"\n「{part}」缺少独立证据。"

    total_ms = round((time.perf_counter() - started) * 1000, 2)
    metrics = {
        "plan_ms": plan_ms,
        "retrieval_ms": retrieval_ms,
        "total_ms": total_ms,
        "candidate_count": len(rows),
        "citation_count": len(hits),
        "agent_steps": 0 if plan.route == "clarify" else len(plan.subqueries) + graph_calls,
        "graph_status": graph_status,
        "graph_calls": graph_calls,
        "graph_matches": graph_matches,
        "graph_ms": graph_ms,
        "stop_reason": ("clarify" if plan.route == "clarify" else
                        "insufficient_support" if insufficient else
                        "missing_field" if field_missing else "evidence" if hits else "no_evidence"),
        "required_field": field,
        "required_record_terms": list(records),
        "evidence_constraint": constraint,
        "variant": variant,
        "model": retrieval.EMBEDDING_MODEL,
    }
    trace_id = uuid4().hex
    db.add(
        KnowledgeTrace(
            id=trace_id,
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            query=query,
            route=plan.route,
            plan=agentic.as_trace(plan),
            answer=answer,
            citations=[_citation_summary(hit) for hit in hits],
            metrics=metrics,
        )
    )
    await db.commit()
    return {
        "answer": answer,
        "citations": hits,
        "model": retrieval.EMBEDDING_MODEL,
        "mode": f"agentic-{plan.route}",
        "route": plan.route,
        "plan": agentic.as_trace(plan),
        "metrics": metrics,
        "trace_id": trace_id,
    }


async def list_traces(db: AsyncSession, user: Principal, *, limit: int = 50, trace_id: str | None = None) -> list[dict]:
    await _sources(db, user)
    traces = list(
        await db.scalars(
            select(KnowledgeTrace)
            .where(KnowledgeTrace.tenant_id == user.tenant_id, KnowledgeTrace.user_id == user.user_id)
            .where(KnowledgeTrace.id == trace_id if trace_id else True)
            .order_by(KnowledgeTrace.created_at.desc())
            .limit(limit)
        )
    )
    citation_ids = {citation["id"] for trace in traces for citation in trace.citations}
    current_citations = {}
    if citation_ids:
        visible = (await _visible(db, user)).where(Chunk.id.in_(citation_ids))
        current_citations = {
            row["id"]: dict(row) for row in (await db.execute(visible)).mappings()
        }
    results = []
    for trace in traces:
        current_ids = {citation["id"] for citation in trace.citations}
        stale = bool(current_ids - set(current_citations))
        citations = []
        if not stale:
            for citation in trace.citations:
                live = current_citations[citation["id"]]
                citations.append(
                    {
                        **citation,
                        "filename": live["filename"],
                        "text": live["text"],
                        "start": live["start"],
                        "end": live["end"],
                        "element_type": live["element_type"],
                        "metadata": live["metadata_json"],
                    }
                )
        results.append(
            {
                "id": trace.id,
                "query": trace.query,
                "route": trace.route,
                "plan": trace.plan,
                "answer": "引用权限或文件版本已变化，历史答案已隐藏。" if stale else trace.answer,
                "citations": citations,
                "metrics": trace.metrics,
                "created_at": trace.created_at.isoformat() if trace.created_at else None,
            }
        )
    return results


async def add_evaluation_case(
    db: AsyncSession,
    user: Principal,
    *,
    round_no: int,
    query: str,
    expected_answer: str | None,
    expected_file_ids: list[str],
    must_abstain: bool,
) -> dict:
    await _sources(db, user)
    if must_abstain and (expected_file_ids or expected_answer):
        raise HTTPException(422, "不可回答题不能同时指定答案或金标文件")
    if not must_abstain and not expected_file_ids:
        raise HTTPException(422, "可回答题至少需要一个已索引的金标文件")
    versions = {}
    if expected_file_ids:
        stmt = (await _visible(db, user)).with_only_columns(
            Chunk.file_id, Chunk.version, Chunk.sha256
        ).where(Chunk.file_id.in_(expected_file_ids)).distinct()
        versions = {fid: [v, sha] for fid, v, sha in await db.execute(stmt)}
        if set(versions) != set(expected_file_ids):
            raise HTTPException(404, "金标文件不存在或当前账号无权读取")
    case = KnowledgeEvaluationCase(
        id=uuid4().hex,
        tenant_id=user.tenant_id,
        created_by=user.user_id,
        round_no=round_no,
        query=query,
        expected_answer=expected_answer,
        expected_file_ids=expected_file_ids,
        expected_versions=versions,
        must_abstain=must_abstain,
    )
    db.add(case)
    await db.commit()
    return _case_dict(case)


def _case_dict(case: KnowledgeEvaluationCase) -> dict:
    return {
        "id": case.id,
        "round_no": case.round_no,
        "query": case.query,
        "expected_answer": case.expected_answer,
        "expected_file_ids": case.expected_file_ids,
        "must_abstain": case.must_abstain,
        "review_label": case.review_label,
        "review_note": case.review_note,
        "created_at": case.created_at.isoformat() if case.created_at else None,
    }


async def _live_cases(db, user):
    stmt = (await _visible(db, user)).with_only_columns(
        Chunk.file_id, Chunk.version, Chunk.sha256
    ).distinct()
    visible = {fid: [v, sha] for fid, v, sha in await db.execute(stmt)}
    cases = await db.scalars(
        select(KnowledgeEvaluationCase)
        .where(
            KnowledgeEvaluationCase.tenant_id == user.tenant_id,
            KnowledgeEvaluationCase.created_by == user.user_id,
        )
        .order_by(KnowledgeEvaluationCase.created_at, KnowledgeEvaluationCase.id)
    )
    return {
        c.id: c for c in cases
        if all(fid in visible and c.expected_versions.get(fid) == visible[fid] for fid in c.expected_file_ids)
    }


async def list_evaluation_cases(db: AsyncSession, user: Principal, round_no: int) -> list[dict]:
    return [_case_dict(c) for c in (await _live_cases(db, user)).values() if c.round_no == round_no]


async def review_evaluation_case(
    db: AsyncSession, user: Principal, case_id: str, label: str, note: str | None,
    run_id: str | None = None,
) -> dict:
    case = (await _live_cases(db, user)).get(case_id)
    if not case:
        raise HTTPException(404, "评测样例不存在或无权修改")
    if run_id:
        from sqlalchemy.dialects.postgresql import insert

        run = await db.scalar(select(KnowledgeEvaluationRun).where(
            KnowledgeEvaluationRun.tenant_id == user.tenant_id,
            KnowledgeEvaluationRun.actor_id == user.user_id,
            KnowledgeEvaluationRun.id == run_id,
        ))
        item = next((i for i in run.report["cases"] if i["case_id"] == case_id), None) if run else None
        if not item or item["trace_id"] not in await _live_trace_ids(db, user, [item["trace_id"]]):
            raise HTTPException(404, "本次评估未包含该题或证据已失效")
        values = dict(label=label, note=note, reviewed_at=datetime.now(UTC))
        await db.execute(insert(KnowledgeReview).values(run_id=run_id, case_id=case_id, **values)
                         .on_conflict_do_update(index_elements=["run_id", "case_id"], set_=values))
        await db.commit()
        return {"case_id": case_id, "run_id": run_id, "review_label": label, "review_note": note}
    case.review_label, case.review_note = label, note
    case.reviewer_id, case.reviewed_at = user.user_id, datetime.now(UTC)
    await db.commit()
    return _case_dict(case)


async def _live_trace_ids(db, user, trace_ids):
    rows = (await db.execute(select(KnowledgeTrace.id, KnowledgeTrace.citations).where(
        KnowledgeTrace.user_id == user.user_id, KnowledgeTrace.tenant_id == user.tenant_id,
        KnowledgeTrace.id.in_(trace_ids)
    ))).all()
    refs = {tid: {ref["id"] for ref in citations} for tid, citations in rows}
    visible = set(await db.scalars((await _visible(db, user)).with_only_columns(Chunk.id)
                                   .where(Chunk.id.in_(set().union(*refs.values())))))
    return {tid for tid, ids in refs.items() if ids <= visible}


async def _corpus_version(db, user):
    stmt = (await _visible(db, user)).with_only_columns(Chunk.id).order_by(Chunk.id).limit(MAX_CANDIDATES + 1)
    ids = list(await db.scalars(stmt))
    if len(ids) > MAX_CANDIDATES:
        raise HTTPException(413, "评估范围超过 4096 个切片")
    return hashlib.sha256("".join(ids).encode()).hexdigest()[:16]


def _mean(values):
    return round(sum(values) / len(values), 4) if values else None


def _percentile(sorted_values, quantile):
    return sorted_values[math.ceil(len(sorted_values) * quantile) - 1]


async def run_evaluation(db: AsyncSession, user: Principal, round_no: int,
                         dataset_round: int | None = None, variant: str | None = None) -> dict:
    dataset_round = dataset_round or round_no
    variant = variant or ("hybrid" if round_no == 1 else "agentic")
    cases = [c for c in (await _live_cases(db, user)).values() if c.round_no == dataset_round]
    if len(cases) > 100:
        raise HTTPException(413, "单次最多评估 100 题，请拆分题集")
    if not cases:
        raise HTTPException(409, "本题集没有可用问题，请核对文件授权和索引")
    corpus_version = await _corpus_version(db, user)
    case_payload = [
        {"id": c.id, "query": c.query, "expected_answer": c.expected_answer,
         "expected_file_ids": c.expected_file_ids, "expected_versions": c.expected_versions,
         "must_abstain": c.must_abstain}
        for c in cases
    ]
    dataset_version = hashlib.sha256(
        json.dumps(case_payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:16]
    results = []
    for case in cases:
        response = await search(db, user, case.query, 5, None, None, variant=variant)
        retrieved = [citation["file_id"] for citation in response["citations"]]
        expected = set(case.expected_file_ids)
        hit_count = len(expected & set(retrieved))
        recall = hit_count / len(expected) if expected else None
        answer_match = (
            None if not case.expected_answer else
            " ".join(case.expected_answer.casefold().split()) in
            " ".join(response["answer"].casefold().split())
        )
        abstained = not response["citations"] and response["route"] != "clarify"
        reciprocal_rank = next((1 / i for i, fid in enumerate(retrieved, 1) if fid in expected), 0)
        results.append(
            {
                "case_id": case.id,
                "trace_id": response["trace_id"],
                "recall_at_5": recall,
                "evidence_hit": bool(hit_count) if expected else None,
                "route": response["route"],
                "graph_status": response["metrics"]["graph_status"],
                "graph_calls": response["metrics"]["graph_calls"],
                "reciprocal_rank": reciprocal_rank if expected else None,
                "must_abstain": case.must_abstain,
                "abstained": abstained,
                "abstention_correct": abstained if case.must_abstain else bool(retrieved),
                "answer_match": answer_match,
                "latency_ms": response["metrics"]["total_ms"],
            }
        )
    recalls = [result["recall_at_5"] for result in results if result["recall_at_5"] is not None]
    evidence_checks = [result["evidence_hit"] for result in results if result["evidence_hit"] is not None]
    answer_checks = [result["answer_match"] for result in results if result["answer_match"] is not None]
    latencies = sorted(result["latency_ms"] for result in results)
    if await _corpus_version(db, user) != corpus_version:
        raise HTTPException(409, "评估过程中索引或权限发生变化，请用相同条件重跑")
    report = {
        "round_no": round_no,
        "variant": variant,
        "dataset_round": dataset_round,
        "corpus_version": corpus_version,
        "model": retrieval.EMBEDDING_MODEL,
        "graph_calls": sum(r["graph_calls"] for r in results),
        "mrr_at_5": _mean([r["reciprocal_rank"] for r in results if r["reciprocal_rank"] is not None]),
        "abstention_recall": _mean([r["abstained"] for r in results if r["must_abstain"]]),
        "false_abstention_rate": _mean([r["abstained"] for r in results if not r["must_abstain"]]),
        "case_count": len(results),
        "retrieval_recall_at_5": round(sum(recalls) / len(recalls), 4) if recalls else None,
        "evidence_hit_rate": round(sum(evidence_checks) / len(evidence_checks), 4) if evidence_checks else None,
        "abstention_accuracy": round(sum(r["abstention_correct"] for r in results) / len(results), 4),
        "answer_match_rate": round(sum(answer_checks) / len(answer_checks), 4) if answer_checks else None,
        "latency_p50_ms": round(_percentile(latencies, .50), 2),
        "latency_p95_ms": round(_percentile(latencies, .95), 2),
        "cases": results,
    }
    run = KnowledgeEvaluationRun(
        id=uuid4().hex,
        tenant_id=user.tenant_id,
        actor_id=user.user_id,
        round_no=round_no,
        dataset_version=dataset_version,
        case_count=len(results),
        report=report,
    )
    db.add(run)
    await db.commit()
    return {
        "id": run.id,
        "round_no": run.round_no,
        "dataset_version": run.dataset_version,
        "case_count": run.case_count,
        "report": run.report,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


async def list_evaluation_runs(db: AsyncSession, user: Principal, *, limit: int = 20) -> list[dict]:
    runs = list(await db.scalars(
        select(KnowledgeEvaluationRun)
        .where(
            KnowledgeEvaluationRun.tenant_id == user.tenant_id,
            KnowledgeEvaluationRun.actor_id == user.user_id,
        )
        .order_by(KnowledgeEvaluationRun.created_at.desc())
        .limit(limit)
    ))
    live = await _live_cases(db, user)
    reviews = {(r.run_id, r.case_id): r for r in await db.scalars(
        select(KnowledgeReview).where(KnowledgeReview.run_id.in_([run.id for run in runs]))
    )}
    safe = await _live_trace_ids(db, user, [i["trace_id"] for run in runs for i in run.report["cases"]])
    result = []
    for run in runs:
        items = []
        for item in run.report["cases"]:
            review = reviews.get((run.id, item["case_id"]))
            if item["trace_id"] not in safe or item["case_id"] not in live:
                review = None
            items.append({**item, "review_label": review.label if review else None,
                          "review_note": review.note if review else None})
        result.append({
            "id": run.id, "round_no": run.round_no, "dataset_version": run.dataset_version,
            "case_count": run.case_count, "report": {**run.report, "cases": items},
            "created_at": run.created_at.isoformat() if run.created_at else None,
        })
    return result
