"""Four guided RAG experiments in a disposable tenant. Never publish training material."""
import asyncio
import csv
import hashlib
import json
import os
from pathlib import Path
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
from scripts.labs.day05_08_prepare_corpora import ROOT, MANIFEST, LOCK_FILE, OCR_DIR

# Drafts for human verification. Source IDs are mapped to temporary file IDs on import.
QUESTIONS = [
    ("spec", "EOS R50 的有效像素是多少？", "2420万"),
    ("spec", "EOS R50 的总像素是多少？", "2550万"),
    ("spec", "EOS R50 使用什么镜头卡口？", "RF卡口"),
    ("spec", "相机的图像感应器是什么类型？", "APS-C"),
    ("spec", "EOS R50 的 RAW 文件扩展名是什么？", ".CR3"),
    ("spec", "相机存储卡插槽有几个？", "单插槽"),
    ("spec", "HEIF 图像的扩展名是什么？", ".HIF"),
    ("spec", "卡口适配器 EF-EOS R 不包括哪种镜头？", "EF-M"),
    ("movie", "短片手动曝光可以手动设定哪些参数？", "光圈值"),
    ("movie", "记录移动被摄体的短片时建议用什么快门速度？", "1/125"),
    ("movie", "短片记录期间改变曝光设置可能产生什么问题？", "噪点"),
    ("movie", "ISO自动如何锁定感光度？", "自动曝光锁"),
    ("frame", "从4K短片中提取帧能保存哪些静止图像格式？", "HEIF"),
    ("frame", "相机连接到计算机时能进行帧获取吗？", "无法进行帧获取"),
    ("frame", "HDR PQ 启用时获取帧保存什么格式？", "HEIF"),
    ("frame", "可以从其他相机记录的4K短片获取帧吗？", "其他相机"),
    ("frame spec", "HDR PQ 启用时获取帧保存什么格式，以及 HEIF 扩展名是什么？", ".HIF"),
    ("hr", "实施条例第三条提到哪些合伙组织？", "律师事务所"),
    ("hr", "第四条分支机构订立劳动合同需要什么证书？", "登记证书"),
    ("hr", "实施条例第九条连续工作满10年从何时计算？", "用工之日"),
    ("hr", "劳动者非因本人原因被安排到新单位工作年限如何计算？", "合并"),
    ("it", "工业和信息化领域数据处理者包括哪些企业？", "工业企业"),
    ("it", "第七条地方行业监管部门上报重要数据目录给谁？", "工业和信息化部"),
    ("it", "数据分类分级管理属于第几章？", "第二章"),
    ("finance", "已披露2024年年度财务报告的上市公司有多少家？", "5405"),
    ("finance", "标准无保留审计意见的上市公司比例是多少？", "96.43%"),
    ("finance", "直接采用企业会计准则编制H股财务报表的上市公司有几家？", "60"),
    ("finance", "金融资产重分类原则把握不准确的例子涉及哪种票据？", "应收票据"),
    ("PROD-001 PROD-002", "A200 四卡版系统内存是多少，以及 A400 标准配置的数据网络是什么？", "512"),
    ("PROD-003 SALES-002", "旧版工务桥与哪个组件编号关联？", "COMP-GWT-L23"),
    ("", "银河系中心黑洞的质量是多少？", None),
    ("", "本周摄影棚密码和门禁号码是多少？", None),
    ("", "公司采购的 EOS R50 资产编号是多少？", None),
    ("", "公司拍摄报销审批流程里的发票抬头是什么？", None),
]


