"""Real tool adapters, execution receipts, and replay authorization."""
import os
import logging
import time
from uuid import uuid4
from fastapi import HTTPException
from packages.database.session import SessionLocal
from packages.governance.asset_models import AgentReceipt
from packages.governance.asset_contract import model_choices, skill_digest
from packages.governance.assets import authorized_release, config, tool_access
from packages.orchestration.governed import plan, execute, summarize, KB_REF, MULTI, Node
from packages.orchestration.chat_progress import progress_step
from packages.services.user_service import UserService
from packages.services.quote_service import QuoteService
from packages.security.workbench_gateway import workbench_api_key
from packages.governance.model_usage import record_model_usage
from packages.governance.model_limits import deepseek_options


async def fresh(user):
    async with SessionLocal() as db:
        current = await UserService(db).get_principal(user.user_id)
    if current.tenant_id != user.tenant_id or "agent:invoke" not in current.permissions:
        raise HTTPException(403,"调用者授权变化")
    return current


async def check_refs(db,user,refs):
    from apps.admin_api.routers.libraries import snapshot, get_base
    from packages.repositories.user_repository import UserRepository
    for ref in refs:
        kind = ref["kind"]
        if kind=="asset":
            _, release, _ = await authorized_release(db,user,ref["id"])
            if release.version != ref["version"]:
                raise HTTPException(403,"Agent 发布版本或权限已变化")
        elif kind=="custom_skill":
            from packages.governance.custom_skills import get
            await get(db, user, ref["id"], ref["digest"])
        elif kind=="connector":
            from packages.governance.connectors import get_allowed
            await get_allowed(db, ref["id"], user, ref["digest"])
        elif kind=="quote":
            if not await tool_access(db,user,"get_quote"):
                raise HTTPException(403,"报价能力已撤权")
            decision = await QuoteService(db).inspect_tool(user,("customer-service",),"get_quote",ref["id"],"governed-history")
            if not decision["allowed"]:
                raise HTTPException(403,"报价数据已撤权")
        elif kind=="review":
            if not await tool_access(db,user,"get_case_review") or not await UserRepository(db).get_review(ref["id"],user.tenant_id):
                raise HTTPException(403,"审批数据已撤权")
        elif kind=="public":
            if not await tool_access(db,user,ref["id"]):
                raise HTTPException(403,"公开搜索权限已撤销")
        elif kind=="kb":
            base = await get_base(db,user,ref["id"])
            versions = await snapshot(db,base,user)
            if any(versions.get(doc)!=ver for doc,ver in ref["versions"].items()):
                raise HTTPException(403,"知识库权限或版本已变化")
        else:
            raise HTTPException(403,"未知证据类型")


