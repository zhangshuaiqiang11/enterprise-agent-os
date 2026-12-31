"""Offline adapters against project components, not proof of live service behavior.

Cases have independent expected values. This module sees only the case input.
"""
from types import SimpleNamespace


def policy(data):
    from packages.security.policy import authorize
    decision = authorize(tuple(data["permissions"]), tuple(data["chain"]),
                         data["action"], data["status"], data["acl"])
    return {"allowed": decision.allowed, "reason": decision.reason}


def tool_policy(data):
    from packages.tooling.policy import allowed_tools, allowed_skills
    user = SimpleNamespace(permissions=tuple(data["permissions"]))
    return {"tools": sorted(allowed_tools(user, data["agent"])),
            "skills": sorted(allowed_skills(user, data["agent"]))}


def retrieval(data):
    from packages.knowledge.retrieval import _hash_embedding, rank
    corpus = [{"id": d["id"], "text": d["text"], "embedding": _hash_embedding(d["text"])}
              for d in data["authorized_corpus"]]
    # The production service applies ACLs before ranking. This suite evaluates
    # ranking only; database ACLs and live embedding models need separate runs.
    rows = rank(data["query"], corpus, top_k=data["k"], query_vector=_hash_embedding(data["query"]))
    return {"retrieved": [r["id"] for r in rows]}


def planner(data):
    from graphlib import CycleError
    from packages.orchestration.planner import Plan, compile_plan, InvalidPlan
    try:
        _, layers = compile_plan(Plan.model_validate({"jobs": data["jobs"]}))
    except (InvalidPlan, CycleError):
        return {"valid": False, "layers": []}
    return {"valid": True, "layers": layers}


def memory_key(data):
    from packages.memory.runtime import MemoryRuntime
    m = MemoryRuntime(None, None)
    return {"distinct": m.cache_key(*data["a"]) != m.cache_key(*data["b"])}


def file_key(data):
    from packages.storage.file_security import build_object_key, FileValidationError
    try:
        build_object_key(*data["parts"])
    except FileValidationError:
        return {"accepted": False}
    return {"accepted": True}


def file_parse(data):
    from packages.storage.file_security import sniff_and_validate, FileValidationError
    try:
        f = sniff_and_validate(data["name"], data["text"].encode(), data["mime"])
    except FileValidationError as exc:
        return {"accepted": False, "code": exc.code}
    return {"accepted": True, "shots": f.metadata.get("shot_count"), "size": f.size_bytes}


def query_plan(data):
    from packages.data_sources.query_plan import parse, Rejected
    try:
        p = parse(data["question"])
    except Rejected as exc:
        return {"accepted": False, "code": exc.code}
    return {"accepted": True, "metric": p.metric.value, "limit": p.limit, "above_cents": p.above_cents}


def queue_claim(data):
    from packages.queue.state import claim_queued_job
    doc = {"state": {"job_status": data["state"], "task_id": "fixture-attempt"}}
    first = claim_queued_job(doc, data["token"])
    second = claim_queued_job(doc, data["token"])
    return {"claimed": first, "duplicate": second, "state": doc["state"]["job_status"]}


PROJECT_ADAPTERS = {f"project_{f.__name__}": f for f in (
    policy, tool_policy, retrieval, planner, memory_key, file_key, file_parse, query_plan, queue_claim)}
