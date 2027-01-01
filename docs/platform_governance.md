# 平台治理工作台

入口为「Agent 中心 → 平台治理工作台」。管理员可发现和注册能力、运行 Arena、审核回归样本、查看预算及生成发布门禁。有 Agent 调用权限的用户可从「工作台 → 任务与编排」查看自己的任务和使用已授权连接器编排。当前本地联调入口为 [15174](http://127.0.0.1:15174/catalog/agents)，其 API 指向 18001。使用其他端口时请检查 Vite 的 `ADMIN_API_PORT`。

## 能力接入

内置客户报价和审批查询 MCP 可从工作台发现，权限沿用原业务的角色、租户和资源 ACL。注册时可指定用户或角色，默认仅注册者可用且仍需 `agent:invoke`。停用、租户变化、资源撤权或结构变化后，历史结果读取和后续调用会重新校验。

外部连接器由运维在服务端配置 `AGENT_CONNECTOR_PROVIDERS`，示例如下。此处域名仅为示例，替换为可信服务地址。凭据通过环境变量名引用，不能在网页填写地址或密钥。

```json
{
  "research": {
    "kind": "mcp",
    "url": "https://mcp.example.com/mcp",
    "token_env": "RESEARCH_MCP_TOKEN",
    "read_only": ["search"],
    "tenants": ["shenzhen"],
    "timeout": 20
  },
  "assistant": {
    "kind": "a2a",
    "url": "https://agent.example.com/rpc",
    "card_url": "https://agent.example.com/.well-known/agent-card.json",
    "read_only": ["research"],
    "tenants": ["shenzhen"]
  }
}
```

`read_only` 是运维审核的允许列表。外部服务仍须落实自身的租户、资源授权和只读语义。连接器凭据可能由多个租户共用，生产部署应为租户配置独立凭据和服务端访问范围。远端必须使用 HTTPS，回环开发地址允许 HTTP。MCP 使用 Streamable HTTP。A2A 支持 JSON-RPC `message/send` 的同步完成结果和 Agent Card 的技能发现，技能 ID 通过 `metadata.skillId` 传递，远端须支持该约定。长时间 A2A 任务轮询、流式返回与推送尚未接入。

## 规划与恢复

先注册能力，再在「动态编排」选能力并生成计划，或手动创建 JSON 计划。提交前检查参数和依赖。依赖控制执行顺序，当前不会自动把上游结果传给其他连接器。生成计划会将用户问题及所选能力描述和参数结构发送到配置的模型网关。可在编排 Agent 中单独绑定外部能力，发布后从聊天 `@Agent` 调用，执行走持久化子图。

任务检查点保存在 PostgreSQL，执行者用租约和令牌保护写入。服务重启后过期租约可被重新领取，已完成节点复用，失败或暂停的任务可手动恢复。在「工作台 → 任务与编排 → 任务与恢复」选择任务，点击暂停后可继续未完成节点。取消后可点击重新执行，系统重新校验权限并创建新任务，从头运行，原记录保留。重复点击会返回同一个新任务。远端调用成功后、检查点写入前暂停或崩溃会导致该节点再次调用，因此仅允许经审核的只读能力。已发出的请求可能继续完成，旧执行者的检查点写入会被拒绝。任务及检查点按创建者隔离，读取和继续时复核当前授权。聊天等待超过 50 秒会返回任务编号，后续在工作台查看。

## 目录维护与聊天引用

- Agent 中心支持创建编排、测试、发布、灰度、回滚和停用。已发布版本的配置修改通过创建新版本完成。
- MCP 目录的「管理 MCP 接入」可发现、注册、修改授权名单和停用能力。停用保留审计记录。连接器地址仍由服务端配置。
- Skill 目录可创建、修改、启用和停用自定义提示词技能。编排 Agent 可绑定技能；发布时保存内容指纹，技能变更后需重新测试并发布。自定义技能不执行任意代码。
- 在聊天输入 `@Agent`、`@MCP`、`@Skill` 或搜索资源名称，可在输入框内选择当前账号可用的资源。选择 MCP 后填写符合工具结构的 JSON 参数，选择 Agent 或 Skill 后填写任务，再发送。服务端再次检查权限。
- 数据与知识库中的「个人简历 · 张帅强」已按私有库导入并发布。原文件通过现有对象存储链路保存。真实混合检索已验证。简历内容不会随目录选项公开。

本地迁移版本为 `d06060000011`。模型网关仍需有效的应用调用凭据。验收时模型调用返回 401，依赖模型的技能生成和动态规划尚未通过真实网关验收。请通过安全的配置渠道更新应用凭据并重启服务，避免将密钥写入代码或日志。

## Nacos 同步

Nacos 提供配置管理和服务发现。平台数据库保留资源定义、权限、版本和审计。Nacos 中的目录摘要供其他服务发现资源引用，实际调用仍需平台鉴权。

同步使用 Nacos 3.x 配置 API。按租户生成仅含资源 ID、类型、版本或指纹的 JSON，采用内容指纹命名，发布后回读校验。摘要不含用户名单、提示词、工具参数和凭据。摘要仍包含资源标识，请使用受限的命名空间和组。已有同名且内容不同的配置会阻止写入。自动检查间隔为 60 秒，失败后重试。

此功能发布的是配置目录摘要。Nacos 原生 AgentSpec、MCP Server 和 Skill 资源具有各自的发布流程和版本要求，当前没有实现原生双向同步。现有 AgentSpec 和 Skill 读取链路继续保留。项目镜像为 3.2.4，部分新 MCP/Agent 发布接口需要 3.3。

本机验证时 Nacos 登录返回 HTTP 403，目录尚未发布。请通过安全渠道核对已有 `NACOS_USERNAME`、`NACOS_PASSWORD`，并授予目标命名空间配置读写权限。系统未修改现有凭据。登录修复后可在治理工作台手动同步并查看回读结果。

## 撤销与预览边界

知识库的「撤销本次发布」使用发布审计记录找到上一在线版本，复核权限与当前版本后恢复。首次发布没有上一版本时会拒绝操作。远程写操作需要逐项提供幂等键、状态核对和授权补偿，目前的持久化子图仅接入只读能力。

文件预览沿用原文件或知识库的访问权限。Office 使用受限的文本提取，保留原文件下载入口。PDF、图片和音频在浏览器内打开。文件过大、格式损坏或权限失效时会提示预览失败。

## 模型策略与 Arena

模型策略默认关闭。使用已有 `AGENT_LLM_BASE_URL`、`AGENT_LLM_API_KEY` 网关，配置 `AGENT_MODEL_POLICIES` 后启用模型路由和成本控制。下面的数字是配置格式示例，必须换成网关实际价格和预算。

```json
{
  "fast": {
    "model": "gateway-fast",
    "modalities": ["text"],
    "tenants": ["shenzhen"],
    "input_micro_usd_per_million": 1000000,
    "output_micro_usd_per_million": 2000000,
    "rpm": 20,
    "daily_micro_usd": 5000000
  }
}
```

`AGENT_TENANT_MODEL_LIMITS` 可按租户设置总预算和总 RPM，例如 `{"shenzhen":{"rpm":60,"daily_micro_usd":8000000}}`。金额单位为百万分之一美元。未设置租户预算时使用该租户模型预算之和，RPM 默认为 120。Redis 原子预留租户和模型两级额度，按网关返回的 token 用量调整。缺少用量或调用失败时保留预留金额。图片按 `image_token_reserve` 估算，实际账单以网关结算为准。模型连续失败三次后短暂熔断，自动路由优先选择符合模态要求的低预估成本模型。未配置策略的旧模型路径仍使用原有请求限额，无法提供准确金额。

Arena 支持模型文本或图片对照，以及本地业务 Agent 版本对照。断言使用人工填写的答案片段，结果展示状态、耗时和匹配数。图片只在本次请求中传输，默认不保存。失败样本自动生成待审核候选，勾选允许保存文本后才能审核成可重跑用例。样本文本对租户管理员可见，避免填入敏感资料。无文本样本的候选仅用于排查。持久化任务失败也会自动生成不含原始参数和结果的候选，审核时需提供脱敏且重新授权的计划才能重跑。

版本对照发布门禁默认启用，需要至少三个不同输入的有效对照，候选版本全部断言通过。发布时复核最新证据。开发环境可显式设置 `AGENT_REQUIRE_ARENA_GATE=false`。回滚保留到已发布版本的恢复路径。配置与边界见 [通用任务与自治治理](governed_workspaces.md)。

## 压测、故障与恢复

本地只读探针

```bash
.venv/bin/python scripts/platform_drill.py --target http://127.0.0.1:18001 --path /ready --count 40 --concurrency 4
```

全链路负载使用已授权的只读计划 JSON，令牌通过安全环境变量 `PLATFORM_DRILL_TOKEN` 提供。每次提交会持久化任务并调用连接器，执行前核对目标和成本。远端需在 `PLATFORM_DRILL_ALLOWED_HOSTS` 明确列出主机，使用 HTTPS，并传入同名 `--confirm-target`。默认限制 20 个任务、4 路并发，生产高负载需结合实际容量另行制定方案。

```bash
.venv/bin/python -m scripts.platform_workload --target http://127.0.0.1:18001 --confirm-target 127.0.0.1 --plan /path/to/approved-plan.json --count 2 --concurrency 1
.venv/bin/python -m pytest tests/unit/test_platform_governance.py -q
```

测试包含本地 MCP 故障与恢复、丢失租约、依赖跳过、预算服务故障和权限边界。故障注入只作用于测试服务。生产演练需先在隔离环境验证并明确故障范围、回退和监控。当前工具没有生产故障注入接口。

PostgreSQL 备份需要安装与服务兼容的 `pg_dump`、`pg_restore`。备份包含敏感数据，应存放在受控位置。恢复需要事先创建空的独立数据库，名称以 `agentos_drill_` 开头。脚本拒绝覆盖原数据库和已有用户表的数据库。

```bash
.venv/bin/python -m dotenv -f .env run -- .venv/bin/python -m scripts.platform_recovery backup /secure/path/agentos.dump
.venv/bin/python -m dotenv -f .env run -- .venv/bin/python -m scripts.platform_recovery restore /secure/path/agentos.dump --database agentos_drill_001 --confirm-database agentos_drill_001
```

此脚本覆盖 PostgreSQL 逻辑备份和隔离恢复。完整灾备还需对象存储版本与备份、向量库备份、配置和密钥恢复、RPO/RTO 演练及切流方案。实际生产恢复需要独立演练验证。

### 对象存储备份

默认桶的当前对象可备份到一个尚不存在的受控目录。恢复时预先创建空的独立桶，桶名以 `agentos-drill-` 开头。脚本校验 SHA-256，拒绝覆盖非空桶，写入时使用条件创建。

```bash
.venv/bin/python -m dotenv -f .env run -- .venv/bin/python -m scripts.platform_objects backup /secure/path/agentos-objects
.venv/bin/python -m dotenv -f .env run -- .venv/bin/python -m scripts.platform_objects restore /secure/path/agentos-objects --bucket agentos-drill-001 --confirm-bucket agentos-drill-001
```

此备份覆盖当前对象内容和 Content-Type，不保存历史对象版本、标签、桶策略与加密配置。数据库和对象备份需要结合业务写入暂停或版本快照保证一致性。向量索引可从已备份文档和切片重建，重建依赖原嵌入模型与配置。Milvus 原生备份、异地复制和切流仍需部署环境的恢复方案与演练。
