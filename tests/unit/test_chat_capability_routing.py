from types import SimpleNamespace

import pytest

from packages.orchestration.chat_capabilities import _connector_arguments, _skill_mentions, select_capability


@pytest.mark.asyncio
async def test_quote_summary_selects_mcp_then_skill_without_mention():
    assert await select_capability(None, "根据 quote-001 起草客户报价摘要") == {"kind": "quote_brief", "id": "quote-001"}
    assert (await select_capability(None, "请起草报价摘要"))["kind"] == "clarify"
    assert await select_capability(None, "不要起草报价摘要") is None
    assert await select_capability(None, "解释一下如何生成报价摘要") is None
    assert await select_capability(None, "把报价摘要发送给客户") is None


def test_custom_skill_can_match_task_word_order():
    assert _skill_mentions("帮我把简历里的项目经历梳理一下", "简历项目梳理")
    assert not _skill_mentions("帮我梳理会议安排", "简历项目梳理")


def test_registered_connector_extracts_one_schema_valid_business_id():
    tool = SimpleNamespace(capability="get_quote", definition={"schema": {
        "type": "object", "properties": {"quote_id": {"type": "string", "pattern": "^quote-[0-9]+$"}},
        "required": ["quote_id"], "additionalProperties": False,
    }})
    assert _connector_arguments(tool, "用 MCP get_quote 查 quote-001 的报价") == {"quote_id": "quote-001"}
    assert _connector_arguments(tool, "用 MCP get_quote 查 quote-001 和 quote-002") is None
    assert _connector_arguments(tool, '调用 get_quote {"quote_id": "quote-001", "tenant_id": "none"}') is None
