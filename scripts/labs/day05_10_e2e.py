"""Isolated test tenant, queue and processes against real local infrastructure."""
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, text

from packages.database.session import build_database_url
from packages.services.user_service import Principal
from packages.security.auth import create_access_token
from packages.storage.object_store import get_object_store


def browser_app():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    from apps.admin_api.main import app

    dist = Path("apps/admin_web/dist")
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    @app.get("/studio/quote-analysis")
    async def page():
        return FileResponse(dist / "index.html")
    return app

API = "/api/v1"
BASE = API + "/studio/quote-analysis/runs"


def expect(response, status):
    assert response.status_code == status, (response.request.url.path, response.status_code, response.text[:500])
    return response.json()


def main():
    token = uuid4().hex[:12]
    tenant, owner, reviewer = f"lab-{token}", f"owner-{token}", f"reviewer-{token}"
    other_tenant, other_actor = f"other-{token}", f"outsider-{token}"
    namespace = f"day0510-{token}"
    ids = [f"{token}-q1", f"{token}-q2"]
    engine = create_engine(build_database_url(admin=True), hide_parameters=True)
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{port_socket.getsockname()[1]}"
    env = {**os.environ, "AUDIT_QUEUE_NAMESPACE": namespace, "NEO4J_URI": ""}
    logdir = Path("local_data/experiments") / namespace
    logdir.mkdir(parents=True, mode=0o700)
    report_keys = []
    results = {}

    def header(uid, tid=tenant):
        return {"Authorization": "Bearer " + create_access_token(
            Principal(user_id=uid, tenant_id=tid, username=uid, roles=(), permissions=()),
        )}

    def start(stack, name, *args):
        log = stack.enter_context((logdir / f"{name}.log").open("w"))
        process = subprocess.Popen([sys.executable, "-m", *args], env=env, stdout=log, stderr=log)
        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        stack.callback(stop)
        return process

    def cleanup():
        with engine.begin() as c:
            params = {"t": tenant}
            keys = c.execute(text("SELECT object_key FROM iam.asset_file_versions WHERE tenant_id=:t"), params).scalars().all()
            for table in ("execution_approvals", "query_events", "knowledge_traces", "knowledge_chunks",
                          "task_file_bindings", "data_source_events"):
                c.execute(text(f"DELETE FROM iam.{table} WHERE tenant_id=:t"), params)
            c.execute(text("DELETE FROM iam.studio_runs WHERE tenant=:t"), params)
            for table in ("asset_files", "data_sources", "quotes", "users", "tenants"):
                c.execute(text(f"DELETE FROM iam.{table} WHERE {'id' if table == 'tenants' else 'tenant_id'}=:t"), params)
            c.execute(text("DELETE FROM iam.users WHERE id=:u AND tenant_id=:t"),
                      {"u": other_actor, "t": other_tenant})
            c.execute(text("DELETE FROM iam.tenants WHERE id=:t"), {"t": other_tenant})
        for key in [*keys, *report_keys]:
            get_object_store().delete(key)
        engine.dispose()

    with ExitStack() as stack:
        stack.callback(cleanup)
        with engine.begin() as c:
            c.execute(text("INSERT INTO iam.tenants(id,name) VALUES (:id,'报价分析临时租户')"), {"id": tenant})
            for uid in (owner, reviewer):
                c.execute(text("INSERT INTO iam.users(id,username,tenant_id,password_hash) VALUES (:u,:u,:t,'disabled')"),
                          {"u": uid, "t": tenant})
                c.execute(text("INSERT INTO iam.user_roles VALUES (:u,'advisor'),(:u,'iam_admin')"), {"u": uid})
            c.execute(text("INSERT INTO iam.tenants(id,name) VALUES (:id,'报价分析隔离租户')"), {"id": other_tenant})
            c.execute(text("INSERT INTO iam.users(id,username,tenant_id,password_hash) VALUES (:u,:u,:t,'disabled')"),
                      {"u": other_actor, "t": other_tenant})
            c.execute(text("INSERT INTO iam.user_roles VALUES (:u,'advisor')"), {"u": other_actor})
            for i, price in zip(ids, (100000, 150050), strict=True):
                c.execute(text("INSERT INTO iam.quotes VALUES (:id,:t,'合成报价',:price,0,'published')"),
                          {"id": i, "t": tenant, "price": price})
                c.execute(text("INSERT INTO iam.quote_grants VALUES (:id,:a,'quote:read'),(:id,:b,'quote:read')"),
                          {"id": i, "a": owner, "b": reviewer})
        browser_python = os.getenv("DAY05_BROWSER_PYTHON")
        entry = "scripts.labs.day05_10_e2e:browser_app" if browser_python else "apps.admin_api.main:app"
        args = ["--factory"] if browser_python else []
        start(stack, "api", "uvicorn", entry, *args, "--host", "127.0.0.1", "--port", origin.rsplit(":", 1)[1])
        client = stack.enter_context(httpx.Client(base_url=origin, timeout=20, trust_env=False))
        for _ in range(100):
            try:
                if client.get("/health").is_success:
                    break
            except httpx.TransportError:
                pass
            time.sleep(.15)
        else:
            raise RuntimeError("API did not start")
        own, rev = header(owner), header(reviewer)

        def call(method, path, code=200, headers=own, **kwargs):
            return expect(client.request(method, path, headers=headers, **kwargs), code)

        def source(kind, alias):
            s = call("POST", API + "/data-sources", 201, json={"name": alias, "kind": kind, "connection_ref": alias})
            path = API + "/data-sources/" + s["id"]
            call("POST", path + "/discover")
            call("PUT", path + "/grants/" + reviewer)
            return s["id"]

        sql_id, kb_id = source("postgresql", "platform"), source("minio", "assets")

        def upload(name, body):
            file = call("POST", API + "/files", 201, data={"project_id": "media", "publish": "true"},
                        files={"file": (name, body.encode(), "text/plain")})
            call("POST", API + f"/files/{file['id']}/grants", 201, json={"user_id": reviewer, "action": "file:read"})
            return file["id"]

        file_id = upload("quotes.txt", json.dumps({"project_id": "media", "period": "2026-12", "quote_ids": ids}))
        policy = upload("policy.txt", "摄影摄像项目报价制度。\n摄影摄像报价复核阈值：1000元。")
        blank = upload("missing.txt", "会议室门禁需要登记。")
        for fid in (policy, blank):
            call("POST", API + "/knowledge/index", json={"source_id": kb_id, "file_id": fid})
        request = {"project_id": "media", "period": "2026-12", "manifest_file_id": file_id,
                   "policy_file_id": policy, "sql_source_id": sql_id, "knowledge_source_id": kb_id,
                   "reviewer": reviewer}

        def submit(key, **changes):
            return call("POST", BASE, 202, {**own, "Idempotency-Key": key}, json={**request, **changes})

        def wait(rid, expected):
            for _ in range(180):
                info = call("GET", BASE + "/" + rid)
                if info["status"] == expected:
                    return info
                if info["status"] in {"failed", "cancelled", "denied", "waiting_approval"}:
                    raise AssertionError((expected, info["status"], info["error_code"], logdir))
                time.sleep(.6)
            raise RuntimeError(("wait", rid, logdir))

        initial = time.perf_counter()
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: submit("same"), range(2)))
        rid = responses[0]["run_id"]
        assert {r["run_id"] for r in responses} == {rid}
        assert sum(r["replayed"] for r in responses) == 1
        call("POST", BASE, 409, {**own, "Idempotency-Key": "same"}, json={**request, "period": "2026-11"})
        call("GET", BASE + "/" + rid + "/artifact", 404)
        other_headers = header(other_actor, other_tenant)
        call("GET", BASE + "/" + rid, 404, other_headers)
        results["other_tenant_blocked"] = True
        cancel = submit("cancel")["run_id"]
        call("POST", BASE + "/" + cancel + "/control?action=cancel&attempt=1")
        assert call("GET", BASE + "/" + cancel)["status"] == "cancelled"
        start(stack, "worker", "celery", "-A", "packages.queue.celery_app", "worker",
              "--pool=solo", "--loglevel=WARNING", "--hostname", f"{namespace}@localhost")
        info = wait(rid, "waiting_approval")
        results["submit_to_review_seconds"] = round(time.perf_counter() - initial, 2)
        assert (info["report"]["row_count"], info["report"]["total_cents"],
                info["report"]["review_quote_ids"]) == (2, 250050, [ids[1]])
        with engine.connect() as c:
            audit = c.execute(text("""SELECT actor_id,outcome,metrics FROM iam.query_events
                                       WHERE id=:id AND tenant_id=:t"""),
                              {"id": info["report"]["sql_trace"], "t": tenant}).one()
            assert audit.actor_id == owner and audit.outcome == "ok" and audit.metrics["rows"] == 2
        results["quote_query_audit_verified"] = True
        observed = info["observability"]
        normal = observed["attempts"][0]
        assert normal["evaluation"]["verdict"] == "pass"
        assert len(normal["evaluation"]["checks"]) == 7 and all(normal["evaluation"]["checks"].values())
        assert set(normal["stages"]) == {"rag", "sql", "sandbox", "evaluation"}
        assert normal["stages"]["rag"]["trace_id"] == info["report"]["policy"]["rag_trace"]
        assert normal["stages"]["sql"]["trace_id"] == info["report"]["sql_trace"]
        assert observed["submit_to_draft_ms"] >= normal["attempt_ms"] > 0
        assert "analysis.rag.finished" in {e["kind"] for e in info["events"]}
        assert "analysis.sql.finished" in {e["kind"] for e in info["events"]}
        assert "sandbox.command.completed" in {e["kind"] for e in info["events"]}
        assert "quote_analysis" not in json.dumps(call("GET", API + "/studio/" + rid))
        approve = {"decision": "approve", "digest": info["digest"]}
        call("POST", BASE + "/" + rid + "/decision", 403, json=approve)
        call("POST", BASE + "/" + rid + "/decision", 409, rev, json={**approve, "digest": "1" * 64})
        report_keys.append(f"reports/quote-analysis/{rid}/{info['digest']}.json")
        # Update the isolated live price. The decision still refers to the displayed snapshot.
        with engine.begin() as c:
            c.execute(text("UPDATE iam.quotes SET price_cents=200000 WHERE id=:id"), {"id": ids[1]})
        if browser_python:
            subprocess.run([browser_python, "-c", BROWSER], input=json.dumps(
                [origin, rid, own["Authorization"].split()[1], rev["Authorization"].split()[1],
                 info["digest"]]), text=True, check=True)
            results["browser"] = True
        else:
            call("POST", BASE + "/" + rid + "/decision", headers=rev, json=approve)
        assert call("POST", BASE + "/" + rid + "/decision", headers=rev, json=approve)["replayed"]
        data = client.get(BASE + "/" + rid + "/artifact", headers=own)
        assert data.status_code == 200 and hashlib.sha256(data.content).hexdigest() == info["digest"]
        assert json.loads(data.content)["total_cents"] == 250050
        assert get_object_store().read_bytes(report_keys[0]) == data.content
        results["snapshot_retained_after_price_change"] = True
        if os.getenv("DAY06_CHAT_QUOTE_LIVE") == "1":
            # Explicit chat submission is governed by the existing admission path.
            command = (f"提交报价分析 项目=media 月份=2026-12 清单={file_id} 制度={policy} "
                       f"知识源={kb_id} SQL源={sql_id} 审批人={reviewer} 请求号=chat-e2e")
            chat = call("POST", API + "/studio/chat", json={"text": command})
            assert chat["intent"]["intent"] == "quote_analysis"
            doc = call("GET", API + "/studio/" + chat["id"])
            linked = doc["state"]["analysis_run_id"]
            assert linked and linked != chat["id"]
            chat2 = call("POST", API + "/studio/chat", json={"text": command, "run_id": chat["id"]})
            assert chat2["id"] == chat["id"]
            again = call("GET", API + "/studio/" + chat["id"])
            assert again["state"]["analysis_run_id"] == linked and again["state"]["replayed"]
            linked_info = wait(linked, "waiting_approval")
            assert linked_info["report"]["row_count"] == 2
            call("POST", API + "/studio/chat", 409, json={"text": "你好", "run_id": linked})
            assert call("GET", API + "/studio/" + linked)["mode"] == "quote-analysis"
            linked_digest = linked_info["digest"]
            report_keys.append(f"reports/quote-analysis/{linked}/{linked_digest}.json")
            call("POST", BASE + "/" + linked + "/decision", headers=rev,
                 json={"decision": "approve", "digest": linked_digest})
            artifact = client.get(BASE + "/" + linked + "/artifact", headers=own)
            assert artifact.status_code == 200 and hashlib.sha256(artifact.content).hexdigest() == linked_digest
            results["chat_archive_verified"] = True
            results["chat_submission_verified"] = True
            results["chat_replay_same_job"] = True
            results["workflow_mode_preserved"] = True
        with engine.begin() as c:
            c.execute(text("UPDATE iam.quotes SET price_cents=150050 WHERE id=:id"), {"id": ids[1]})
        missing = submit("missing-policy", policy_file_id=blank)["run_id"]
        bad = wait(missing, "failed")
        assert bad["error_code"] == "POLICY_INSUFFICIENT"
        assert not any(e["kind"].startswith("sandbox.") for e in bad["events"])
        blocked = bad["observability"]["attempts"][0]
        assert blocked["evaluation"] is None
        assert set(blocked["stages"]) == {"rag"}
        assert blocked["stages"]["rag"]["error_code"] == "POLICY_INSUFFICIENT"
        with engine.begin() as c:
            c.execute(text("LOCK iam.quotes IN ACCESS EXCLUSIVE MODE"))
            retry = submit("sql-timeout")["run_id"]
            for _ in range(45):
                with engine.connect() as watch:
                    error = watch.scalar(text("SELECT error FROM iam.audit_attempts WHERE run_id=:r AND number=1"),
                                         {"r": retry})
                if error == "QUOTE_SQL_TIMEOUT":
                    break
                time.sleep(.15)
            else:
                raise AssertionError("SQL-timeout injection was not observed")
        retried = wait(retry, "waiting_approval")
        assert retried["attempt"] == 2
        first, second = retried["observability"]["attempts"]
        assert first["error_code"] == "QUOTE_SQL_TIMEOUT" and first["evaluation"] is None
        assert first["stages"]["sql"]["outcome"] == "failed"
        assert second["stages"]["sql"]["outcome"] == "ok"
        assert second["evaluation"]["verdict"] == "pass"
        with engine.connect() as c:
            outcome = c.scalar(text("SELECT outcome FROM iam.query_events WHERE id=:id AND tenant_id=:t"),
                               {"id": first["stages"]["sql"]["trace_id"], "t": tenant})
            assert outcome == "QUOTE_SQL_TIMEOUT"
        results["sql_timeout_auto_recovery"] = True
        rejected = submit("reject")["run_id"]
        rejected_info = wait(rejected, "waiting_approval")
        call("POST", BASE + "/" + rejected + "/decision", headers=rev,
             json={"decision": "reject", "digest": rejected_info["digest"]})
        call("GET", BASE + "/" + rejected + "/artifact", 404)
        with engine.begin() as c:
            c.execute(text("DELETE FROM iam.quote_grants WHERE quote_id=:id AND user_id=:u"), {"id": ids[1], "u": owner})
        call("GET", BASE + "/" + rid + "/artifact", 403)
        with engine.connect() as c:
            denied = c.scalar(text("""SELECT count(*) FROM iam.query_events
                                      WHERE tenant_id=:t AND actor_id=:u AND outcome='QUOTE_SCOPE_DENIED'"""),
                              {"t": tenant, "u": owner})
            assert denied == 1
        results["revoked_download_audited"] = True
        results.update(replayed=True, cancelled=True, policy_missing_blocked=True, rejected=True,
                       archive_digest_verified=True, quote_acl_revocation_blocked=True)
        metrics = call("GET", BASE + "/metrics")
        extra = int(results.get("chat_submission_verified", False))
        assert metrics["runs"] == 5 + extra and metrics["attempts"] == 6 + extra and metrics["retried_runs"] == 1
        assert metrics["evaluation"] == {"pass": 3 + extra, "fail": 0, "unscored": 2}
        assert metrics["decisions"] == {"archived": 1 + extra, "rejected": 1}
        assert metrics["stages"]["rag"]["samples"] == 5 + extra and metrics["stages"]["rag"]["failed"] == 1
        assert metrics["stages"]["sql"]["samples"] == 4 + extra and metrics["stages"]["sql"]["failed"] == 1
        assert metrics["timings"]["submit_to_draft"]["samples"] == 3 + extra
        rev_metrics = call("GET", BASE + "/metrics", headers=rev)
        assert rev_metrics["runs"] == 0 and rev_metrics["stages"]["sql"]["p95_ms"] is None
        other_metrics = call("GET", BASE + "/metrics", headers=other_headers)
        assert other_metrics["runs"] == 0 and other_metrics["attempt_errors"] == {}
        call("GET", BASE + "/metrics?hours=169", 422)
        results["observation"] = {
            "metrics": metrics,
            "normal": observed,
            "retry": retried["observability"],
            "policy_blocked": bad["observability"],
        }
        from packages.sandbox.reclaim import audit_tags, reclaim
        import asyncio
        async def check_sandboxes():
            confirmed = set()
            for check_run in (rid, retry, rejected, *([linked] if extra else [])):
                with engine.connect() as c:
                    attempts = c.execute(text("SELECT id,sandbox_id,sandbox_phase FROM iam.audit_attempts WHERE run_id=:r"),
                                         {"r": check_run}).all()
                for attempt in attempts:
                    if attempt.sandbox_id:
                        assert attempt.sandbox_phase == "destroyed"
                        seen, gone = await reclaim(audit_tags(namespace, check_run, attempt.id), attempt.sandbox_id)
                        assert not seen and gone
                        confirmed.add(attempt.sandbox_id)
            assert len(confirmed) == 3 + extra
            return len(confirmed)
        results["sandbox_instances_confirmed_absent"] = asyncio.run(check_sandboxes())
        results["sandbox_cleanup_verified"] = True
        (logdir / "report.json").write_text(json.dumps(results, indent=2))
        print(json.dumps(results), logdir)


