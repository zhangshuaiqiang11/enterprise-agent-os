"""Day05/06 隔离故障演练。运行 uv run python -m scripts.labs.day05_06_e2e。

真实 API、Postgres、MinIO、独立 Redis 和 Worker。只对本次创建的
Worker 注入故障，只回收本次命名空间的沙箱与测试数据。
"""
import asyncio
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from uuid import uuid4

import httpx
from opensandbox import SandboxManager

from packages.sandbox.opensandbox_runtime import connection_config
from packages.sandbox.reclaim import audit_tags, matching_ids, reclaim
from scripts.labs.day05_05_e2e import (
    ROOT,
    cleanup,
    create_runs,
    expect,
    free_port,
    wait_http,
)


def worker_main():
    """仅子进程使用。首个创建回执丢失、首次销毁失败，后续恢复正常。"""
    from packages.queue.celery_app import celery_app
    from packages.sandbox import opensandbox_runtime as runtime

    if os.environ["LAB_FAILURE_MODE"] == "slow":
        runtime.AUDIT_CODE = "import time\ntime.sleep(15)\n" + runtime.AUDIT_CODE
    elif os.environ["LAB_FAILURE_MODE"] == "normal":
        # 与普通容器探测同一个临时 Redis，禁止出站时测试才能继续。
        address = os.environ["LAB_REDIS_IP"]
        runtime.AUDIT_CODE = f"""
import socket
try:
    client = socket.create_connection(({address!r}, 6379), 2)
except OSError:
    pass
else:
    client.close()
    raise RuntimeError("unexpected outbound connection")
""" + runtime.AUDIT_CODE
    elif os.environ["LAB_FAILURE_MODE"] == "lost_response":
        original = runtime.Sandbox.create
        count = 0

        async def create(*args, **kwargs):
            nonlocal count
            box = await original(*args, **kwargs)
            count += 1
            if count == 1:
                # 服务端实例存在，Worker 只收到超时异常。
                await box.close()
                raise TimeoutError("injected missing create response")
            if count == 2:
                async def fail_destroy():
                    await box.close()
                    raise TimeoutError("injected missing delete response")
                box.destroy = fail_destroy
            return box

        runtime.Sandbox.create = create
    celery_app.worker_main(["worker", "--pool=solo", "--concurrency=1", "--loglevel=WARNING"])


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


async def verify_cleanup(namespace, *, emergency=False):
    tags = {"app": "enterprise-agent-os", "lesson": "day05-06", "namespace": namespace}
    async with await SandboxManager.create(connection_config=connection_config()) as manager:
        pending = await matching_ids(manager, tags)
        if emergency:
            for sid in pending:
                info = await manager.get_sandbox_info(sid)
                meta = info.metadata
                await reclaim(audit_tags(namespace, meta["run_id"], meta["task_id"]), sid)
        else:
            assert not pending, f"unexpected sandbox count: {len(pending)}"


