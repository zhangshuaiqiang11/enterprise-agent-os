"""Plan software delivery from a business request before selecting a runner."""

from dataclasses import asdict, dataclass
import re
from typing import Literal


Kind = Literal["static_html", "component", "frontend", "backend", "fullstack", "desktop", "deploy_existing"]
Data = Literal["none", "browser_local", "sample", "project_storage", "enterprise"]
_CREATE = re.compile(
    r"^(?:(?:请|帮我|麻烦|我想要|我想|我需要|我要|给我|直接|现在|能不能|可以)\s*)*"
    r"(?:(?:使用|采用|基于|用)\s*(?:Vue3?|React|HTML5?|Python|FastAPI)\s*)?"
    r"(?:写|做|弄|生成|创建|设计|制作|开发|实现|搭建|构建|交付|打包)", re.I,
)
_SOFTWARE = re.compile(
    r"网页|网站|页面|界面|看板|小程序|管理系统|平台|应用|前端|后端|服务端|软件|程序|组件|"
    r"项目|\b(?:html5?|vue3?|react|api|vite|fastapi|python|cli)\b|\.exe\b|脚本|桌面工具|小工具|命令行工具",
    re.I | re.ASCII,
)
_INFORMATION = re.compile(r"(?:教程|教学|讲解|对比报告|使用说明)[。！!？?\s]*$|(?:怎么|如何)(?:做|搭建|部署|打包|实现)[^。]*[？?]$")
_FRONTEND = re.compile(r"网页|网站|页面|看板|小程序|前端|界面|组件|\b(?:html5?|vue3?|react|vite)\b", re.I | re.ASCII)
_BACKEND = re.compile(
    r"后端|服务端|数据库|\b(?:API|FastAPI|Flask|Django|PostgreSQL|MySQL|Redis|SQLite)\b|"
    r"登录|注册账户|上传|多人协作|多用户|共享数据|跨设备|下单|库存扣减|"
    r"接入.{0,12}系统|保存.{0,8}(?:订单|申请|记录|数据)|管理.{0,12}(?:订单|客户|员工|库存|资料)|持久化",
    re.I | re.ASCII,
)
_INTERACTION = re.compile(r"筛选|排序|分页|搜索框|表单|填表|增删改查|拖拽|点击切换|交互|录入|计算")
_DESKTOP = re.compile(
    r"桌面|命令行工具|\b(?:cli|windows|macos|pyinstaller|tkinter|pyqt|pyside)\b|"
    r"\.(?:exe|msi|dmg|appimage)\b|python.{0,12}(?:脚本|工具|程序)",
    re.I | re.ASCII,
)
_ENTERPRISE = re.compile(r"(?:公司|内部|企业|现有|生产|真实|实际).{0,8}(?:数据库|数据源|系统|数据|知识库|库存)|ERP|CRM|内部接口", re.I)
_LOCAL = re.compile(r"仅在本机保存|只存在本地|浏览器本地|localStorage|离线单机", re.I)
_DEMO = re.compile(r"静态展示|只做展示|纯前端|只做前端|仅做前端|不需要后端|不用后端|只看效果|假数据|模拟数据|样例数据")
_ONLY_BACKEND = re.compile(r"只(?:需要|做|写|要|生成)\s*(?:一个)?\s*(?:后端|API|服务端)|不要(?:前端|页面)|无需(?:前端|界面)", re.I)
_OPTIONAL_SERVER = re.compile(r"(?:是否|要不要|需不需要|如果需要|看要不要|自行判断是否需要|自己判断是否需要)后端")
_SERVE = re.compile(r"(?:不|无需|不用|暂不)(?:需要)?(?:上线|部署|发布)", re.I)
_DEPLOY = re.compile(r"部署|上线|公网|发到服务器|发布到|正式发布", re.I)
_ZIP = re.compile(r"源码|源代码|文件包|项目包|\bzip\b|打包|可下载", re.I)
_TARGET_BINARY = re.compile(r"\.(?:exe|msi|dmg|appimage)\b|安装包|可执行文件|Windows.{0,12}双击", re.I | re.ASCII)
_SHARED_WORK = re.compile(
    r"多台电脑|多人一起|不同设备|其他设备|其他人.{0,12}(?:能看|能查)|"
    r"(?:主管|经理|同事).{0,8}(?:看汇总|查汇总|看到最新)"
)
_BUSINESS_GOAL = re.compile(r"^(?:我想|我希望|我需要|想让).{0,55}(?:录入|填报|填库存|提交记录|登记数据)")


