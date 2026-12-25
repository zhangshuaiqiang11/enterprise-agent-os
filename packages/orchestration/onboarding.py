import re

# 演示目录。部门、建议申请的系统、岗位。名称不是权限。
GROUPS = [
    (
        "专利代理部",
        "专利办案系统",
        "专利代理 专利工程师 专利撰写 专利复审 专利无效 专利质检 专利制图",
    ),
    (
        "流程管理部",
        "案件流程台",
        "综合流程 专利流程 商标流程 涉外流程 项目流程 期限管理 年费管理 档案管理",
    ),
    ("商标事业部", "商标案件系统", "商标 商标检索 商标异议 商标续展 商标评审"),
    ("国际业务部", "涉外案件台", "涉外专利 涉外商标 PCT专员 国际客户服务"),
    (
        "翻译部",
        "翻译协作平台",
        "翻译 专利翻译 英语翻译 日语翻译 韩语翻译 德语翻译 翻译审校",
    ),
    ("知识产权研究部", "检索分析平台", "专利检索 专利分析 专利导航 知识产权咨询"),
    ("法务合规部", "法务案件台", "法务 律师 诉讼助理 合同管理 合规 风控 知识产权维权"),
    ("版权事业部", "版权业务台", "版权登记 软件著作权 著作权代理"),
    ("项目管理部", "项目管理平台", "项目申报 项目管理 项目经理 科技咨询 政策研究"),
    ("客户发展部", "客户管理系统", "销售 客户经理 商务 客服 市场 运营 品牌"),
    ("信息技术部", "IT服务台", "IT 运维 信息安全 网络管理 IT支持"),
    ("研发部", "研发协作平台", "前端 后端 测试 算法 数据 产品 设计"),
    ("人力资源部", "人事服务台", "HR HRBP 招聘 薪酬 绩效 培训 员工关系"),
    ("财务部", "财务服务台", "财务 会计 出纳 审计 税务 费用结算"),
    ("行政部", "行政服务台", "行政 前台 采购 资产管理 文秘"),
    ("总经办", "经营协作平台", "总经理 副总经理 总经理助理 董事长"),
]
JOBS = {j: (dept, system) for dept, system, names in GROUPS for j in names.split()}
LEVELS = {
    "普通员工": "普通员工 普通岗 员工",
    "专业骨干": "专业骨干 高级 资深 专家",
    "组长": "组长 组负责人",
    "主管": "主管",
    "经理": "经理 副经理",
    "总监": "总监 副总监",
    "部门负责人": "部门负责人 部门领导 负责人 部长",
    "高管": "高管",
}
ALIASES = {j: [j] for j in JOBS}
ALIASES.update(
    {
        "流程岗位": ["综合流程", "专利流程", "商标流程", "涉外流程", "项目流程"],
        "流程": ["综合流程", "专利流程", "商标流程", "涉外流程", "项目流程"],
        "流程管理部": ["综合流程", "专利流程", "商标流程", "涉外流程", "项目流程"],
        "流程部": ["综合流程", "专利流程", "商标流程", "涉外流程", "项目流程"],
        "流程专员": ["综合流程", "专利流程", "商标流程", "涉外流程", "项目流程"],
        "项目表流程": ["项目流程", "项目申报"],
        "项目申报流程": ["项目流程", "项目申报"],
        "专利代理人": ["专利代理"],
        "专利代理师": ["专利代理"],
        "专利助理": ["专利工程师", "专利流程"],
        "商标代理人": ["商标"],
        "商标代理": ["商标"],
        "人事": ["HR"],
        "人力资源": ["HR"],
        "人力资源部": ["HR"],
        "人力资源业务伙伴": ["HRBP"],
        "信息技术": ["IT"],
        "信息技术部": ["IT"],
        "网管": ["网络管理"],
        "桌面支持": ["IT支持"],
        "项目部": ["项目申报", "项目管理", "项目经理"],
        "专利代理部": ["专利代理", "专利质检", "专利工程师"],
        "专利流程管理": ["专利流程"],
        "涉外流程管理": ["涉外流程"],
        "英文翻译": ["英语翻译"],
        "日文翻译": ["日语翻译"],
        "翻译部": ["翻译"],
        "财务部": ["财务"],
        "法务部": ["法务"],
        "行政部": ["行政"],
        "市场部": ["市场"],
        "销售部": ["销售"],
        "专利部": ["专利代理", "专利工程师", "专利质检"],
        "研发部": ["前端", "后端", "测试", "算法", "产品", "设计"],
    }
)
LEVEL_WORDS = {w: k for k, names in LEVELS.items() for w in names.split()}
LEVEL_WORDS.update({"领导": "待确认", "管理层": "待确认", "管理岗": "待确认"})


def pattern(words):
    return re.compile("|".join(map(re.escape, sorted(words, key=len, reverse=True))))


JOB_RE = pattern(ALIASES)
LEVEL_RE = pattern(LEVEL_WORDS)


def identify(text, position=None, grade=None):
    raw = re.sub(r"\s+", "", text.upper())
    # 委托方自述只用于理解语句，真实身份始终来自登录态。
    raw, delegated = re.subn(
        r"^(?:我是(?:HRBP|HR|人事|人力资源|行政)[，,]?)?(?:请)?(?:帮(?!我)|替|为|给)(?:一名|一位)?",
        "",
        raw,
        count=1,
    )
    raw = re.sub(r"^(?:请)?帮我", "", raw)
    for dept, _, names in GROUPS:
        for prefix in (dept, "流程部" if dept == "流程管理部" else dept):
            if raw.startswith(prefix):
                tail = raw[len(prefix) :]
                candidate = JOB_RE.search(tail)
                if candidate and set(ALIASES[candidate.group()]) <= set(names.split()):
                    raw = tail
                break
    matches = list(JOB_RE.finditer(raw))
    if len(matches) != 1:
        raise ValueError("请一次写一位新人的岗位，如「专利流程主管入职，只要账号」")
    hit = matches[0]
    choices = ALIASES[hit.group()]
    rest = raw[: hit.start()] + re.sub(r"^部(?!门)", "", raw[hit.end() :])
    rest = rest.replace("新员工", "新人").replace("普通职员", "普通员工")
    levels = LEVEL_RE.findall(rest)
    if len(levels) > 1:
        raise ValueError("职级有冲突，请只保留一个职级")
    level = LEVEL_WORDS[levels[0]] if levels else None
    if hit.group() in ("总经理", "副总经理", "董事长"):
        if level not in (None, "高管", "待确认"):
            raise ValueError("请核对高管岗位和职级")
        level = "高管"
    rest = LEVEL_RE.sub("", rest)
    rest = rest.replace("办理入职", "入职").replace("安排入职", "入职")
    rest = re.sub(r"^(专员|职员|人员)(?=入职|，|,|$)", "", rest)
    rest = rest.replace("帐号", "账号").replace("账户", "账号")
    if position is not None and position not in choices:
        raise ValueError("岗位与原请求不一致")
    if grade is not None and (
        grade not in LEVELS or level not in (None, "待确认", grade)
    ):
        raise ValueError("职级与原请求不一致")
    job = position or (choices[0] if len(choices) == 1 else None)
    options = list(LEVELS)
    if level == "待确认":
        options = options[2:]
        if grade and grade not in options:
            raise ValueError("请明确管理职级")
        level = None
    return {
        "position": job,
        "department": JOBS[job][0] if job else None,
        "grade": grade or level,
        "delegated": bool(delegated),
        "positions": [{"name": j, "department": JOBS[j][0]} for j in choices],
        "grades": options,
    }, rest
