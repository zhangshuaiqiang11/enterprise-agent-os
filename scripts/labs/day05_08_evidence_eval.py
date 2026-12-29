"""Run a reproducible evidence-level RAG comparison in a disposable tenant.

Uses the real file store, PostgreSQL index and retrieval service. Graph writes
and graph retrieval are deliberately disabled in this experiment.
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from packages.data_sources.models import DataSource
from packages.database.models import Tenant, User
from packages.database.session import build_database_url
from packages.knowledge import agentic, graph, retrieval, service
from packages.services.file_service import FileService
from packages.services.user_service import Principal
from packages.storage.object_store import get_object_store
from scripts.labs.day05_08_prepare_corpora import ROOT, OCR_DIR
from scripts.labs.day05_08_workshop import materials

OUT = ROOT / "local_data" / "experiments"
PROBE = OUT / "external-probe.json"


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def contains(text_value, term):
    """Literal anchor with whitespace folding and numeric/decimal boundaries."""
    def norm(value):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())
    # Only the old test table uses a pipe to express two required cells.
    for part in term.split("|"):
        part = norm(part)
        if not part:
            raise ValueError("金标短语为空")
        left = r"(?<![\d−-])(?<!\d[.,])" if part[0].isdigit() else ""
        right = r"(?!\d|\.\d|,\d{3}(?!\d))" if part[-1].isdigit() else ""
        if not re.search(left + re.escape(part) + right, norm(text_value)):
            return False
    return True


def score_probe(case, citations, answer, stop_reason):
    refs = case["refs"]
    refused = (not citations and stop_reason in {"missing_field", "no_evidence", "insufficient_support"}
               and answer.strip() == "当前可访问的资料中没有足够证据。")
    if not refs:
        return {"refusal_recall": refused}
    covered = []
    for ref in refs:
        matches = [c for c in citations if c["doc"] == ref["doc"] and c["page"] == ref["page"]]
        covered.append(any(all(contains(c["text"], t) for t in ref["terms"]) for c in matches))
    # Drop citation labels so [1] cannot satisfy a numeric answer.
    body = re.sub(r" \[\d+\](?=\n|$)", "", answer)
    return {"no_answer_rate": not bool(citations), "evidence_recall": sum(covered) / len(refs),
            "all_evidence": all(covered),
            "answer_terms_all": bool(citations) and all(contains(body, t) for ref in refs for t in ref["terms"])}


def load_cases(paths, drafts, fresh):
    groups = {"development": [{"query": q, "files": refs.split(), "expected": expected}
                              for refs, q, expected in drafts],
              "regression": json.loads(PROBE.read_text())}
    if fresh:
        for batch in range(2, int(fresh[1:]) + 1):
            name = "holdout" if fresh == f"v{batch}" else f"regression_v{batch}"
            groups[name] = json.loads((OUT / f"external-probe-v{batch}.json").read_text())
    seen = set()
    for group, cases in groups.items():
        if not isinstance(cases, list) or not cases:
            raise ValueError(f"{group} 没有可用题目")
        for case in cases:
            query = case["query"].strip()
            if not query or query in seen:
                raise ValueError("题目为空或跨组重复")
            seen.add(query)
            if group == "development":
                if bool(case["files"]) != bool(case["expected"]) or set(case["files"]) - paths.keys():
                    raise ValueError("开发集标注异常")
            else:
                if not isinstance(case["refs"], list):
                    raise ValueError("缺少金标列表")
                for ref in case["refs"]:
                    if (ref["doc"] not in paths or type(ref["page"]) is not int or ref["page"] < 1
                            or not isinstance(ref["terms"], list) or not ref["terms"]
                            or not all(isinstance(t, str) and t.strip() for t in ref["terms"])):
                        raise ValueError("金标信息不完整")
    return groups


def roster(groups):
    return [[name, case["query"], bool(case.get("files") or case.get("refs"))]
            for name, cases in groups.items() for case in cases]


async def run(db, tid, store, objects, fresh):
    paths, drafts = materials()
    groups = load_cases(paths, drafts, fresh)
    frozen_roster = roster(groups)
    sources = {key: path.read_bytes() for key, path in paths.items()}
    hashes = {m.__name__: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
              for m in (service, retrieval, agentic)}
    uid, sid = uuid4().hex, uuid4().hex
    db.add(Tenant(id=tid, name="证据评估临时租户"))
    await db.flush()
    db.add(User(id=uid, tenant_id=tid, username=uid, password_hash="disabled"))
    await db.flush()
    db.add(DataSource(id=sid, tenant_id=tid, owner_id=uid, name="评估语料", kind="minio",
                      connection_ref="assets", status="ready"))
    await db.commit()
    role = db.bind.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    await db.execute(text(f"SET LOCAL ROLE {role}"))
    user = Principal(user_id=uid, username=uid, tenant_id=tid, roles=(),
                     permissions=("agent:invoke", "file:read", "file:write"))
    files, ids = FileService(db, store), {}
    with patch.object(graph, "upsert_chunks", return_value={"status": "disabled_for_experiment"}):
        for key, path in paths.items():
            file, version = await files.upload(user, "study", path.name, sources[key], publish=True)
            objects.append(version.object_key)
            await db.commit()
            ids[file.id] = key
            await service.index_file(db, user, store, sid, file.id)
    # Check proposed gold terms against the indexed source page before scoring.
    source_pages = {}
    stmt = (await service._visible(db, user)).where(service.Chunk.element_type == "parent")
    for row in (await db.execute(stmt)).mappings():
        source_pages[(ids[row["file_id"]], row["page"])] = row["text"]
    rows = []
    for group, cases in groups.items():
        for i, case in enumerate(cases, 1):
            query = case["query"]
            for ref in case.get("refs", []):
                page = source_pages.get((ref["doc"], ref["page"]), "")
                if not all(contains(page, t) for t in ref["terms"]):
                    raise ValueError(f"{group} 第 {i} 题的原件页与标注不一致，整批暂停评分")
            response = await service.search(db, user, query, 5, None, None, variant="agentic_no_graph")
            citations = [{**c, "doc": ids[c["file_id"]]} for c in response["citations"]]
            reason = response["metrics"]["stop_reason"]
            expects_answer = bool(case.get("files") or case.get("refs"))
            if group == "development" and expects_answer:
                expected = set(case["files"])
                scores = {"file_recall": len(expected & {c["doc"] for c in citations}) / len(expected),
                          "answer_match": contains(response["answer"], case["expected"]),
                          "no_answer_rate": not bool(citations)}
            else:
                scores = score_probe({"refs": case.get("refs", [])}, citations, response["answer"], reason)
            rows.append({"group": group, "query": query, "scores": scores, "expects_answer": expects_answer,
                         "metrics": response["metrics"], "plan": response["plan"], "trace": response["trace_id"],
                         "answer": response["answer"],
                         "citations": [{"doc": c["doc"], "page": c["page"], "type": c["element_type"],
                                        "start": c["start"], "end": c["end"], "score": c["score"],
                                        "text": c["text"]} for c in citations],
                         "latency_ms": response["metrics"]["total_ms"]})
    return {"dataset_sha256": digest(groups), "implementation": hashes,
            "roster": frozen_roster,
            "corpus_sha256": digest({key: [paths[key].name, hashlib.sha256(data).hexdigest()]
                                     for key, data in sources.items()}),
            "pages_sha256": digest(sorted(source_pages.items())),
            "embedding": retrieval.EMBEDDING_MODEL, "top_k": 5, "grader": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "retrieval": "agentic_no_graph", "rows": rows}


async def main(phase, fresh):
    OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = OUT / f"evidence-{phase}.json"
    if target.exists():
        raise FileExistsError(f"报告已存在，请保留或先移动该文件 {target}")
    os.environ.setdefault("RAG_TESSDATA_DIR", str(OCR_DIR))
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    store, objects, tid = get_object_store(), [], "lab-" + uuid4().hex[:24]
    try:
        async with engine.connect() as conn, conn.begin() as outer:
            async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint",
                                    expire_on_commit=False) as db:
                report = await run(db, tid, store, objects, fresh)
            await outer.rollback()
        with target.open("x", encoding="utf-8") as out:
            target.chmod(0o600)
            json.dump(report, out, ensure_ascii=False, indent=2)
        print(target)
    finally:
        await engine.dispose()
        for key in objects:
            store.delete(key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", type=lambda s: s if re.fullmatch(r"[a-z0-9_-]+", s) else parser.error("非法批次名"))
    parser.add_argument("--fresh", choices=["v2", "v3", "v4", "v5"], nargs="?", const="v2",
                        help="指定首次验证批次，前序样本单列回归")
    args = parser.parse_args()
    asyncio.run(main(args.phase, args.fresh))