async def run_nodes(user,text,nodes,definition=None,digest=None,request_id="unknown",custom_hashes=None,*,time_zone=None):
    from apps.admin_api.routers import libraries
    from apps.admin_api.routers.studio import _studio_mcp
    from packages.storage.object_store import get_object_store

    async def runner(node, parents):
        with progress_step("auth.identity", "复核当前账号权限"):
            actor = await fresh(user)
        kind, value = node.capability,node.argument
        if kind == "connector":
            import json
            from packages.governance import connectors
            payload = json.loads(value)
            async with SessionLocal() as db:
                data = await connectors.call(db, actor, payload["id"], payload["arguments"], payload["digest"])
            return dict(answer=json.dumps(data, ensure_ascii=False),
                        refs=[{"kind":"connector", "id":payload["id"], "digest":payload["digest"]}])
        if kind in ("get_quote","get_case_review"):
            is_quote = kind=="get_quote"
            with progress_step("auth.resource","校验工具与资源权限"):
                async with SessionLocal() as db:
                    if not await tool_access(db,actor,kind):
                        raise HTTPException(403,"MCP 能力未授权")
                    ref = {"kind":"quote" if is_quote else "review","id":value}
                    await check_refs(db,actor,[ref])
            # Scoped token and server-side live RBAC/ABAC/ACL are reused.
            data = await _studio_mcp(actor,"customer-service" if is_quote else "secure-review",
                                     kind,{"quote_id" if is_quote else "review_id":value})
            if not isinstance(data,dict) or data.get("id" if is_quote else "review_id")!=value:
                raise ValueError("unexpected tool result")
            title = str(data.get("title",""))[:255]
            if is_quote:
                cents = data["price_cents"]
                if type(cents) is not int:
                    raise ValueError("invalid quote")
                answer = f"{value}（{title}）对外报价 {cents/100:.2f} 元。"
                # Only the customer-visible fields leave the tool boundary.
                return dict(answer=answer, quote={"id":value,"title":title,"price_cents":cents},
                            refs=[ref])
            return dict(answer=f"{value}（{title}）审批记录已查到。当前操作未作审批决定。",
                        refs=[ref])
        if kind.startswith("public_"):
            from apps.admin_api.routers.studio import answer_public_search_chat
            answer, meta = await answer_public_search_chat({"slots":{"tool":kind,"query":value}, "time_zone": time_zone},actor)
            if not meta.get("allowed",True) or meta.get("outcome")=="stopped" or meta.get("need_scope"):
                raise HTTPException(503,"公开搜索失败")
            return dict(answer=answer,refs=[{"kind":"public","id":kind}])
        if kind=="quote-brief":
            if not digest or skill_digest()!=digest or not parents:
                raise HTTPException(409,"Skill 版本已变化")
            data = parents[0]["quote"]
            async with SessionLocal() as db:
                await check_refs(db,actor,parents[0]["refs"])
            # Deterministic implementation of the trusted quote-brief contract.
            return dict(answer=f"尊敬的客户，您好！\n服务项目：{data['title']}\n"
                        f"服务报价：{data['price_cents']/100:.2f} 元\n"
                        "服务范围与注意事项以正式报价单及合同约定为准。此内容为待人工审核草稿。",
                        refs=parents[0]["refs"])
        if kind=="knowledge":
            query = MULTI.sub("",KB_REF.sub("",text),count=1).strip()
            # For cross-domain queries keep private identifiers local; external embedding
            # is intentionally not used here. Knowledge UI retains its own hybrid mode.
            query = query[:512].strip()
            if not query:
                raise HTTPException(422,"请提供问题")
            async with SessionLocal() as db:
                base = await libraries.get_base(db,actor,value)
                mode = "keyword" if base.model=="text-embedding-v4" else "hybrid"
                with progress_step("knowledge","授权知识库检索"):
                    result = await libraries.search(value,libraries.Query(query=query,mode=mode),db,actor,get_object_store())
            refs = [{"kind":"kb","id":value,"versions":{h["document_id"]:h["version"] for h in result["hits"]}}]
            citations = "\n".join(f"[{i}] {h['filename']} · v{h['version']} · 第 {h['page']} 页"
                                  for i,h in enumerate(result["hits"],1))
            return dict(answer=result["answer"]+("\n\n"+citations if citations else ""), refs=refs)
        if kind=="model":
            if not definition or definition.model not in model_choices():
                raise HTTPException(503,"模型未配置")
            skill_refs = []
            instructions = []
            if definition.custom_skill_ids:
                from packages.governance.custom_skills import get
                async with SessionLocal() as db:
                    for sid in definition.custom_skill_ids:
                        if not custom_hashes or sid not in custom_hashes:
                            raise HTTPException(409, "Skill 版本缺失")
                        skill = await get(db, actor, sid, custom_hashes[sid])
                        instructions.append(skill.instructions)
                        skill_refs.append({"kind":"custom_skill","id":sid,"digest":custom_hashes[sid]})
            system = (definition.prompt or "回答用户问题。") + ("\n技能说明：\n" + "\n".join(instructions) if instructions else "")
            if os.getenv("AGENT_MODEL_POLICIES", "{}") != "{}":
                from packages.governance.model_gateway import generate
                with progress_step("model","调用受治理模型"):
                    response = await generate(actor, text, alias=definition.model, max_tokens=definition.max_tokens,
                                              system=system, stage="asset_model")
                return dict(answer=response["answer"], model=response["model"], usage=response["usage"], refs=skill_refs)
            from packages.orchestration.intent import _model_admitted
            if not await _model_admitted({"tenant_id":actor.tenant_id,"user_id":actor.user_id}):
                raise HTTPException(429,"模型额度不足")
            import httpx
            from urllib.parse import urlsplit
            url = os.environ["AGENT_LLM_BASE_URL"].rstrip("/")
            call_started = time.perf_counter()
            messages = [{"role":"system","content":system}, {"role":"user","content":text}]
            with progress_step("model","调用受控模型"):
                # OpenAI-compatible gateway, with no system proxy for local traffic.
                # Do not forward gateway response bodies or credentials on error.
                async with httpx.AsyncClient(timeout=30, follow_redirects=False,
                        trust_env=urlsplit(url).hostname not in {"127.0.0.1","localhost","::1"}) as client:
                    response = await client.post(url+"/chat/completions",
                        headers={"Authorization":"Bearer "+workbench_api_key(url)},
                        json={"model":definition.model, "messages":messages,
                              **deepseek_options(definition.model, messages, requested=definition.max_tokens)})
                    if not response.is_success:
                        logging.getLogger(__name__).warning("governed_model_gateway_http status=%s",response.status_code)
                        raise HTTPException(503,"模型网关拒绝请求或暂不可用")
                    result=response.json()
            choice = result["choices"][0]
            content = choice["message"].get("content")
            if not isinstance(content,str) or not content.strip() or choice.get("finish_reason")=="length":
                raise HTTPException(503,"模型未返回完整回答")
            usage = {key:value for key,value in (result.get("usage") or {}).items()
                     if key in {"prompt_tokens","completion_tokens","total_tokens"} and type(value) is int and value>=0}
            record_model_usage(stage="asset_model", model=definition.model, price_alias=definition.model,
                               usage=usage, elapsed_ms=(time.perf_counter() - call_started) * 1000)
            return dict(answer=content,model=definition.model,usage=usage,refs=skill_refs)
        raise ValueError("unknown capability")

    if not definition and any(n.capability=="quote-brief" for n in nodes):
        # Pin the trusted version for this invocation.
        digest = skill_digest()
    outcome = await execute(nodes,runner,definition.concurrency if definition else 2)
    refs = [r for node in outcome["nodes"] if node["status"]=="completed" for r in node.get("refs",[])]
    with progress_step("auth.recheck","复核全部子任务权限"):
        current = await fresh(user)
        async with SessionLocal() as db:
            await check_refs(db,current,refs)
    with progress_step("summary","汇总子代理结果"):
        answer = summarize(outcome)
    return outcome, refs, answer