@dataclass(frozen=True)
class CodingPlan:
    kind: Kind
    frontend: Literal["html", "vue", "react", "none"]
    data: Data
    deployment_requested: bool
    binary_requested: bool
    download_requested: bool
    target_platform: Literal["windows", "macos", "linux", "unspecified"] = "unspecified"

    def selection(self) -> dict:
        return {"kind": "coding_project", "plan": asdict(self)}


def plan_coding(text: str) -> CodingPlan | None:
    """Choose the smallest deliverable consistent with the user's stated behavior."""
    text = text.strip()
    if _INFORMATION.search(text):
        return None
    deploy = bool(_DEPLOY.search(_SERVE.sub("", text)))
    download = bool(_ZIP.search(text))
    business_app = bool(_BUSINESS_GOAL.search(text) and _SHARED_WORK.search(text))
    if not business_app and (not _CREATE.match(text) or not _SOFTWARE.search(text)):
        if deploy and re.match(r"^(?:(?:请|帮我|直接)\s*)*(?:部署|上线|发布|把.{1,60}(?:部署|上线|发布))", text):
            return CodingPlan("deploy_existing", "none", "none", True, False, download)
        return None
    enterprise = bool(_ENTERPRISE.search(text) and not re.search(r"不接|不用公司|不访问|不读取真实", text))
    local = bool(_LOCAL.search(text))
    demo = bool(_DEMO.search(text))
    if _DESKTOP.search(text):
        data = "enterprise" if enterprise else "project_storage" if local else "none"
        if re.search(r"\bWindows\b|\.(?:exe|msi)\b", text, re.I | re.ASCII):
            target = "windows"
        elif re.search(r"\b(?:Mac|macOS)\b|\.dmg\b", text, re.I | re.ASCII):
            target = "macos"
        elif re.search(r"\bLinux\b|\.appimage\b", text, re.I | re.ASCII):
            target = "linux"
        else:
            target = "unspecified"
        return CodingPlan("desktop", "none", data, deploy, bool(_TARGET_BINARY.search(text)), True, target)
    frontend = "react" if re.search(r"\bReact\b", text, re.I | re.ASCII) else "vue"
    backend = bool(_BACKEND.search(_OPTIONAL_SERVER.sub("", text)) or enterprise or business_app or _SHARED_WORK.search(text))
    view = bool(_FRONTEND.search(text))
    # Explicit demo requests may still describe business behavior for the UI.
    # Enterprise integration or an explicitly requested server keeps its own plan.
    explicitly_server = re.search(r"前后端|(?:需要|加上|使用|用|写|做)后端|全栈|FastAPI", text, re.I)
    needs_server = not local and backend and (not demo or enterprise or explicitly_server)
    if needs_server and (_ONLY_BACKEND.search(text) or not view and re.search(r"后端|API|服务端", text, re.I)):
        return CodingPlan("backend", "none", "enterprise" if enterprise else "project_storage", deploy, False, download)
    if needs_server:
        return CodingPlan("fullstack", frontend, "enterprise" if enterprise else "project_storage", deploy, False, download)
    data = "browser_local" if local else "sample"
    if re.search(r"组件|\.vue\b", text, re.I | re.ASCII) and not re.search(r"项目|应用|网站", text):
        return CodingPlan("component", frontend, data, deploy, False, download)
    if (_INTERACTION.search(text) or backend and demo
            or re.search(r"\b(?:Vue3?|React|Vite|JavaScript)\b|前端项目|小程序", text, re.I | re.ASCII)):
        # A browser prototype with handlers still needs JavaScript even if it uses
        # only static hosting. The current script-free HTML runner cannot do that.
        framework = "html" if re.search(r"\bHTML\b", text, re.I | re.ASCII) and not re.search(r"\b(?:Vue3?|React)\b", text, re.I | re.ASCII) else frontend
        return CodingPlan("frontend", framework, data, deploy, False, download)
    if view or re.search(r"静态|展示", text):
        return CodingPlan("static_html", "html", "sample" if demo else "none", deploy, False, download)
    # A standalone product described without presentation or persistence details
    # starts as an interactive prototype with sample data.
    if re.search(r"设计方案|评估报告|项目经历|项目简历|项目摘要|项目总结|项目方案|写一份.{0,12}报告", text):
        return None
    return CodingPlan("frontend", frontend, data, deploy, False, download)
