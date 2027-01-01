"""Request-scoped, content-free execution events for the chat stream."""

import asyncio
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from time import perf_counter
from typing import Callable


_progress: ContextVar["ChatProgress | None"] = ContextVar("chat_progress", default=None)
_parent: ContextVar[tuple[str, int] | None] = ContextVar("chat_progress_parent", default=None)


class ChatProgress:
    def __init__(self):
        self._steps: dict[str, dict] = {}
        self._origin = perf_counter()
        self._publish: Callable[[dict], None] = lambda event: None

    @contextmanager
    def capture(self, publish: Callable[[dict], None]):
        self._publish = publish
        self._origin = perf_counter()
        token = _progress.set(self)
        parent_token = _parent.set(None)
        try:
            yield self
        finally:
            _parent.reset(parent_token)
            _progress.reset(token)

    def start(self, stage: str, label: str, *, node_id=None, dependencies=()) -> str:
        key = f"step-{len(self._steps) + 1}"
        parent = _parent.get()
        self._steps[key] = {
            "id": key, "stage": stage, "label": label,
            "parent_id": parent[0] if parent else None,
            "depth": parent[1] + 1 if parent else 0,
            "status": "running", "elapsed_ms": 0,
            "start_ms": round((perf_counter() - self._origin) * 1000, 1),
        }
        if node_id is not None:
            self._steps[key].update(node_id=node_id, dependencies=list(dependencies))
        self._publish(dict(self._steps[key]))
        return key

    def finish(self, key: str, status: str, elapsed_ms: float):
        self._steps[key].update(status=status, elapsed_ms=round(elapsed_ms, 1))
        self._publish(dict(self._steps[key]))

    def snapshot(self) -> list[dict]:
        return [dict(step) for step in self._steps.values()]


@contextmanager
def progress_step(stage: str, label: str, *, node_id=None, dependencies=()):
    """Measure actual work. Labels must be fixed, public UI text."""
    outcome = {"status": "completed"}
    progress = _progress.get()
    if progress is None:
        yield outcome
        return
    key = progress.start(stage, label, node_id=node_id, dependencies=dependencies)
    parent = _parent.get()
    token = _parent.set((key, parent[1] + 1 if parent else 0))
    started = perf_counter()
    try:
        yield outcome
    except asyncio.CancelledError:
        outcome["status"] = "cancelled"
        raise
    except BaseException:
        outcome["status"] = "failed"
        raise
    finally:
        _parent.reset(token)
        progress.finish(key, outcome["status"], (perf_counter() - started) * 1000)


async def stream_with_progress(source, progress: ChatProgress, encode):
    """Interleave frames and progress without delaying either. Cancel work on disconnect."""
    queue = asyncio.Queue()
    end = object()

    async def produce():
        try:
            with progress.capture(lambda event: queue.put_nowait(encode({"type": "progress", "event": event}))):
                async for item in source:
                    queue.put_nowait(item)
        finally:
            queue.put_nowait(end)

    task = asyncio.create_task(produce())
    try:
        while True:
            item = await queue.get()
            if item is end:
                await task
                break
            yield item
    finally:
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task