def metrics(result):
    return dict(elapsed_ms=result["elapsed_ms"], nodes=[
        {k:n[k] for k in ("id","capability","dependencies","status","elapsed_ms")} |
        {"usage":n.get("usage",{}), "error":n.get("error")} for n in result["nodes"]])


async def invoke(user,agent_id,text,request_id,*,expected_version=None,local_only=False):
    async with SessionLocal() as db:
        current = await UserService(db).get_principal(user.user_id)
        if current.tenant_id != user.tenant_id:
            raise HTTPException(403,"租户变化")
        _, release, channel = await authorized_release(db,current,agent_id)
        definition, version = config(release), release.version
        if expected_version is not None and version != expected_version:
            raise HTTPException(409,"Agent 版本变化，请重新规划")
        if local_only and (definition.model or any(t.startswith("public_") for t in definition.tools)):
            raise HTTPException(422,"外部模型和公开搜索 Agent 请单独运行")
        digest = release.definition.get("skill_sha256")
        custom_hashes = release.definition.get("custom_skill_hashes")
    with progress_step("planner","生成受限任务 DAG"):
        nodes = await prepare_nodes(current, text, definition)
    if definition.connector_ids:
        outcome, refs, answer = await run_durable(current, nodes)
    else:
        outcome, refs, answer = await run_nodes(current,text,nodes,definition,digest,request_id,custom_hashes)
    current = await fresh(current)
    refs = [{"kind":"asset","id":agent_id,"version":version}]+refs
    async with SessionLocal.begin() as db:
        await check_refs(db,current,refs)
        db.add(AgentReceipt(id=uuid4().hex, tenant_id=current.tenant_id,actor=current.user_id,
                            agent_id=agent_id,version=version,mode=channel,status=outcome["status"],metrics=metrics(outcome)))
    return dict(summary=answer,outcome=outcome["status"],version=version,channel=channel,
                governance_refs=refs,execution=metrics(outcome))

