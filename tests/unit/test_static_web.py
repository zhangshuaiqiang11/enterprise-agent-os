from types import SimpleNamespace

import pytest

from packages.orchestration.chat_routing import route_chat
from packages.orchestration.static_web import StaticPage, render_page, requested, simple_3d_demo


@pytest.mark.asyncio
async def test_plain_web_request_selects_native_artifact():
    parsed = await route_chat("写一份 青蛙跳舞的网页。", [], SimpleNamespace(), {})
    assert parsed["capability_selection"]["kind"] == "static_web_page"


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "使用html写一个简单的3D例子特效。",
    "请采用 HTML5 做一个简单的3D演示。",
    "帮我基于HTML制作个3D立方体网页",
])
async def test_3d_html_wording_routes_to_preview_artifact(text):
    parsed = await route_chat(text, [], SimpleNamespace(), {})
    assert parsed["capability_selection"]["kind"] == "static_web_page"


def test_simple_3d_demo_is_self_contained():
    page = simple_3d_demo("使用html写一个简单的3D例子特效。")
    assert page is not None
    result = render_page(page)
    assert "perspective:" in result and "@keyframes turn" in result
    assert result.count('class="face face-') == 6
    assert "<script" not in result


@pytest.mark.parametrize("prompt", [
    "搜索青蛙跳舞的网页",
    "怎么写一个网页",
    "请帮我做一个 Vue 页面",
    "帮我做一个有后端的网页",
])
def test_static_route_keeps_other_requests_out(prompt):
    assert not requested(prompt)


def test_renders_animated_page_with_no_external_resource_policy():
    doc = render_page(StaticPage(title="<青蛙>", body='<main class="frog">🐸</main>',
                                 css="@keyframes dance{to{transform:rotate(10deg)}}"))
    assert "<title>&lt;青蛙&gt;</title>" in doc
    assert "default-src 'none'" in doc
    assert "@keyframes dance" in doc


@pytest.mark.parametrize(("body", "css"), [
    ("<script></script>", ""),
    ('<img src="https://example.com/x">', ""),
    ('<div onclick="go()">跳舞</div>', ""),
    ("<main><div></main>", ""),
    ("<p>青蛙</p>", "</style><script></script>"),
])
def test_rejects_active_or_incomplete_markup(body, css):
    with pytest.raises(ValueError):
        render_page(StaticPage(title="青蛙", body=body, css=css))
