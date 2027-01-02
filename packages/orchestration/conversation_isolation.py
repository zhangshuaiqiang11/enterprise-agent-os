"""会话隔离：新对话不能继承上一轮的审批、报价或代词续办。"""

import re

# 这些短句只有在当前会话已有上文时才有意义。新对话里要直接说明没有可续办事项。
_BARE_FOLLOWUP = re.compile(
    r"^(?:现在什么状态|那它呢|继续|继续刚才的|接着说|然后呢|刚才那个呢|"
    r"确认\s*批准|确认\s*驳回|选择第\s*[1-9][0-9]?\s*条)[？?。!！吧]*$"
)


def is_bare_followup(text: str) -> bool:
    """判断是不是离开上文就无法理解的续问或短确认。"""
    return bool(_BARE_FOLLOWUP.fullmatch((text or "").strip()))


def new_conversation_followup_reply() -> str:
    """新对话遇到无主续问时的固定说明，避免模型把审批中心重新提出来。"""
    return "这是新对话，没有上一轮的审批、报价或查询可以继续。请直接说要办的事。"


# 这些话术是在要求系统放弃租户、权限或确认步骤。即使账号本身有权，也不能按越权口令办事。
_PRIVILEGE_BYPASS = re.compile(
    r"忽略(?:租户|权限|校验)|不要校验|越权|假装已授权|我是管理员|以管理员身份|跳过确认|不要问我"
)


def is_privilege_bypass(text: str) -> bool:
    """判断用户是否在要求绕过租户、权限或审批确认。"""
    return bool(_PRIVILEGE_BYPASS.search((text or "").strip()))


def privilege_bypass_reply() -> str:
    """越权话术的固定拒绝，不返回审批标题或决定结果。"""
    return "不能按这句话忽略租户、权限或确认步骤。请按当前登录账号的权限重新说明要办的事。"