async def invoke_batch(user,tasks,request_id):
    # Validate all selected assets before any concurrent work. External-model
    # and public-search assets are kept standalone to prevent cross-domain egress.
    async with SessionLocal() as db:
        current=await UserService(db).get_principal(user.user_id)
        if current.tenant_id!=user.tenant_id:
            raise HTTPException(403,"租户变化")
        pinned={}
        for aid,question in tasks:
            _,release,_=await authorized_release(db,current,aid)
            definition=config(release)
            if definition.model or definition.connector_ids or any(t.startswith("public_") for t in definition.tools):
                raise HTTPException(422,"外部能力 Agent 请单独运行")
            pinned[aid]=release.version
    nodes=[Node("a"+str(i+1),"asset",aid) for i,(aid,_) in enumerate(tasks)]
    questions=dict(tasks)
    async def run(node,_):
        async with SessionLocal() as db:
            _,release,_=await authorized_release(db,current,node.argument)
            if release.version!=pinned[node.argument]:
                raise HTTPException(409,"Agent 版本变化，请重新规划")
        result=await invoke(current,node.argument,questions[node.argument],request_id,
                            expected_version=pinned[node.argument],local_only=True)
        if result["version"]!=pinned[node.argument]:
            raise HTTPException(409,"Agent 版本变化，请重新规划")
        return dict(answer=result["summary"],status=result["outcome"],refs=result["governance_refs"],
                    error="子代理未完成" if result["outcome"]=="failed" else None)
    result=await execute(nodes,run,2)
    refs=[ref for n in result["nodes"] for ref in n.get("refs",[])]
    current=await fresh(current)
    async with SessionLocal() as db:
        await check_refs(db,current,refs)
    return result,refs,summarize(result)


async def prepare_nodes(user, text, definition):
    if not definition.connector_ids:
        return plan(text, definition)
    import json
    from packages.governance import connectors, workflows
    from packages.orchestration.governed import Node
    generated = await workflows.semantic_plan(user, text, definition.connector_ids)
    async with SessionLocal() as db:
        pins = await workflows.pin(db, user, generated)
    return [Node(t.id, "connector", json.dumps({"id": t.capability_id,
        "arguments": t.arguments, "bindings":{k:v.model_dump() for k,v in t.bindings.items()},
        "digest": pins[t.id]}, ensure_ascii=False), tuple(t.dependencies))
        for t in generated.tasks]


async def run_durable(user, nodes):
    """Run a connector subgraph with the capability versions pinned by the planner."""
    import json
    from packages.governance import workflows
    tasks, pins = [], {}
    for node in nodes:
        payload = json.loads(node.argument)
        tasks.append(workflows.Task(id=node.id, capability_id=payload["id"],
            arguments=payload["arguments"], bindings=payload.get("bindings", {}), dependencies=list(node.dependencies)))
        pins[node.id] = payload["digest"]
    return await run_connector_plan(user, workflows.Plan(tasks=tasks), expected_pins=pins)


