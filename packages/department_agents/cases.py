from typing import Any


def _case(
    tenant_id: str,
    agent_id: str,
    case_id: str,
    title: str,
    systems: dict[str, Any],
    pending: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "case_id": case_id,
        "title": title,
        "systems": systems,
        "pending": pending or [],
    }


_ROWS = [
    _case(
        "shenzhen",
        "hr-onboarding-pack",
        "ONB-2026-001",
        "林晓周一入职专利工程师",
        {
            "hr": {"employee_id": "E-1001", "role": "专利工程师"},
            "it": {"employee_id": "E-1001", "mailbox": "ready", "laptop": "ready"},
            "admin": {"employee_id": "E-1001", "badge": "ready"},
        },
    ),
    _case(
        "shenzhen",
        "hr-onboarding-pack",
        "ONB-2026-002",
        "周宁入职，门禁还没办",
        {
            "hr": {"employee_id": "E-1002", "role": "流程专员"},
            "it": {"employee_id": "E-1002", "mailbox": "ready", "laptop": "ready"},
            "admin": {"employee_id": "E-1002", "badge": "pending"},
        },
        [{"item": "门禁卡", "owner": "行政", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "hr-onboarding-pack",
        "ONB-2026-003",
        "赵琪入职，IT 系统没返回",
        {
            "hr": {"employee_id": "E-1003", "role": "翻译"},
            "admin": {"employee_id": "E-1003", "badge": "ready"},
        },
    ),
    _case(
        "shenzhen",
        "hr-probation-pack",
        "PRB-2026-001",
        "小王试用期材料已齐",
        {
            "hr": {"employee_id": "E-2001", "days_left": 10},
            "review": {"employee_id": "E-2001", "score": "达标"},
            "project": {"employee_id": "E-2001", "delivery": "按期"},
        },
    ),
    _case(
        "shenzhen",
        "hr-probation-pack",
        "PRB-2026-002",
        "小陈转正还缺导师意见",
        {
            "hr": {"employee_id": "E-2002", "days_left": 6},
            "review": {"employee_id": "E-2002", "score": "待导师签字"},
            "project": {"employee_id": "E-2002", "delivery": "按期"},
        },
        [{"item": "导师意见", "owner": "直属主管", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "hr-offboarding-sweep",
        "OFF-2026-001",
        "小李离职手续已清完",
        {
            "hr": {"employee_id": "E-3001", "status": "leaving"},
            "it": {"employee_id": "E-3001", "account": "closed", "vpn": "closed"},
            "admin": {"employee_id": "E-3001", "laptop": "returned", "badge": "returned"},
        },
    ),
    _case(
        "shenzhen",
        "hr-offboarding-sweep",
        "OFF-2026-002",
        "小吴离职，VPN 还开着",
        {
            "hr": {"employee_id": "E-3002", "status": "leaving"},
            "it": {"employee_id": "E-3002", "account": "closed", "vpn": "open"},
            "admin": {"employee_id": "E-3002", "laptop": "returned", "badge": "returned"},
        },
        [{"item": "关闭 VPN", "owner": "IT", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "hr-leave-replan",
        "LEV-2026-001",
        "设计师请假未撞客户看稿",
        {
            "leave": {"employee_id": "E-4001", "days": "下周一至周二"},
            "schedule": {"employee_id": "E-4001", "conflict": "无"},
        },
    ),
    _case(
        "shenzhen",
        "hr-leave-replan",
        "LEV-2026-002",
        "设计师请假撞上客户看稿",
        {
            "leave": {"employee_id": "E-4002", "days": "下周三至周五"},
            "schedule": {"employee_id": "E-4002", "conflict": "客户看稿"},
        },
        [
            {"item": "方案A 改到下下周", "owner": "主管", "status": "待选"},
            {"item": "方案B 同事顶班看稿", "owner": "主管", "status": "待选"},
            {"item": "方案C 先交主视觉、细节后补", "owner": "主管", "status": "待选"},
        ],
    ),
    _case(
        "shenzhen",
        "hr-exception-route",
        "EXC-2026-001",
        "周末加班申请材料已齐",
        {
            "request": {"policy_code": "OT-01", "proof": "项目上线通知"},
            "policy": {"code": "OT-01", "need_proof": True},
        },
    ),
    _case(
        "shenzhen",
        "hr-exception-route",
        "EXC-2026-002",
        "临时外派还缺出差证明",
        {
            "request": {"policy_code": "TR-02", "proof": ""},
            "policy": {"code": "TR-02", "need_proof": True},
        },
        [{"item": "客户现场邀请函", "owner": "申请人", "status": "已退回补件"}],
    ),
    _case(
        "shenzhen",
        "fin-three-way-match",
        "PAY-2026-001",
        "镜头供应商本月货款三单一致",
        {
            "contract": {"amount": 12000, "qty": 10, "tax": "13%"},
            "receipt": {"qty": 10},
            "invoice": {"amount": 12000, "qty": 10, "tax": "13%"},
        },
    ),
    _case(
        "shenzhen",
        "fin-three-way-match",
        "PAY-2026-002",
        "灯具供应商发票金额高于合同",
        {
            "contract": {"amount": 12000, "qty": 10, "tax": "13%"},
            "receipt": {"qty": 10},
            "invoice": {"amount": 12800, "qty": 10, "tax": "13%"},
        },
    ),
    _case(
        "shenzhen",
        "fin-three-way-match",
        "PAY-2026-003",
        "支架供应商发票未到",
        {
            "contract": {"amount": 8600, "qty": 4, "tax": "13%"},
            "receipt": {"qty": 4},
        },
    ),
    _case(
        "shenzhen",
        "fin-expense-batch",
        "EXP-2026-001",
        "市场部本周报销均在标准内",
        {
            "batch": {"limit_code": "MEAL-100", "over_limit": 0, "split": 0},
            "policy": {"code": "MEAL-100", "meal_limit": 100},
        },
    ),
    _case(
        "shenzhen",
        "fin-expense-batch",
        "EXP-2026-002",
        "销售把一笔餐费拆成两张",
        {
            "batch": {"limit_code": "MEAL-100", "over_limit": 0, "split": 1},
            "policy": {"code": "MEAL-100", "meal_limit": 100},
        },
        [{"item": "拆单报销 2 张", "owner": "报销人", "status": "已打回"}],
    ),
    _case(
        "shenzhen",
        "fin-close-run",
        "CLS-2026-001",
        "12 月账凭证、银行和部门交表已齐",
        {
            "ledger": {"period": "2026-12", "vouchers": "done"},
            "bank": {"period": "2026-12", "reconcile": "done"},
            "departments": {"period": "2026-12", "submit": "done"},
        },
    ),
    _case(
        "shenzhen",
        "fin-close-run",
        "CLS-2026-002",
        "12 月账还在等市场部交表",
        {
            "ledger": {"period": "2026-12", "vouchers": "done"},
            "bank": {"period": "2026-12", "reconcile": "done"},
            "departments": {"period": "2026-12", "submit": "market-missing"},
        },
        [{"item": "市场部费用明细", "owner": "市场部", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "fin-budget-explain",
        "BUD-2026-001",
        "市场部超支已拆清并收到解释",
        {
            "budget": {"dept": "市场部", "amount": 200000},
            "actual": {"dept": "市场部", "amount": 280000, "item": "活动费"},
            "explain": {"dept": "市场部", "reason": "春季展会追加"},
        },
    ),
    _case(
        "shenzhen",
        "fin-budget-explain",
        "BUD-2026-002",
        "销售部超支还没交解释",
        {
            "budget": {"dept": "销售部", "amount": 150000},
            "actual": {"dept": "销售部", "amount": 191000, "item": "差旅费"},
            "explain": {"dept": "销售部", "reason": ""},
        },
        [{"item": "超支解释", "owner": "销售部负责人", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "fin-cash-runway",
        "CASH-2026-001",
        "未来两周回款能覆盖应付",
        {
            "bank": {"as_of": "2026-12-31", "balance": 860000},
            "receivable": {"as_of": "2026-12-31", "due_14d": 240000},
            "payable": {"due_14d": 180000},
        },
    ),
    _case(
        "shenzhen",
        "fin-cash-runway",
        "CASH-2026-002",
        "下周三可能不够付供应商",
        {
            "bank": {"as_of": "2026-12-31", "balance": 90000},
            "receivable": {"as_of": "2026-12-31", "due_14d": 40000},
            "payable": {"due_14d": 210000},
        },
        [{"item": "催收客户 A 回款", "owner": "销售", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "legal-clause-redline",
        "CTR-2026-001",
        "客户合同与范本关键条款一致",
        {
            "draft": {"contract_id": "C-11", "payment": "验收后30天", "ip": "归委托方"},
            "template": {"contract_id": "C-11", "payment": "验收后30天", "ip": "归委托方"},
        },
    ),
    _case(
        "shenzhen",
        "legal-clause-redline",
        "CTR-2026-002",
        "客户把付款改成验收后90天",
        {
            "draft": {"contract_id": "C-12", "payment": "验收后90天", "ip": "归委托方"},
            "template": {"contract_id": "C-12", "payment": "验收后30天", "ip": "归委托方"},
        },
        [{"item": "建议改回：验收后30天付款", "owner": "法务", "status": "待审红线稿"}],
    ),
    _case(
        "shenzhen",
        "legal-seal-packet",
        "SEAL-2026-001",
        "合同章申请材料齐全",
        {
            "request": {"contract_id": "C-21", "seal_type": "合同章"},
            "contract": {"contract_id": "C-21", "amount": 80000},
            "auth": {"seal_type": "合同章", "limit": 200000},
        },
    ),
    _case(
        "shenzhen",
        "legal-seal-packet",
        "SEAL-2026-002",
        "申请盖公章但授权只有合同章",
        {
            "request": {"contract_id": "C-22", "seal_type": "公章"},
            "contract": {"contract_id": "C-22", "amount": 80000},
            "auth": {"seal_type": "合同章", "limit": 200000},
        },
    ),
    _case(
        "shenzhen",
        "legal-disclosure-review",
        "DIS-2026-001",
        "交底书可发给已授权供应商",
        {
            "file": {"file_id": "F-31", "level": "内部"},
            "grant": {"file_id": "F-31", "receiver_id": "V-09"},
            "receiver": {"receiver_id": "V-09", "allowlist": True},
        },
    ),
    _case(
        "shenzhen",
        "legal-disclosure-review",
        "DIS-2026-002",
        "接收方不在授权名单",
        {
            "file": {"file_id": "F-32", "level": "秘密"},
            "grant": {"file_id": "F-32", "receiver_id": "V-10"},
            "receiver": {"receiver_id": "V-99", "allowlist": False},
        },
    ),
    _case(
        "shenzhen",
        "legal-dispute-pack",
        "DSP-2026-001",
        "欠款争议证据已齐",
        {
            "claim": {"contract_id": "C-41", "amount": 56000},
            "contract": {"contract_id": "C-41", "signed": True},
            "evidence": {"invoice": True, "reminders": 2, "days_left": 86},
        },
    ),
    _case(
        "shenzhen",
        "legal-dispute-pack",
        "DSP-2026-002",
        "欠款争议还缺催款记录",
        {
            "claim": {"contract_id": "C-42", "amount": 56000},
            "contract": {"contract_id": "C-42", "signed": True},
            "evidence": {"invoice": True, "reminders": 0, "days_left": 21},
        },
        [{"item": "催款记录", "owner": "销售", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "it-access-campaign",
        "ACC-2026-001",
        "本季问题账号已全部确认",
        {
            "directory": {"as_of": "2026-12-31", "stale": 0, "orphan": 0},
            "hr": {"as_of": "2026-12-31", "leavers_open": 0},
        },
    ),
    _case(
        "shenzhen",
        "it-access-campaign",
        "ACC-2026-002",
        "流程部还有离职账号未确认",
        {
            "directory": {"as_of": "2026-12-31", "stale": 3, "orphan": 1},
            "hr": {"as_of": "2026-12-31", "leavers_open": 1},
        },
        [{"item": "流程部离职账号确认单", "owner": "流程部主管", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "it-change-window",
        "CHG-2026-001",
        "今晚升级材料和回滚步骤已齐",
        {
            "change": {"change_id": "CHG-88", "system": "案件流程台"},
            "window": {"allowed": True, "time": "22:00-24:00"},
            "rollback": {"change_id": "CHG-88", "steps": "切回上一版本"},
        },
    ),
    _case(
        "shenzhen",
        "it-change-window",
        "CHG-2026-002",
        "今晚升级没有回滚步骤",
        {
            "change": {"change_id": "CHG-89", "system": "案件流程台"},
            "window": {"allowed": True, "time": "22:00-24:00"},
            "rollback": {"change_id": "CHG-89", "steps": ""},
        },
        [{"item": "补回滚步骤", "owner": "变更申请人", "status": "已退回"}],
    ),
    _case(
        "shenzhen",
        "it-incident-command",
        "INC-2026-001",
        "流程台故障已定位并写好交接",
        {
            "incident": {"incident_id": "INC-17", "impact": "提交案件失败"},
            "timeline": {"incident_id": "INC-17", "next": "观察 30 分钟"},
        },
    ),
    _case(
        "shenzhen",
        "it-incident-command",
        "INC-2026-002",
        "流程台仍在故障，下一班需继续盯",
        {
            "incident": {"incident_id": "INC-18", "impact": "提交案件失败"},
            "timeline": {"incident_id": "INC-18", "next": "等待存储恢复"},
        },
        [{"item": "下一班先核对存储恢复", "owner": "下一值班", "status": "待交接"}],
    ),
    _case(
        "shenzhen",
        "sales-quote-build",
        "QUO-2026-001",
        "客户询价在销售折扣权限内",
        {
            "request": {"sku": "CAM-01", "seller_id": "S-01", "discount": 0.95},
            "pricebook": {"sku": "CAM-01", "list_price": 5000},
            "authority": {"seller_id": "S-01", "max_discount": 0.95},
        },
    ),
    _case(
        "shenzhen",
        "sales-quote-build",
        "QUO-2026-002",
        "销售想打八折但权限只到九五折",
        {
            "request": {"sku": "CAM-01", "seller_id": "S-02", "discount": 0.80},
            "pricebook": {"sku": "CAM-01", "list_price": 5000},
            "authority": {"seller_id": "S-02", "max_discount": 0.95},
        },
        [{"item": "八折特批", "owner": "销售经理", "status": "待特批"}],
    ),
    _case(
        "shenzhen",
        "sales-stall-rescue",
        "OPP-2026-001",
        "商机本周有跟进，未停滞",
        {
            "opportunity": {"opp_id": "O-51", "stage": "方案报价", "idle_days": 3},
            "followups": {"opp_id": "O-51", "last": "客户确认下周看方案"},
        },
    ),
    _case(
        "shenzhen",
        "sales-stall-rescue",
        "OPP-2026-002",
        "商机在方案报价停了 20 天",
        {
            "opportunity": {"opp_id": "O-52", "stage": "方案报价", "idle_days": 20},
            "followups": {"opp_id": "O-52", "last": "客户说内部还在比价"},
        },
        [{"item": "回访并补一页交期说明", "owner": "客户经理", "status": "待确认跟进稿"}],
    ),
    _case(
        "shenzhen",
        "sales-win-to-delivery",
        "WIN-2026-001",
        "赢单移交资料已齐",
        {
            "contract": {"contract_id": "C-61", "scope": "棚拍两天"},
            "handover": {"contract_id": "C-61", "contact": "王经理", "open_items": 0},
        },
    ),
    _case(
        "shenzhen",
        "sales-win-to-delivery",
        "WIN-2026-002",
        "合同签了但客户接口人没写",
        {
            "contract": {"contract_id": "C-62", "scope": "棚拍两天"},
            "handover": {"contract_id": "C-62", "contact": "", "open_items": 1},
        },
        [{"item": "客户接口人", "owner": "销售", "status": "已退回补件"}],
    ),
    _case(
        "shenzhen",
        "proc-po-gate",
        "PO-2026-001",
        "供应商资质和合同都有效",
        {
            "order": {"vendor_id": "V-71", "amount": 18000},
            "vendor": {"vendor_id": "V-71", "license": "有效", "blacklisted": False},
            "contract": {"vendor_id": "V-71", "valid": True},
        },
    ),
    _case(
        "shenzhen",
        "proc-po-gate",
        "PO-2026-002",
        "供应商许可证下周到期",
        {
            "order": {"vendor_id": "V-72", "amount": 18000},
            "vendor": {"vendor_id": "V-72", "license": "7天后到期", "blacklisted": False},
            "contract": {"vendor_id": "V-72", "valid": True},
        },
        [{"item": "先办资质续期，否则拦单", "owner": "采购", "status": "已拦住"}],
    ),
    _case(
        "shenzhen",
        "admin-asset-return",
        "AST-2026-001",
        "调岗员工资产已还清",
        {
            "ledger": {"employee_id": "E-8001", "laptop": "returned", "badge": "returned"},
            "hr": {"employee_id": "E-8001", "status": "transferred"},
        },
    ),
    _case(
        "shenzhen",
        "admin-asset-return",
        "AST-2026-002",
        "调去上海的员工笔记本还没还",
        {
            "ledger": {"employee_id": "E-8002", "laptop": "outstanding", "badge": "returned"},
            "hr": {"employee_id": "E-8002", "status": "transferred"},
        },
        [{"item": "归还笔记本", "owner": "员工本人", "status": "已催办"}],
    ),
    _case(
        "shenzhen",
        "exec-morning-brief",
        "BRF-2026-001",
        "今日无逾期审批、无超预算、无合同到期",
        {
            "approvals": {"as_of": "2026-12-31", "overdue": 0},
            "budget": {"as_of": "2026-12-31", "over": 0},
            "contracts": {"as_of": "2026-12-31", "expiring": 0},
        },
    ),
    _case(
        "shenzhen",
        "exec-morning-brief",
        "BRF-2026-002",
        "今日有超预算和合同到期要拍板",
        {
            "approvals": {"as_of": "2026-12-31", "overdue": 1},
            "budget": {"as_of": "2026-12-31", "over": 1},
            "contracts": {"as_of": "2026-12-31", "expiring": 2},
        },
        [
            {"item": "市场部超预算说明", "owner": "财务", "status": "待拍板"},
            {"item": "两份合同续签", "owner": "法务", "status": "待拍板"},
        ],
    ),
    _case(
        "shenzhen",
        "cs-sla-run",
        "SLA-2026-001",
        "投诉仍在时限内，回复稿已起草",
        {
            "ticket": {"sla_code": "CS-24H", "hours_left": 10, "topic": "成片延期"},
            "sla": {"code": "CS-24H", "hours": 24},
        },
    ),
    _case(
        "shenzhen",
        "cs-sla-run",
        "SLA-2026-002",
        "投诉还剩 4 小时，需要主管接手",
        {
            "ticket": {"sla_code": "CS-24H", "hours_left": 4, "topic": "成片延期"},
            "sla": {"code": "CS-24H", "hours": 24},
        },
        [{"item": "升级给客服主管", "owner": "一线客服", "status": "待确认升级"}],
    ),
]


CASES = {(row["tenant_id"], row["agent_id"], row["case_id"]): row for row in _ROWS}
