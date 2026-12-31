"""Explicit, deterministic admission of a quotation job from chat.

Never infer resource IDs or a reviewer's consent from an LLM response.
The existing submission endpoint remains the single authority for queue admission.
"""
import re

FIELDS = {
    "项目": "project_id", "月份": "period", "清单": "manifest_file_id", "制度": "policy_file_id",
    "知识源": "knowledge_source_id", "SQL源": "sql_source_id", "审批人": "reviewer", "请求号": "request_key",
}
TEMPLATE = "提交报价分析 项目=项目ID 月份=2026-12 清单=文件ID 制度=文件ID 知识源=数据源ID SQL源=数据源ID 审批人=登录名 请求号=唯一编号"


def parse_submission(text):
    """Return None for ordinary requests; validate a full explicit submit command."""
    prefix = re.match(r"^提交报价分析(?:\s|[：:])", text.strip())
    if prefix is None:
        return None
    pairs = re.split(r"[\s，,；;]+", text.strip()[prefix.end():].strip())
    result = {}
    for pair in pairs:
        if not pair:
            continue
        match = re.fullmatch(r"([^=：:]+)[=：:]([^=：:]+)", pair)
        if match is None or match[1] not in FIELDS or FIELDS[match[1]] in result:
            raise ValueError("请使用完整、无重复的提交字段")
        result[FIELDS[match[1]]] = match[2]
    if set(result) != set(FIELDS.values()):
        raise ValueError("缺少必填提交字段")
    request_key = result.pop("request_key")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", request_key):
        raise ValueError("请求号须为1至80位字母、数字、短横线或下划线")
    return result, request_key