def materials():
    manifests = json.loads(MANIFEST.read_text())
    paths = {}
    keys = ["hr", "it", "finance", "movie", "frame", "spec"]
    for entry in json.loads(LOCK_FILE.read_text())["sources"]:
        source = next(s for s in manifests["downloadable_sources"] if s["id"] == entry["id"])
        if source.get("manual_only"):
            continue
        raw = ROOT / entry["path"]
        if hashlib.sha256(raw.read_bytes()).hexdigest() != source["sha256"]:
            raise ValueError(f"原件发生变化 {raw.name}")
        path = ROOT / entry.get("normalized_text_path", entry["path"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("normalized_text_sha256", entry["sha256"]):
            raise ValueError(f"索引文件发生变化 {path.name}")
        key = next(k for k in keys if k in source["id"].split("_"))
        paths[key] = path
    duyi = Path(os.environ.get("DUYI_KB", manifests["reference_only_sources"][0]["path"]))
    paths.update({p.stem.split("_")[0]: p for p in sorted(duyi.rglob("*.md"))})
    questions = list(QUESTIONS)
    with (duyi.parent / "评测数据集/企业知识库_基础问答.csv").open(encoding="utf-8-sig") as f:
        for record in csv.DictReader(f):
            docs = json.loads(record["metadata"])["related_documents"]
            questions.append((" ".join(d.split("_")[0] for d in docs), record["input"],
                              record["expected_output"].rstrip("。")))
    return paths, questions


async def experiment(db, tid, store, objects):
    uid, sid = uuid4().hex, uuid4().hex
    db.add(Tenant(id=tid, name="评估演练"))
    await db.flush()
    db.add(User(id=uid, tenant_id=tid, username=uid, password_hash="disabled"))
    await db.flush()
    db.add(DataSource(id=sid, tenant_id=tid, owner_id=uid, name="课程语料", kind="minio",
                      connection_ref="assets", status="ready"))
    await db.commit()
    role = db.bind.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    await db.execute(text(f"SET LOCAL ROLE {role}"))
    user = Principal(user_id=uid, username=uid, tenant_id=tid, roles=(),
                     permissions=("agent:invoke", "file:read", "file:write"))
    files = FileService(db, store)
    paths, questions = materials()
    ids, manifest, results = {}, {}, []
    for key, path in paths.items():
        file, version = await files.upload(user, "study", path.name, path.read_bytes(), publish=True)
        objects.append(version.object_key)
        await db.commit()
        ids[key] = file.id
        indexed = await service.index_file(db, user, store, sid, file.id)
        if indexed["graph"]["status"] != "indexed":
            raise RuntimeError(indexed["graph"])
        manifest[key] = {"name": path.name, "sha256": indexed["sha256"], "chunks": indexed["chunks"]}
        print(key, indexed["chunks"], flush=True)
    # Hash logical material, independent of random per-tenant database IDs.
    def fingerprint(payload):
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        return hashlib.sha256(encoded).hexdigest()

    for refs, query, answer in questions:
        await service.add_evaluation_case(db, user, round_no=1, query=query, expected_answer=answer,
                                          expected_file_ids=[ids[k] for k in refs.split()], must_abstain=not refs)
    for variant in ("hybrid", "agentic_no_graph", "agentic"):
        run = await service.run_evaluation(db, user, 1 if variant == "hybrid" else 4, 1, variant)
        traces = {t["id"]: t for t in await service.list_traces(db, user, limit=len(questions)*3)}
        for case in run["report"]["cases"]:
            case["trace"] = traces[case["trace_id"]]
        results.append(run)
        print({k: v for k, v in run["report"].items() if k != "cases"}, flush=True)
    out = ROOT / "local_data" / "experiments"
    out.mkdir(parents=True, exist_ok=True)
    export = {"manifest": manifest, "drafts": questions, "runs": results,
              "materials_sha256": fingerprint(manifest), "questions_sha256": fingerprint(questions),
              "verified_by_learner": False}
    target = out / f"{tid}.json"
    with target.open("x", encoding="utf-8") as report:
        target.chmod(0o600)
        json.dump(export, report, ensure_ascii=False, indent=2)
    print(target, flush=True)


async def main():
    os.environ.setdefault("RAG_TESSDATA_DIR", str(OCR_DIR))
    if not graph.configured():
        raise RuntimeError("需配置本机 Neo4j HTTP 服务")
    graph.check()
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    store, objects, tid = get_object_store(), [], "lab-" + uuid4().hex[:24]
    try:
        async with engine.connect() as conn, conn.begin() as outer:
            async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint",
                                    expire_on_commit=False) as db:
                await experiment(db, tid, store, objects)
            await outer.rollback()
    finally:
        await engine.dispose()
        try:
            for key in objects:
                store.delete(key)
        finally:
            graph._execute([{"statement": "MATCH (n {tenant_id:$tid}) DETACH DELETE n",
                             "parameters": {"tid": tid}}])


if __name__ == "__main__":
    asyncio.run(main())
