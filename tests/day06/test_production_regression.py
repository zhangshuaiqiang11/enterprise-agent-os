"""Regression cases contact production components; no LLM or external service."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from packages.storage.file_security import build_object_key, FileValidationError
from packages.memory.runtime import MemoryRuntime
from packages.data_sources.query_plan import Plan, Metric, Rejected, compile_query
from packages.evaluation.engine import evaluate, summarize
from packages.queue import jobs
from packages.services.file_service import FileService, FileServiceError


@pytest.mark.parametrize("tenant,file_id,version,sha", [
    ("a/b","f",1,"abcdef123456"), ("a_b","../f",1,"abcdef123456"),
    ("a_b","f",0,"abcdef123456"), ("a_b","f",1,"../../secret"),
])
def test_object_key_invalid(tenant,file_id,version,sha):
    with pytest.raises(FileValidationError):
        build_object_key(tenant,"project",file_id,version,sha,".txt")


def test_cache_scope_collision():
    m=MemoryRuntime(None,None)
    assert m.cache_key("t","shared",None,"a|b","c") != m.cache_key("t","shared",None,"a","b|c")
    assert m.cache_key("t","shared",None,"a","b") != m.cache_key("other","shared",None,"a","b")


@pytest.mark.parametrize("plan,code", [
    (Plan(Metric.FILES,limit=True),"row_budget"),
    (Plan(Metric.FILES,above_cents=1),"invalid_filter"),
    (Plan(Metric.SUM,above_cents=-1),"invalid_filter"),
    (Plan("unknown"),"invalid_metric"),
])
def test_compile_fail_closed(plan,code):
    with pytest.raises(Rejected) as exc:
        compile_query(plan,[],NS(permissions=("agent:invoke","file:read","quote:read"),tenant_id="a",user_id="a"))
    assert exc.value.code==code


@pytest.mark.parametrize("adapters", [{}, {"a":lambda _: (_ for _ in ()).throw(RuntimeError())}])
def test_critical_missing_counts(adapters):
    case={"id":"a","adapter":"a","scenario":"security","input":{},"expected":{"leak":False},"critical":["leak"]}
    result=evaluate(case,adapters)
    summary=summarize([result])
    assert result["checks"][0]["status"]=="UNOBSERVED"
    assert summary["critical_check_violations"]==1 and summary["gate"]=="BLOCKED"


@pytest.mark.parametrize("report,error", [
    ({"all_verified":False,"file_count":1,"total_shots":0},None),
    ({"all_verified":True,"file_count":1,"total_shots":0},"COMMAND_FAILED"),
    ({"all_verified":True,"file_count":1},None),
])
def test_failed_audit_never_completes(report,error):
    run=NS(id="r",doc={"state":{}})
    db=Mock()
    now=datetime.now(timezone.utc)
    job=jobs.enqueue(db,run,[{"file_id":"f"}],now,actor="test")
    jobs.settle(db,run,job,now,error=error,report=report)
    assert job.status=="failed"
    assert "audit_report" not in run.doc
    assert not job.result


def test_file_list_requires_rbac_before_db_read():
    db=Mock()
    db.scalars=AsyncMock()
    user=NS(tenant_id="t",user_id="u",roles=(),permissions=())
    with pytest.raises(FileServiceError) as exc:
        asyncio.run(FileService(db,None).list_files(user))
    assert exc.value.status_code==403
    db.scalars.assert_not_awaited()


def test_manifest_report_contract():
    import hashlib
    from packages.sandbox.opensandbox_runtime import SandboxAttachment, validate_audit_report, InvalidAuditReport
    raw=b"fixture"
    digest=hashlib.sha256(raw).hexdigest()
    att=SandboxAttachment("f",1,"fixture.txt","text","text/plain",digest,raw)
    item={"file_id":"f","version":1,"size_bytes":len(raw),"media_kind":"text","sha256_verified":True,"sha256":digest,"shot_count":0}
    report={"all_verified":True,"file_count":1,"total_bytes":len(raw),"total_shots":0,"errors":[],"items":[item]}
    validate_audit_report(report,[att])
    for bad in ({**report,"items":[{**item,"sha256":"wrong"}]},
                {**report,"items":[{**item,"file_id":"foreign"}]},
                {**report,"items":[item,item]},
                {**report,"total_shots":1},
                {**report,"items":[{**item,"shot_count":1}]},
                {**report,"all_verified":False}):
        with pytest.raises(InvalidAuditReport):
            validate_audit_report(bad,[att])


def test_project_benchmark():
    from pathlib import Path
    from packages.evaluation.engine import read_dataset, run_suite
    from packages.evaluation.project_adapters import PROJECT_ADAPTERS
    dataset,digest=read_dataset(Path("packages/evaluation/datasets/day06_04_08_project.json"))
    report=run_suite(dataset,digest,PROJECT_ADAPTERS,"all")
    assert report["summary"]["gate"]=="PASS"
    assert report["summary"]["total"]==28
    metrics=report["summary"]["retrieval_summary"]
    assert metrics["answerable"]==1 and metrics["no_answer"]==2
    assert set(metrics["macro"].values())=={1.0} and metrics["no_answer_accuracy"]==1.0


def test_viewer_job_frozen_and_deleted():
    user=NS(tenant_id="t",user_id="u",roles=(),permissions=("agent:invoke","file:bind"))
    for doc,code in [({"deleted":True},"RUN_NOT_FOUND"),({"state":{"job_status":"running"}},"BINDINGS_FROZEN")]:
        db=Mock()
        db.scalar=AsyncMock(return_value=NS(owner="u",doc=doc))
        with pytest.raises(FileServiceError) as exc:
            asyncio.run(FileService(db,None).bind_to_task(user,"r","f"))
        assert exc.value.code==code
        db.scalar.assert_awaited_once()


def test_binding_read_reauthorizes_before_version_metadata():
    user=NS(tenant_id="t",user_id="u",roles=(),permissions=("agent:invoke","file:read"))
    run=NS(owner="u",doc={})
    file=NS(id="f",tenant_id="t",owner_id="other",status="published")
    db=Mock()
    db.scalar=AsyncMock(side_effect=[run,file,None])
    db.scalars=AsyncMock(return_value=NS(all=lambda:[NS(file_id="f")]))
    with pytest.raises(FileServiceError) as exc:
        asyncio.run(FileService(db,None).list_bindings(user,"r"))
    assert exc.value.code=="ACL_DENIED"
    assert db.scalar.await_count==3  # no version/metadata query after denial
