"""Built admin UI -> FastAPI -> PostgreSQL (rolled back) + temporary MinIO object.
Run after npm run build. Set DAY05_BROWSER_PYTHON to a Python with Playwright and local Chrome.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4


def browser():
    from playwright.sync_api import expect, sync_playwright

    origin, token = json.load(sys.stdin)
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome", headless=True)
        page = chrome.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script(
            f"if(location.origin === {json.dumps(origin)}) "
            f"localStorage.setItem('admin_access_token', {json.dumps(token)})"
        )
        page.set_default_timeout(20000)
        page.goto(origin + "/knowledge")
        page.get_by_role("tab", name="数据源目录").click()
        page.get_by_placeholder("数据源名称").fill("外景资料")

        def click(name):
            page.get_by_role("button", name=name, exact=True).click()

        click("登记")
        click("测试连接")
        expect(page.get_by_text("已连接", exact=True)).to_be_visible()
        click("发现结构")
        expect(page.get_by_text("可用", exact=True)).to_be_visible()
        page.get_by_role("tab", name="知识检索").click()
        click("建立索引")
        expect(page.locator(".knowledge small[role=status]")).to_contain_text("已索引", timeout=60000)
        question = page.get_by_placeholder("例如，差旅报销需要哪些凭证？")
        question.fill("差旅报销")
        click("检索")
        expect(page.locator(".excerpt")).to_contain_text("七天内提交车票。 [1]")
        click("核对引用")
        expect(page.get_by_text("已核对当前引用与权限", exact=True)).to_be_visible()
        question.fill("银河系黑洞")
        click("检索")
        expect(page.locator(".excerpt")).to_contain_text("没有足够证据")
        expect(page.locator(".evidence")).to_have_count(0)
        page.get_by_role("tab", name="评估与观测").click()
        page.get_by_placeholder("问题，例如 EOS R50 的有效像素是多少？").fill("差旅报销")
        page.get_by_placeholder("预期原文片段（仅检查是否包含）").fill("七天")
        page.locator(".eval-form .el-select").click()
        page.get_by_role("option", name="外景制度.md · v1 · media").click()
        page.keyboard.press("Escape")
        click("保存到题集 1")
        click("运行第 1 轮（1 题）")
        expect(page.locator(".compare tbody tr")).to_have_count(1)
        page.get_by_text("逐题复盘", exact=False).click()
        click("核对证据并复盘")
        dialog = page.get_by_role("dialog", name="复核这次检索")
        expect(dialog).to_contain_text("七天内提交车票")
        dialog.locator("summary").click()
        expect(dialog.locator("details blockquote")).to_contain_text("外景差旅报销")
        dialog.locator(".el-select").click()
        page.get_by_role("option", name="答案与证据均正确").click()
        dialog.locator("textarea").fill("第 1 页，期限为七天")
        click("保存本次复盘")
        expect(page.get_by_text("逐题复盘", exact=False)).to_contain_text("已标注 1 / 1")

        # Compare the same questions across strategies without carrying over the review.
        page.get_by_text("第 4 轮", exact=True).click()
        strategy = page.get_by_role("combobox", name="检索策略")
        expect(strategy).to_be_enabled()
        page.locator(".el-select").filter(has=strategy).click()
        page.get_by_role("option", name="智能路由 · 关闭图谱").click()
        click("运行第 4 轮（1 题）")
        expect(page.locator(".compare tbody tr")).to_have_count(2)
        expect(page.locator(".run-card").filter(has_text="第 4 轮").locator("summary")).to_contain_text("已标注 0 / 1")
        expect(page.locator(".run-card").filter(has_text="第 1 轮").locator("summary")).to_contain_text("已标注 1 / 1")
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        assert page.locator(".workspace").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert not errors, errors
        chrome.close()


async def main():
    import uvicorn
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    # The disposable browser tenant never writes to an externally configured graph.
    os.environ["NEO4J_URI"] = ""
    from apps.admin_api.main import app
    from packages.database.models import Tenant, User, UserRole
    from packages.database.session import build_database_url, get_db
    from packages.knowledge.retrieval import EMBEDDING_MODEL
    from packages.security.auth import create_access_token
    from packages.services.file_service import FileService
    from packages.services.user_service import UserService
    from packages.storage.object_store import get_object_store

    dist = Path(__file__).resolve().parents[2] / "apps/admin_web/dist"
    app.mount("/assets", StaticFiles(directory=dist / "assets"))
    app.add_api_route("/knowledge", lambda: FileResponse(dist / "index.html"))
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    store = get_object_store()
    key = None
    try:
        async with engine.connect() as conn, conn.begin() as transaction:
            async with AsyncSession(
                bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
            ) as db:
                tid, uid = uuid4().hex, uuid4().hex
                db.add(Tenant(id=tid, name="知识库演练"))
                await db.flush()
                db.add(User(id=uid, tenant_id=tid, username=uid, password_hash="disabled"))
                await db.flush()
                db.add(UserRole(user_id=uid, role_code="iam_admin"))
                await db.commit()
                role = engine.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
                await conn.execute(text(f"SET LOCAL ROLE {role}"))
                user = await UserService(db).get_principal(uid)
                _, version = await FileService(db, store).upload(
                    user,
                    "media",
                    "外景制度.md",
                    "外景差旅报销须在七天内提交车票。".encode(),
                    publish=True,
                )
                key = version.object_key
                await db.commit()
                app.dependency_overrides[get_db] = lambda: db
                config = uvicorn.Config(
                    app, host="127.0.0.1", port=0, lifespan="off", log_level="warning"
                )
                server = uvicorn.Server(config)
                task = asyncio.create_task(server.serve())
                try:
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("Test server did not start")
                        await asyncio.sleep(0.05)
                    port = server.servers[0].sockets[0].getsockname()[1]
                    cmd = os.getenv("DAY05_BROWSER_PYTHON", sys.executable)
                    child = await asyncio.create_subprocess_exec(
                        cmd,
                        __file__,
                        "--browser",
                        stdin=asyncio.subprocess.PIPE,
                    )
                    payload = [f"http://127.0.0.1:{port}", create_access_token(user)]
                    await child.communicate(json.dumps(payload).encode())
                    if child.returncode:
                        raise RuntimeError("Knowledge UI verification failed")
                finally:
                    server.should_exit = True
                    await task
                    app.dependency_overrides.pop(get_db, None)
            await transaction.rollback()
    finally:
        await engine.dispose()
        if key:
            store.delete(key)
    print(
        "PASS Chrome / catalog / index / citation / abstention / evaluation / review / comparison / narrow layout / rollback",
        EMBEDDING_MODEL,
    )


if __name__ == "__main__":
    if "--browser" in sys.argv:
        browser()
    else:
        asyncio.run(main())