BROWSER = """
import hashlib, json, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
origin, run, owner, reviewer, digest = json.load(sys.stdin)
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    for jwt in [reviewer, owner]:
        page = browser.new_page()
        page.add_init_script("localStorage.setItem('admin_access_token', " + json.dumps(jwt) + ")")
        page.goto(origin + "/studio/quote-analysis?run=" + run)
        expect(page.get_by_role("heading", name="摄影摄像报价分析")).to_be_visible()
        expect(page.get_by_text("2500.50 元", exact=False)).to_be_visible(timeout=20000)
        expect(page.get_by_text("审批和归档以此快照为准", exact=False)).to_be_visible()
        expect(page.get_by_text("自动评测 通过 · 7/7", exact=False)).to_be_visible()
        expect(page.get_by_role("table", name="阶段观测")).to_be_visible()
        page.get_by_text("自动评测 通过 · 7/7", exact=False).click()
        expect(page.get_by_text("合计金额 · 通过")).to_be_visible()
        page.get_by_role("button", name="读取近 24 小时指标").click()
        if jwt == reviewer:
            expect(page.get_by_text("当前窗口没有运行样本")).to_be_visible()
        else:
            expect(page.get_by_role("table", name="指标分位数")).to_be_visible()
        if jwt == reviewer:
            expect(page.get_by_role("button", name="下载报告")).to_have_count(0)
            page.get_by_role("button", name="批准并归档").click()
            expect(page.get_by_role("status")).to_contain_text("已归档")
        else:
            expect(page.get_by_role("button", name="批准并归档")).to_have_count(0)
        expect(page.get_by_role("button", name="下载报告")).to_be_visible()
        with page.expect_download() as saved:
            page.get_by_role("button", name="下载报告").click()
        assert saved.value.suggested_filename == "quote-analysis.json"
        assert hashlib.sha256(Path(saved.value.path()).read_bytes()).hexdigest() == digest
        page.close()
"""


if __name__ == "__main__":
    main()
