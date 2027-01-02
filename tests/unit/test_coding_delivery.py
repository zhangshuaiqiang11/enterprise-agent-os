import io
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from packages.orchestration.chat_routing import route_chat
from packages.orchestration.coding_intent import plan_coding
from packages.orchestration.coding_project import SourceProject, _validate_delivery, make_source_zip, required_files


@pytest.mark.parametrize(("text", "kind", "data", "frontend", "deploy", "exe"), [
    ("写一份 青蛙跳舞的网页。", "static_html", "none", "html", False, False),
    ("帮我做个库存看板，可以按照仓库筛选", "frontend", "sample", "vue", False, False),
    ("用 React 做一个带筛选的库存看板，暂不部署", "frontend", "sample", "react", False, False),
    ("做一个React项目", "frontend", "sample", "react", False, False),
    ("做一个订单页面，前端用 Vue，登录后可以保存订单，然后部署到服务器", "fullstack", "project_storage", "vue", True, False),
    ("我想让几个仓管每天填库存，经理能看汇总", "fullstack", "project_storage", "vue", False, False),
    ("做个页面展示公司实时库存，数据从公司数据库读取", "fullstack", "enterprise", "vue", False, False),
    ("做一个库存看板，有登录和上传界面，只做前端，使用样例数据", "frontend", "sample", "vue", False, False),
    ("写一个带筛选的 HTML 页面，数据只存在本地", "frontend", "browser_local", "html", False, False),
    ("只做后端", None, None, None, None, None),
    ("写一个商品 API，只做后端", "backend", "project_storage", "none", False, False),
    ("做一个 Vue 筛选组件", "component", "sample", "vue", False, False),
    ("做一个批量重命名的 Python 桌面工具，给 Windows 的 .exe", "desktop", "none", "none", False, True),
    ("把刚才的项目部署到测试环境", "deploy_existing", "none", "none", True, False),
    ("查询公司数据库的库存", None, None, None, None, None),
    ("如何部署一个 React 项目？", None, None, None, None, None),
])
def test_coding_plan(text, kind, data, frontend, deploy, exe):
    plan = plan_coding(text)
    if kind is None:
        assert plan is None
        return
    assert plan is not None
    assert (plan.kind, plan.data, plan.frontend, plan.deployment_requested, plan.binary_requested) == (
        kind, data, frontend, deploy, exe,
    )


@pytest.mark.asyncio
async def test_workbench_routes_fullstack_with_company_data_to_coding():
    result = await route_chat("做一个网页，读取公司现有的数据库并展示库存。", [], SimpleNamespace(), {})
    selected = result["capability_selection"]
    assert selected["kind"] == "coding_project"
    assert selected["plan"]["data"] == "enterprise"
    assert selected["plan"]["kind"] == "fullstack"


def test_fullstack_archive_requires_frontend_reference_to_api_contract():
    plan = plan_coding("做一个 Vue 网页，登录后能保存订单")
    contents = {path: "# 实例" for path in required_files(plan)}
    contents.update({
        "contracts/openapi.json": '{"paths":{"/api/orders":{"get":{}}}}',
        "frontend/package.json": '{"name":"orders"}',
        "frontend/src/api.ts": "export const list = () => fetch('/api/orders')",
    })
    bundle = SourceProject(files=[{"path": path, "content": content} for path, content in contents.items()])
    assert _validate_delivery(plan, bundle) == contents
    with ZipFile(io.BytesIO(make_source_zip(bundle))) as archive:
        assert set(archive.namelist()) == set(contents)
        assert "/api/orders" in archive.read("frontend/src/api.ts").decode()
    next(item for item in bundle.files if item.path == "frontend/src/api.ts").content = "export const list = () => []"
    with pytest.raises(ValueError, match="API contract"):
        _validate_delivery(plan, bundle)


@pytest.mark.parametrize("path", ["../main.py", "C:\\main.py", "src/../main.py", "/main.py", "CON.py", "secrets/.env", "build.exe"])
def test_bad_archive_paths_are_rejected(path):
    bundle = SourceProject(files=[{"path": path, "content": "x"}])
    with pytest.raises(ValueError):
        make_source_zip(bundle)
