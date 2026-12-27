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
from packages.knowledge import graph, service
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
    def norm(value):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())
    return all(norm(part) in norm(text_value) for part in term.split("|"))


def score_probe(case, citations, answer):
    refs = case["refs"]
    if not refs:
        return {"abstained": not citations, "correct": not citations}
    covered = []
    for ref in refs:
        evidence = "\n".join(c["text"] for c in citations
                             if c["doc"] == ref["doc"] and c["page"] == ref["page"])
        covered.append(bool(evidence) and all(contains(evidence, t) for t in ref["terms"]))
    answer_terms = [contains(answer, t) for ref in refs for t in ref["terms"]]
    return {"abstained": not citations, "evidence_recall": sum(covered) / len(covered),
            "all_evidence": all(covered), "answer_terms_all": all(answer_terms)}


async def run(db, tid, store, objects):
    paths, drafts = materials()
    probes = json.loads(PROBE.read_text())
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
            file, version = await files.upload(user, "study", path.name, path.read_bytes(), publish=True)
            objects.append(version.object_key)
            await db.commit()
            ids[file.id] = key
            await service.index_file(db, user, store, sid, file.id)
    # Check proposed gold terms against the indexed source page before scoring.
    source_pages = {}
    stmt = (await service._visible(db, user)).where(service.Chunk.element_type == "parent")
    for row in (await db.execute(stmt)).mappings():
        source_pages[(ids[row["file_id"]], row["page"])] = row["text"]
    for case in probes:
        case["gold_source_valid"] = all(
            all(contains(source_pages.get((ref["doc"], ref["page"]), ""), t) for t in ref["terms"])
            for ref in case["refs"])

    rows = []
    for group, cases in (("development", drafts), ("holdout", probes)):
        for case in cases:
            query = case[1] if group == "development" else case["query"]
            response = await service.search(db, user, query, 5, None, None, variant="agentic_no_graph")
            citations = [{**c, "doc": ids[c["file_id"]]} for c in response["citations"]]
            if group == "holdout":
                scores = score_probe(case, citations, response["answer"])
            else:
                expected = set(case[0].split())
                found = {c["doc"] for c in citations}
                scores = {
                    "file_recall": len(expected & found) / len(expected) if expected else None,
                    "abstained": not citations,
                    "answer_match": contains(response["answer"], case[2]) if case[2] else None,
                }
            rows.append({"group": group, "query": query, "scores": scores,
                         "gold_source_valid": case.get("gold_source_valid") if group == "holdout" else None,
                         "answer": response["answer"],
                         "citations": [{"doc": c["doc"], "page": c["page"], "type": c["element_type"],
                                        "text": c["text"]} for c in citations],
                         "latency_ms": response["metrics"]["total_ms"]})
    return {"dataset_sha256": digest([drafts, json.loads(PROBE.read_text())]),
            "corpus_sha256": digest({key: hashlib.sha256(path.read_bytes()).hexdigest()
                                      for key, path in paths.items()}),
            "retrieval": "agentic_no_graph", "rows": rows}


async def main(phase):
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
                report = await run(db, tid, store, objects)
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
    parser.add_argument("phase", choices=("before", "after"))
    asyncio.run(main(parser.parse_args().phase))
