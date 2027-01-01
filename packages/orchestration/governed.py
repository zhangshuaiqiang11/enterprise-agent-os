"""Bounded read-only dynamic DAG shared by chat and composed agent assets."""
import asyncio
import re
import time
from dataclasses import dataclass
from fastapi import HTTPException
from packages.governance.asset_contract import Definition, TOOLS
from packages.orchestration.chat_progress import progress_step
from packages.orchestration.intent import QUOTE_ID_RE, REVIEW_ID_RE

MULTI = re.compile(r"(?i)^(?:/parallel\b|调用多个\s*(?:sub\s*agents?|子代理|agent)|(?:请)?(?:使用|调用)\s*(?:多(?:个)?(?:agent|子代理)|subagents?))")
READ = re.compile(r"查|看|核对|对比|比较|汇总|了解|检索|query|check|compare", re.I)
UNSAFE = re.compile(r"批准|驳回|拒绝|提交|删除|修改|更新|付款|发送|不要|不用|(?<!分)别查|禁止|内部成本|实际成本|利润|成本|折扣|approve|reject|delete|update|cost", re.I)
KB_REF = re.compile(r"(?<!\S)@kb:([a-f0-9]{32})(?=\s|$)")
ASSET_REF = re.compile(r"^@agent:(asset-[a-f0-9]{32})(?:\s+|$)")
SKILL_REF = re.compile(r"^@skill:quote-brief(?:\s+|$)")
PUBLIC_REF = re.compile(r"^@tool:(public_(?:web|repository|encyclopedia)_search)(?:\s+|$)")
HISTORY_REF = re.compile(r"^@history:([a-f0-9]{32})(?:#(\d+))?(?:\s+|$)")


@dataclass(frozen=True)
class Node:
    id: str
    capability: str
    argument: str
    dependencies: tuple[str, ...] = ()


def identifiers(pattern, text):
    return list(dict.fromkeys(m.group().lower() for m in pattern.finditer(text)))


def plan(text, definition: Definition | None = None):
    quotes, reviews = [q for q in identifiers(QUOTE_ID_RE, text) if q != "quote-brief"], identifiers(REVIEW_ID_RE, text)
    libraries = list(dict.fromkeys(KB_REF.findall(text)))
    if definition and definition.model:
        return [Node("model", "model", text)]
    from packages.tooling.public_search import search_slots, validate_query
    public = PUBLIC_REF.match(text)
    search = {"tool":public[1],"query":text[public.end():]} if public else search_slots(text)
    # Public egress must be an explicit, standalone user query.
    if search and (definition or public):
        if quotes or reviews or libraries:
            raise HTTPException(422,"公开搜索请单独输入公开主题")
        if definition and search["tool"] not in definition.tools:
            raise HTTPException(403,"未绑定此搜索能力")
        try:
            query = validate_query(search["query"])
        except ValueError:
            raise HTTPException(422,"仅接受公开搜索词") from None
        return [Node("n1",search["tool"],query)]
    explicit_skill = bool(SKILL_REF.match(text))
    explicit = bool(MULTI.match(text)) or explicit_skill
    if not definition and not libraries and READ.search(text) and ("报价" in text and "审批" in text) and (quotes or reviews or explicit or "单号" in text):
        explicit = True
        if not (quotes and reviews):
            raise HTTPException(422,"请补充报价单号和审批单号，以便同时查询")
    if not definition and not explicit and not libraries and not (
            len(quotes) + len(reviews) >= 2 and READ.search(text)):
        return None
    if UNSAFE.search(text) and (quotes or reviews):
        raise HTTPException(422, "并行计划仅支持明确的只读查询；审批决定、成本或修改操作请单独办理")
    if explicit_skill and (not quotes or reviews or libraries or (definition and not definition.skills)):
        raise HTTPException(422,"报价 Skill 只接受明确报价单号")
    if definition:
        if (quotes and "get_quote" not in definition.tools or
                reviews and "get_case_review" not in definition.tools or
                set(libraries) - set(definition.knowledge_ids)):
            raise HTTPException(403, "请求能力未绑定到此 Agent")
        libraries = libraries or definition.knowledge_ids
    if len(quotes) + len(reviews) + len(libraries) > 6:
        raise HTTPException(422, "单次最多查询六个资源")
    nodes = []
    def add(cap, argument, deps=()):
        nodes.append(Node("n" + str(len(nodes)+1), cap, argument, deps))
    for q in quotes:
        add("get_quote", q)
        if explicit_skill or definition and definition.skills:
            add("quote-brief", "", (nodes[-1].id,))
    for r in reviews:
        add("get_case_review", r)
    # Use the question without the reference syntax, never results of sibling agents.
    for library in libraries:
        add("knowledge", library)
    if not nodes:
        raise HTTPException(422, "请提供具体任务和编号，或使用 @知识库 指定资料范围")
    if libraries and not KB_REF.sub("", text).strip():
        raise HTTPException(422, "请填写知识库检索问题")
    return nodes