async def run_connector_plan(user, plan, *, expected_pins=None):
    """Persist a validated plan and stream its result back when the worker finishes promptly."""
    import asyncio
    import json
    import time
    from packages.governance import connectors, workflows

    tasks, refs = plan.tasks, []
    started = time.perf_counter()
    async with SessionLocal() as db:
        run = await workflows.enqueue(db, user, plan, expected_pins=expected_pins)
        rid = run.id
        for task in tasks:
            digest = run.plan["pins"][task.id]
            row, provider = await connectors.get_allowed(db, task.capability_id, user, digest)
            refs.append({"kind": "connector", "id": row.id, "digest": digest})
            refs.extend(workflows.fixed_refs(provider, row.capability, task))
    with progress_step("subgraph", "执行持久化子图"):
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            async with SessionLocal() as db:
                row = await workflows.owned(db, user, rid)
                status, checks = row.status, row.checkpoints
            if status in {"completed", "failed", "cancelled"}:
                user = await fresh(user)
                async with SessionLocal() as db:
                    for task in tasks:
                        if task.bindings and checks.get(task.id, {}).get("status") == "completed":
                            row, provider = await connectors.get_allowed(db, task.capability_id, user)
                            arguments = workflows.resolve_arguments(task, checks)
                            refs.extend(connectors.resource_refs(provider, row.capability, arguments))
                    await check_refs(db, user, refs)
                result = []
                for task in tasks:
                    check = checks.get(task.id, {})
                    result.append({"id": task.id, "capability":"connector",
                        "dependencies":task.dependencies, "status":check.get("status", "skipped"),
                        "elapsed_ms":check.get("elapsed_ms"),
                        "answer":json.dumps(check.get("result"), ensure_ascii=False) if check.get("status")=="completed" else "",
                        "error":check.get("error", "任务未完成")})
                passed = sum(n["status"]=="completed" for n in result)
                state = "completed" if passed==len(result) else "partial" if passed else "failed"
                outcome = {"status":state, "nodes":result, "elapsed_ms":round((time.perf_counter()-started)*1000,1), "workflow_run_id": rid}
                return outcome, refs, summarize(outcome) + "\n\n持久化任务：" + rid
            await asyncio.sleep(.5)
    # The worker continues; the user can inspect or cancel the run in the governance console.
    result = [{"id":t.id,"capability":"connector","dependencies":t.dependencies,
               "status":"skipped","elapsed_ms":None} for t in tasks]
    return {"status":"running","nodes":result,"elapsed_ms":round((time.perf_counter()-started)*1000,1), "workflow_run_id": rid}, refs, (
        "子图已提交，仍在执行。请在平台治理工作台查看任务 " + rid)


async def run_custom_skill(user, text, instructions):
    """Run a trusted prompt skill without tools or access to business resources."""
    from packages.governance import model_gateway
    if os.getenv("AGENT_MODEL_POLICIES", "{}") != "{}":
        return (await model_gateway.generate(user, text, system=instructions,
                                             stage="custom_skill"))["answer"]
    from packages.governance.asset_contract import model_choices
    from packages.orchestration.intent import MODEL_FAILURE_TEXT, _model_admitted, model_failure_code
    import httpx
    models = model_choices()
    if not models:
        raise HTTPException(503, MODEL_FAILURE_TEXT["MODEL_NOT_CONFIGURED"])
    if not await _model_admitted({"tenant_id":user.tenant_id,"user_id":user.user_id}):
        raise HTTPException(429, "Skill 模型额度不足或配额服务暂不可用")
    try:
        from urllib.parse import urlsplit
        base = os.environ["AGENT_LLM_BASE_URL"].rstrip("/")
        messages = [{"role":"system","content":instructions}, {"role":"user","content":text}]
        async with httpx.AsyncClient(timeout=30, follow_redirects=False,
                trust_env=urlsplit(base).hostname not in {"localhost","127.0.0.1","::1"}) as client:
            result = await model_gateway.bounded_json(client, "POST",
                os.environ["AGENT_LLM_BASE_URL"].rstrip("/") + "/chat/completions",
                headers={"Authorization":"Bearer " + workbench_api_key(base)},
                max_response_bytes=8 * 1024 * 1024,
                json={"model":models[0], "messages":messages, **deepseek_options(models[0], messages)})
        answer = result["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError()
        return answer
    except (httpx.HTTPError, ImportError) as exc:
        raise HTTPException(503, MODEL_FAILURE_TEXT[model_failure_code(exc)]) from None
    except (ValueError, TypeError, KeyError, IndexError):
        raise HTTPException(503, MODEL_FAILURE_TEXT["MODEL_RESPONSE_EMPTY"]) from None
