"""Constrained configuration. No user-defined code, remote URL or write tool."""
from hashlib import sha256
import os
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from packages.governance.model_limits import DEEPSEEK_MAX_OUTPUT_TOKENS
from typing import Annotated
from packages.security.workbench_gateway import workbench_api_key

BINDING = "governed-composition-v1"
PREFIX = "asset-"
TOOLS = {"get_quote": ("客户报价", "customer-service", "quote:read"),
         "get_case_review": ("审批单查询", "secure-review", "review:read"),
         "public_web_search": ("公开网页搜索", "public-research", "web:search"),
         "public_repository_search": ("公开代码仓库搜索", "public-research", "web:search"),
         "public_encyclopedia_search": ("百科搜索", "public-research", "web:search")}
ID = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
KBID = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]


def model_choices():
    if os.getenv("AGENT_MODEL_POLICIES", "{}") != "{}":
        from packages.governance.model_gateway import policies
        return list(policies())[:10]
    if not (os.getenv("AGENT_LLM_BASE_URL") and workbench_api_key()):
        return []
    value = os.getenv("GOVERNED_AGENT_MODELS") or os.getenv("AGENT_LLM_MODEL") or "agent-fast"
    return list(dict.fromkeys(v.strip() for v in value.split(",") if v.strip()))[:10]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Definition(Strict):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    tools: list[Literal["get_quote", "get_case_review", "public_web_search", "public_repository_search", "public_encyclopedia_search"]] = Field(default_factory=list, max_length=5)
    skills: list[Literal["quote-brief"]] = Field(default_factory=list, max_length=1)
    custom_skill_ids: list[KBID] = Field(default_factory=list, max_length=3)
    connector_ids: list[KBID] = Field(default_factory=list, max_length=8)
    knowledge_ids: list[KBID] = Field(default_factory=list, max_length=3)
    user_ids: list[ID] = Field(default_factory=list, max_length=50)
    role_codes: list[ID] = Field(default_factory=list, max_length=30)
    model: str | None = Field(default=None, max_length=100)
    prompt: str = Field(default="", max_length=4000)
    max_tokens: int = Field(default=DEEPSEEK_MAX_OUTPUT_TOKENS, ge=128, le=DEEPSEEK_MAX_OUTPUT_TOKENS)
    concurrency: int = Field(default=2, ge=1, le=4)

    @model_validator(mode="after")
    def validate_definition(self):
        for values in (self.tools, self.skills, self.custom_skill_ids, self.connector_ids, self.knowledge_ids, self.user_ids, self.role_codes):
            if len(set(values)) != len(values):
                raise ValueError("配置项不能重复")
        if self.custom_skill_ids and not self.model:
            raise ValueError("自定义 Skill 需要绑定模型")
        if self.connector_ids and (self.tools or self.skills or self.knowledge_ids or self.model):
            raise ValueError("外部连接器须使用独立 Agent，避免跨域数据外发")
        public = [tool for tool in self.tools if tool.startswith("public_")]
        if public and (len(self.tools) != 1 or self.knowledge_ids or self.skills):
            raise ValueError("公网搜索使用独立单工具 Agent，避免跨域数据外发")
        if self.skills and "get_quote" not in self.tools:
            raise ValueError("报价 Skill 依赖客户报价 MCP 工具")
        if self.model and (self.tools or self.knowledge_ids or self.skills):
            raise ValueError("独立模型模式不接收业务工具或知识库证据，防止未经授权外发")
        if not self.model and self.prompt:
            raise ValueError("自定义 Prompt 仅用于独立模型模式")
        if not (self.model or self.tools or self.knowledge_ids or self.connector_ids):
            raise ValueError("请至少绑定一个执行能力")
        return self


def skill_digest():
    from packages.tooling.skill_loader import SKILL_CATALOG
    return sha256(SKILL_CATALOG["quote-brief"]["trusted_file"].read_bytes()).hexdigest()


def allowed(definition, owner, user):
    return ("agent:invoke" in user.permissions and
            (user.user_id == owner or user.user_id in definition.user_ids or
             bool(set(user.roles) & set(definition.role_codes))))