def main():
    for key in ("LAB_ADVISOR_PASSWORD", "LAB_SHANGHAI_PASSWORD", "OPEN_SANDBOX_API_KEY"):
        if not os.getenv(key):
            raise RuntimeError(f"{key} is required")
    namespace = "day0506-" + uuid4().hex[:12]
    redis_port, api_port = free_port(), free_port()
    env = {**os.environ, "AUDIT_QUEUE_NAMESPACE": namespace,
           "CELERY_BROKER_URL": f"redis://127.0.0.1:{redis_port}/0"}
    with ExitStack() as stack:
        subprocess.run(["docker", "run", "-d", "--rm", "--name", namespace,
                        "-p", f"127.0.0.1:{redis_port}:6379", "redis:7"],
                       check=True, stdout=subprocess.DEVNULL)
        stack.callback(subprocess.run, ["docker", "rm", "-f", namespace],
                       stdout=subprocess.DEVNULL, check=True)
        address = subprocess.check_output([
            "docker", "inspect", "--format", "{{.NetworkSettings.Networks.bridge.IPAddress}}", namespace,
        ], text=True).strip()
        assert address
        env["LAB_REDIS_IP"] = address
        subprocess.run(["docker", "run", "--rm", "python:3.12-slim", "python", "-c",
                        f"import socket; socket.create_connection(({address!r}, 6379), 2).close()"],
                       check=True)
        runs = [uuid4().hex for _ in range(4)]
        files = []
        stack.callback(lambda: asyncio.run(cleanup(runs, files)))
        stack.callback(lambda: asyncio.run(verify_cleanup(namespace, emergency=True)))

        def start(module, *args, mode="normal"):
            process = subprocess.Popen(
                [sys.executable, "-m", module, *args], cwd=ROOT,
                env={**env, "LAB_FAILURE_MODE": mode}, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            stack.callback(stop, process)
            return process

        start("uvicorn", "apps.admin_api.main:app", "--host", "127.0.0.1", "--port", str(api_port))
        client = stack.enter_context(httpx.Client(
            base_url=f"http://127.0.0.1:{api_port}", timeout=20, trust_env=False,
        ))
        wait_http(client, "/health")

        def login(name, key):
            token = expect(client.post("/api/v1/auth/login", json={
                "username": name, "password": os.environ[key],
            }), 200)["access_token"]
            return {"Authorization": f"Bearer {token}"}

        owner = login("advisor", "LAB_ADVISOR_PASSWORD")
        other = login("shanghai", "LAB_SHANGHAI_PASSWORD")
        user = expect(client.get("/api/v1/auth/me", headers=owner), 200)["user"]
        assert user["tenant_id"] != expect(client.get("/api/v1/auth/me", headers=other), 200)["user"]["tenant_id"]
        asyncio.run(create_runs(user, runs))
        upload = expect(client.post("/api/v1/files", headers=owner,
            data={"project_id": namespace, "publish": "true"},
            files={"file": ("test.txt", "镜头01 测试\n镜头02 测试\n".encode(), "text/plain")}), 201)
        files.append(upload["id"])
        for rid in runs:
            expect(client.post("/api/v1/files/bindings", headers=owner,
                               json={"run_id": rid, "file_id": upload["id"]}), 201)

        def url(rid):
            return f"/api/v1/files/bindings/{rid}/sandbox-audit"

        def post(rid, action="", task=None, *, key=None, status=202, who=owner):
            headers = {**who, "Idempotency-Key": key} if key else who
            return expect(client.post(url(rid) + action, headers=headers,
                                      json={"task_id": task} if task else None), status)

        def events(rid):
            doc = expect(client.get(f"/api/v1/studio/{rid}", headers=owner), 200)
            return [e["kind"] for e in doc["events"]]

        def wait(rid, target):
            deadline = time.monotonic() + 120
            while True:
                job = expect(client.get(url(rid), headers=owner), 200)
                if job["status"] == target or target in events(rid):
                    return job
                if job["status"] in {"completed", "failed", "cancelled", "denied"} or time.monotonic() > deadline:
                    raise AssertionError((target, job["status"], job["error_code"], events(rid)))
                time.sleep(.4)

        first, cancel_run, crash_run, lost_run = runs
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: post(first, key=namespace), range(2)))
        old = responses[0]["task_id"]
        assert old == responses[1]["task_id"] and sum(r["replayed"] for r in responses) == 1
        post(cancel_run, key=namespace, status=409)
        post(first, "/cancel", old, who=other, status=404)
        assert post(first, "/cancel", old)["status"] == "cancelled"
        again = post(first, "/retry", old, key=namespace + "-retry")
        assert again["attempt"] == 2 and again["task_id"] != old
        assert post(first, "/retry", old, key=namespace + "-retry")["replayed"]
        post(first, "/cancel", old, status=409)
        post(first, "/cancel", again["task_id"])
        print("PASS | concurrent replay, key conflict, tenant denial, queued cancel, retry, stale control", flush=True)

        worker = start("scripts.labs.day05_06_e2e", "worker", mode="slow")
        task = post(cancel_run)["task_id"]
        wait(cancel_run, "sandbox.command.start")
        assert post(cancel_run, "/cancel", task)["status"] == "cancelling"
        assert wait(cancel_run, "cancelled")["report"] is None
        asyncio.run(verify_cleanup(namespace))
        print("PASS | running cancel, no report, no sandbox left", flush=True)

        task = post(crash_run)["task_id"]
        wait(crash_run, "sandbox.command.start")
        worker.kill()
        worker.wait(timeout=5)
        replacement = start("scripts.labs.day05_06_e2e", "worker")
        recovered = wait(crash_run, "completed")
        assert recovered["task_id"] != task and recovered["attempt"] == 2
        assert recovered["report"]["total_shots"] == 2
        assert "job.cleanup.pending" in events(crash_run)
        asyncio.run(verify_cleanup(namespace))
        print("PASS | worker SIGKILL, lease expiry, orphan reclaimed, new attempt completed", flush=True)
        print("PASS | temporary Redis reachable on Docker bridge, blocked inside sandbox", flush=True)
        stop(replacement)

        start("scripts.labs.day05_06_e2e", "worker", mode="lost_response")
        post(lost_run)
        recovered = wait(lost_run, "completed")
        assert recovered["attempt"] == 2 and recovered["report"]["all_verified"]
        assert {"sandbox.create.timeout", "sandbox.cleanup.failed"} <= set(events(lost_run))
        asyncio.run(verify_cleanup(namespace))
        print("PASS | lost create response, failed destroy, report retained, zero test sandboxes", flush=True)
    print("PASS | isolated processes, temporary Redis, rows and objects cleaned up")


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        worker_main()
    else:
        main()
