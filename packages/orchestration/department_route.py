import re
from typing import Any

from packages.department_agents.cases import CASES
from packages.department_agents.catalog import DEPARTMENT_AGENTS


CASE_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_-])("
    r"ONB|PRB|OFF|LEV|EXC|PAY|EXP|CLS|BUD|CASH|CTR|SEAL|DIS|DSP|"
    r"ACC|CHG|INC|QUO|OPP|WIN|PO|AST|BRF|SLA"
    r")-2026-\d{3}(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)

KEYWORD_ROUTES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"入职开办|报到材料|门禁还没办|入职缺件"), "hr-onboarding-pack"),
    (re.compile(r"转正|试用期"), "hr-probation-pack"),
    (re.compile(r"离职|清场|VPN 还开"), "hr-offboarding-sweep"),
    (re.compile(r"请假|客户看稿"), "hr-leave-replan"),
    (re.compile(r"加班申请|外派|例外审批"), "hr-exception-route"),
    (re.compile(r"三单|对账|货款|合同.*发票|发票.*合同"), "fin-three-way-match"),
    (re.compile(r"报销|拆单"), "fin-expense-batch"),
    (re.compile(r"月结|关账"), "fin-close-run"),
    (re.compile(r"超预算|预算说明"), "fin-budget-explain"),
    (re.compile(r"缺钱|资金|回款"), "fin-cash-runway"),
    (re.compile(r"合同改|红线|范本"), "legal-clause-redline"),
    (re.compile(r"盖章|用印"), "legal-seal-packet"),
    (re.compile(r"外发|发给供应商"), "legal-disclosure-review"),
    (re.compile(r"欠款|起诉|组卷"), "legal-dispute-pack"),
    (re.compile(r"僵尸账号|账号复核|离职账号"), "it-access-campaign"),
    (re.compile(r"上线|变更评审|回滚"), "it-change-window"),
    (re.compile(r"故障|值班交接"), "it-incident-command"),
    (re.compile(r"报价成单|打折|折扣权限"), "sales-quote-build"),
    (re.compile(r"商机|停滞"), "sales-stall-rescue"),
    (re.compile(r"赢单|移交交付"), "sales-win-to-delivery"),
    (re.compile(r"下单|供应商资质"), "proc-po-gate"),
    (re.compile(r"资产|笔记本还没还"), "admin-asset-return"),
    (re.compile(r"晨会|今天要拍板"), "exec-morning-brief"),
    (re.compile(r"投诉|客诉|超时限"), "cs-sla-run"),
]


def _cases_by_id() -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in CASES.values():
        grouped.setdefault(row["case_id"].upper(), []).append(row)
    return grouped


CASES_BY_ID = _cases_by_id()


def classify_department(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    match = CASE_ID_RE.search(text)
    if match:
        case_id = match.group().upper()
        rows = CASES_BY_ID.get(case_id) or []
        if len(rows) == 1:
            row = rows[0]
            spec = DEPARTMENT_AGENTS[row["agent_id"]]
            return {
                "intent": "department_job",
                "label": spec["name"],
                "confidence": "high",
                "raw_text": text,
                "reason": "识别到业务单号",
                "suggested_route": "department",
                "slots": {
                    "agent_id": row["agent_id"],
                    "case_id": row["case_id"],
                    "title": row["title"],
                },
                "source": "rule",
            }

    titled = [
        row
        for row in CASES.values()
        if row["title"] and row["title"] in text
    ]
    if len(titled) == 1:
        row = titled[0]
        spec = DEPARTMENT_AGENTS[row["agent_id"]]
        return {
            "intent": "department_job",
            "label": spec["name"],
            "confidence": "high",
            "raw_text": text,
            "reason": "识别到业务单标题",
            "suggested_route": "department",
            "slots": {
                "agent_id": row["agent_id"],
                "case_id": row["case_id"],
                "title": row["title"],
            },
            "source": "rule",
        }

    for pattern, agent_id in KEYWORD_ROUTES:
        if pattern.search(text):
            spec = DEPARTMENT_AGENTS[agent_id]
            return {
                "intent": "department_job",
                "label": spec["name"],
                "confidence": "medium",
                "raw_text": text,
                "reason": "识别到部门作业诉求",
                "suggested_route": "department",
                "slots": {
                    "agent_id": agent_id,
                    "case_id": None,
                    "sample_case": spec["sample_case"],
                },
                "source": "rule",
            }
    return None
