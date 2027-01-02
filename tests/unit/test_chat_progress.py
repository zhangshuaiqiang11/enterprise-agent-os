import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from packages.orchestration.chat_progress import ChatProgress, progress_step, stream_with_progress

pytestmark = pytest.mark.unit


def decode(frame):
    return json.loads(frame.removeprefix("data: ").strip())


async def test_progress_tracks_parallel_children_and_failures():
    progress = ChatProgress()
    events = []

    async def child(fail=False):
        with progress_step("subagent", "执行子代理"):
            await asyncio.sleep(0.01)
            if fail:
                raise ValueError("private upstream detail")

    with progress.capture(events.append):
        with progress_step("business", "处理业务请求"):
            results = await asyncio.gather(child(), child(True), return_exceptions=True)
    assert isinstance(results[1], ValueError)
    steps = progress.snapshot()
    assert [step["status"] for step in steps] == ["completed", "completed", "failed"]
    assert [step["parent_id"] for step in steps] == [None, "step-1", "step-1"]
    assert [step["depth"] for step in steps] == [0, 1, 1]
    assert all(step["elapsed_ms"] > 0 for step in steps)
    assert all(step["start_ms"] >= 0 for step in steps)
    assert steps[1]["start_ms"] <= steps[2]["start_ms"]
    assert steps[2]["start_ms"] < steps[1]["start_ms"] + steps[1]["elapsed_ms"]
    assert "private upstream detail" not in json.dumps(events)


async def test_stream_disconnect_cancels_work_and_preserves_status():
    progress = ChatProgress()
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def source():
        with progress_step("mcp.call", "调用 MCP 工具"):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        yield "unreachable"

    stream = stream_with_progress(source(), progress, lambda event: json.dumps(event))
    first = json.loads(await anext(stream))
    assert first["event"]["status"] == "running"
    await entered.wait()
    await stream.aclose()
    assert stopped.is_set()
    assert progress.snapshot()[0]["status"] == "cancelled"


async def test_chat_stream_publishes_real_mcp_lifecycle_before_result(monkeypatch):
    from apps.admin_api.routers import studio
    from packages.security import mcp_token
    from packages.tooling import client as mcp

    entered = asyncio.Event()
    release = asyncio.Event()
    saved = []

    class FakeClient:
        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(name="get_case_review")])

        async def call_tool(self, name, arguments):
            entered.set()
            await release.wait()
            return SimpleNamespace(isError=False, structuredContent={"review_id": "review-001"})

    @asynccontextmanager
    async def connect(*args, **kwargs):
        yield FakeClient()

    async def history(*args):
        return [], None

    async def intent(*args, **kwargs):
        return {"intent": "review"}

    async def attach(*args):
        pass

    async def reply(parsed, history, user, request, memory=None):
        result = await studio._studio_mcp(user, "secure-review", "get_case_review", {"review_id": "review-001"})
        return result["review_id"], {"source": "mcp"}

    async def save(*args):
        saved.append(args[5])
        return "run-test"

    monkeypatch.setattr(studio, "chat_context", history)
    monkeypatch.setattr(studio, "detect_chat_intent", intent)
    monkeypatch.setattr(studio, "attach_review_confirmation", attach)
    monkeypatch.setattr(studio, "reply_chat", reply)
    monkeypatch.setattr(studio, "save_chat", save)
    monkeypatch.setattr(mcp_token, "create_mcp_token", lambda *a, **kw: "private-token")
    monkeypatch.setattr(mcp, "connect_mcp", connect)
    user = SimpleNamespace(username="test", user_id="u", tenant_id="t", roles=(), permissions=())
    response = await studio.general_chat_stream(studio.IntentBody(text="查询 review-001"), SimpleNamespace(), user)
    stream = response.body_iterator
    frames = []
    while True:
        frame = decode(await anext(stream))
        frames.append(frame)
        if frame.get("event", {}).get("stage") == "mcp.call" and frame["event"]["status"] == "running":
            break
    await entered.wait()
    assert not saved
    assert not any(item["type"] == "done" for item in frames)
    release.set()
    frames.extend([decode(frame) async for frame in stream])
    progress = [item["event"] for item in frames if item["type"] == "progress"]
    assert [(item["stage"], item["status"]) for item in progress if item["stage"] in {"mcp.connect", "tool.discovery", "mcp.call"}] == [
        ("mcp.connect", "running"), ("mcp.connect", "completed"),
        ("tool.discovery", "running"), ("tool.discovery", "completed"),
        ("mcp.call", "running"), ("mcp.call", "completed"),
    ]
    assert frames[-1]["type"] == "done"
    assert saved[0]["progress"][-1]["stage"] == "result"
    assert all(item["status"] == "completed" for item in saved[0]["progress"])
    assert "private-token" not in json.dumps(frames)


def test_progress_preserves_scheduler_dependencies():
    progress = ChatProgress()
    events = []
    with progress.capture(events.append):
        with progress_step("subagent", "报价", node_id="n1"):
            pass
        with progress_step("subagent", "草稿", node_id="n2", dependencies=("n1",)):
            pass
    assert events[2]["node_id"] == "n2"
    assert events[2]["dependencies"] == ["n1"]
    assert events[3]["dependencies"] == ["n1"]