def compile_layers(nodes):
    if not nodes or len(nodes) > 12 or len({n.id for n in nodes}) != len(nodes):
        raise ValueError("invalid DAG size or duplicate nodes")
    pending = {n.id: n for n in nodes}
    if any(set(n.dependencies) - pending.keys() or n.id in n.dependencies for n in nodes):
        raise ValueError("invalid DAG dependency")
    done = set()
    while pending:
        ready = [n for n in pending.values() if set(n.dependencies) <= done]
        if not ready:
            raise ValueError("DAG cycle")
        yield ready
        for n in ready:
            done.add(n.id)
            del pending[n.id]


async def execute(nodes, runner, concurrency=2, timeout=45):
    layers = list(compile_layers(nodes))
    results = {}
    limiter = asyncio.Semaphore(concurrency)
    started = time.perf_counter()

    async def one(node):
        label = {"asset":"执行已发布子代理", "get_quote": "报价查询子代理", "get_case_review": "审批查询子代理",
                 **{k: v[0]+"子代理" for k,v in TOOLS.items() if k.startswith("public_")},
                 "knowledge": "知识检索子代理", "quote-brief": "执行报价 Skill",
                 "model": "执行独立模型", "connector": "执行注册能力"}[node.capability]
        async with limiter:
            begin = time.perf_counter()
            with progress_step("subagent", f"{node.id.upper()} · {label}" +
                               (" · 依赖 " + ", ".join(p.upper() for p in node.dependencies) if node.dependencies else ""), node_id=node.id, dependencies=node.dependencies) as progress:
                result = {"id": node.id, "capability": node.capability,
                          "dependencies": list(node.dependencies), "status": "completed"}
                try:
                    if any(results[parent]["status"] != "completed" for parent in node.dependencies):
                        result.update(status="skipped", error="依赖未成功")
                    else:
                        async with asyncio.timeout(timeout):
                            # Only explicitly declared dependency results are passed.
                            result.update(await runner(node, [results[parent] for parent in node.dependencies]))
                except asyncio.CancelledError:
                    result.update(status="cancelled",error="执行取消")
                    result["elapsed_ms"] = round((time.perf_counter()-begin)*1000,1)
                    results[node.id]=result
                    raise
                except HTTPException as exc:
                    result.update(status="denied" if exc.status_code in (401,403,404) else "failed",
                                  error=f"HTTP {exc.status_code}")
                except TimeoutError:
                    result.update(status="failed", error="执行超时")
                except Exception:
                    result.update(status="failed", error="能力执行失败")
                progress["status"] = result["status"]
                result["elapsed_ms"] = round((time.perf_counter() - begin)*1000, 1)
                results[node.id] = result

    try:
        async with asyncio.timeout(55):
            for layer in layers:
                async with asyncio.TaskGroup() as group:
                    for node in layer:
                        group.create_task(one(node))
    except TimeoutError:
        for node in nodes:
            if node.id not in results:
                results[node.id] = {"id":node.id,"capability":node.capability,"dependencies":list(node.dependencies),
                                    "status":"skipped","elapsed_ms":None,"error":"整体执行预算耗尽，任务未开始"}
    ordered = [results[node.id] for node in nodes]
    passed = sum(r["status"] == "completed" for r in ordered)
    status = "completed" if passed == len(ordered) else "partial" if any(r["status"] in {"completed","partial"} for r in ordered) else "failed"
    return {"status":status, "nodes":ordered, "elapsed_ms":round((time.perf_counter()-started)*1000, 1)}


def summarize(result):
    lines = ["已识别任务执行结果 · " + {"completed":"全部完成", "partial":"部分完成", "failed":"未完成"}[result["status"]]]
    for index, node in enumerate(result["nodes"], 1):
        label = TOOLS[node["capability"]][0] if node["capability"] in TOOLS else {
            "knowledge":"知识库检索", "quote-brief":"报价答复草稿", "model":"模型回答", "asset":"已发布 Agent", "connector":"注册能力"}[node["capability"]]
        elapsed = str(node["elapsed_ms"])+" ms" if node["elapsed_ms"] is not None else "未启动"
        lines.append(f"**{index}. {label}** · {elapsed}\n" +
                     (node["answer"] if node["status"] in {"completed","partial"} else node.get("error","执行未完成")))
    return "\n\n".join(lines)


def asset_batch(text):
    """Explicit assignment to published assets; each receives only its own task."""
    if not re.match(r"^/parallel\s+@agent:",text,re.I):
        return None
    rest=re.sub(r"^/parallel\s+","",text,count=1,flags=re.I)
    chunks=re.split(r"[；;\n]+(?=\s*@agent:)",rest)
    if not 2<=len(chunks)<=3:
        raise HTTPException(422,"并行 Agent 需要 2 至 3 个 @agent 引用，用分号或换行分隔")
    tasks=[]
    for chunk in chunks:
        match=ASSET_REF.match(chunk.strip())
        if not match:
            raise HTTPException(422,"每个子任务需要独立 Agent 引用")
        question=chunk.strip()[match.end():].strip()
        if not question or "@agent:" in question:
            raise HTTPException(422,"每个 Agent 需要自己的任务")
        tasks.append((match[1],question))
    if len({aid for aid,_ in tasks})!=len(tasks):
        raise HTTPException(422,"并行分支请使用不同 Agent")
    return tasks
