# Enterprise Agent OS

面向企业的多 Agent 运行、协作与治理平台。通过统一身份、能力目录、权限链、任务运行时和可追踪工作流，将异构 Agent、MCP/Skill、业务数据与知识库接到同一工作台。

> 当前为本地工程实战项目，部分组件及真实基础设施已联调；生产发布门禁尚未放行。实操进度以本机 `PROGRESS.md` 为准。

## 业务机会研究

见 [业务自动化机会研究](docs/business_opportunity_research.md) 和 [财务报销离线实验](experiments/expense_opportunity/README.md)。实验使用合成数据，不连接业务库，也不代表真实企业收益。

## 架构

```mermaid
flowchart LR
    User[业务用户] --> Studio[Vue3 工作台]
    Studio --> API[FastAPI 管理与统一网关]
    API --> IAM[认证 / RBAC / ABAC / ACL]
    IAM --> Intent[意图识别 / 槽位 / 路由]
    Intent --> Agent[Agent 目录 / Aegra / HTTP Agent]
    Intent --> Tools[MCP / Skill / 部门作业]
    Intent --> Knowledge[权限过滤的 RAG / 受控 SQL]
    Intent --> Queue[持久化任务 / Celery Worker]
    Agent --> Model[LiteLLM 模型网关]
    Agent --> Memory[PostgreSQL 记忆 / Redis 缓存 / Outbox]
    Queue --> Sandbox[OpenSandbox / MinIO]
    Queue --> Review[独立审批 / 归档]
    API --> Trace[按 Run 与对话轮记录事件]
    Agent --> Trace
    Queue --> Trace
    Trace --> Eval[评测 / 回归 / 发布门禁]
```

## 本地启动

需要 Python 3.12+（uv）、Docker、Node.js 22.22.1 或支持项目 Vite 版本的 Node 版本。先确认 `.env` 包含本地基础设施的有效配置；参考 `.env.example`，保留已经配置的密钥。

```bash
uv sync --locked --group dev
./scripts/dev.sh start
./scripts/dev.sh status
```

- 工作台：<http://127.0.0.1:15173/studio>
- API 文档：<http://127.0.0.1:18000/docs>
- Liveness：<http://127.0.0.1:18000/health>
- 数据库 Readiness：<http://127.0.0.1:18000/ready>
- 模型网关：本地 LiteLLM 14000；MCP 18110；专利 Agent 18101；Aegra 12026；协作下游 18107。

`/ready` 仅证明数据库检查通过。模型、Worker、沙箱、对象存储及远端 Agent 仍需执行真实业务探针。不应以健康检查 200 替代业务验收。

### 登录或管理接口提示数据库不可用

先检查 Docker 当前上下文、容器和数据卷，再检查数据库就绪状态。

```bash
docker context show
docker compose ps -a
docker volume ls
curl -i http://127.0.0.1:18000/ready
```

数据库连接失败时，接口返回 `503` 和 `DB_UNAVAILABLE`。如果原容器或卷在当前 Docker 环境中消失，先核对原数据盘及备份。需要保留旧数据时，恢复原卷或数据库备份后再启动服务。新建空库并执行迁移、种子会得到新的演示数据，无法找回历史会话和业务数据。

## 目录职责

| 目录 | 职责 |
|---|---|
| `apps/admin_api` | 认证、能力接入、Studio、业务与数据 API |
| `apps/admin_web` | Vue3 业务工作台、管理与执行路径 |
| `apps/agent_server`, `apps/patent_agent` | Aegra 运行图、HTTP 异构 Agent |
| `apps/ip_mcp_server`, `packages/tooling` | MCP/Skill 与工具调用 |
| `packages/security`, `packages/governance`, `packages/repositories` | 权限、注册、灰度、数据访问 |
| `packages/orchestration`, `packages/memory` | 意图识别、编排、治理记忆、Outbox |
| `packages/knowledge`, `packages/data_sources` | 知识检索、数据目录、受控 Text-to-SQL |
| `packages/queue`, `packages/sandbox`, `packages/quote_analysis` | 幂等长任务、租约、沙箱、报价报告和审批 |
| `packages/evaluation`, `tests`, `scripts/labs` | 冻结评测集、评分、真实组件与集成回归 |

## 从工作台办理报价分析

用户直接提交业务需求。普通「帮我做报价分析」先追问范围；准备齐材料后，可以在同一工作台发送完整的提交指令（示例中的 ID 需换成当前账号可访问的真实 ID）：

```text
提交报价分析 项目=media 月份=2026-12 清单=文件ID 制度=文件ID 知识源=数据源ID SQL源=数据源ID 审批人=登录名 请求号=唯一编号
```

清单为 JSON 文本文件，明确项目、月份与 `quote_ids`；独立审批人必须属于本租户并持有审批权限。请求号相同且输入一致时重放同一任务；变更输入请使用新请求号。对话中受理后可点击报告进度链接；排队受理不代表报告完成。

## 从工作台查询审批与公开搜索

```text
review-001
现在什么状态
选择第2条
确认批准
网上搜索 LangGraph official documentation
搜索开源项目 langgraph in:name
搜索百科 distributed computing
```

审批编号命中后实际调用授权 MCP 查询；多个待审流程先选择，明确确认才执行原审批管道。短确认必须绑定当前会话上一轮真实待审 Thread，不会把模型生成的 ID 当作批准对象。外部搜索只接受用户主动提交的公开词，要求 `web:search` 权限；外部结果不进入后续模型指令上下文。管理员可在能力目录的 MCP 页面查看当前身份的真实工具目录。Exa 官方远程 MCP、GitHub 及 Wikipedia 公共 API 的失败不会伪装成搜索成功。

配额默认值仍是：按分钟搜索 60/30/6、Studio LLM 24/18/12（全局/租户/个人），模型日请求预算 600/360/120。管理员可在左侧「配额管理」按全局、本租户、单个用户改这些次数，并查看、修改 LiteLLM 工作台密钥的 RPM/TPM/预算，以及模型 RPM/TPM/并发。次数配额和 LiteLLM 金额/速率是两层门。接口前缀 `/api/v1/quotas`，仅 `iam:manage` 可访问。工作室日额度按 UTC 自然日计算。

## 运行回归

```bash
# 单元与 Day06 组件回归
uv run --env-file .env pytest tests/unit tests/day06 -q

# 真实本地 PostgreSQL + Redis（测试数据事务回滚，缓存自动过期）
DAY06_MEMORY_LIVE=1 uv run --env-file .env pytest tests/integration/test_day06_memory_live.py -q

# 冻结离线基准；默认检索策略为 sentence_expand + grounded
uv run python -m packages.evaluation.engine \
  --dataset packages/evaluation/datasets/day06_06_rag.json \
  --target-version working-tree --out /tmp/rag-main.json
uv run python -m packages.evaluation.engine \
  --dataset packages/evaluation/datasets/day06_06_challenge.json \
  --target-version working-tree --out /tmp/rag-challenge.json

# 真实模型 + 模拟工具，显式开启才产生模型调用
EVAL_LIVE_MODEL=1 EVAL_MODEL=agent-fast EVAL_LIVE_PROMPT=hardened \
  uv run --env-file .env python -m packages.evaluation.engine \
  --dataset packages/evaluation/datasets/day06_05_llm_live.json \
  --target-version working-tree --out /tmp/live-agent.json

# 独立临时租户/队列的真实报价流程，含对话提交、幂等、审批与归档
DAY06_CHAT_QUOTE_LIVE=1 uv run --env-file .env python -m scripts.labs.day05_10_e2e

cd apps/admin_web
npm run build
npm run test:markdown
```

CI 在 `.github/workflows/day06-regression.yml` 执行单元/组件、独立 PostgreSQL 和治理、Agent、RAG 主集/挑战集/新回归集门禁；失败时生成待审核的回归候选，仍阻断门禁。真实模型评测采用进程级节流（默认每次请求间隔 2.5 秒），有限 429 重试，保留错误和未评分样本；这不等于跨进程、跨业务的生产全局限流。

新增的 500 条会话路由 LLM-as-a-Judge 基准、运行命令、安全边界和成本观测口径见 [会话路由评测与成本观测](docs/chat_judge_and_cost_observability.md)。

工作台新对话按会话隔离：上一轮审批、报价和无主续问不会带到新会话。要求忽略租户或权限的话术会被拒绝。2027-01-02 实测 1000 条、100 个场景，约束匹配 1000/1000，Judge 平均 4.937 分。命令和边界见同一文档，数字见 [隔离评测报告](reports/isolation_judge_1000_latest.md)。

长对话会把摘要和业务锚点按租户、账号、权限、`run_id` 和审批 thread 存回当前会话。路由用完整历史，不再只看最近 24 条。同一会话里问「价格呢」可以找回刚才的报价编号；新对话仍会要求补编号。2027-01-02 真实多轮核对：中间插入其他问题后仍能答出项目代号和交付格式；压缩后的下一轮 DeepSeek 缓存命中 1280 Token。跨账号续写返回 404。

## 文档与验收

- [通用任务编排、团队模板与自治治理](docs/governed_workspaces.md)

- [Day06-08 基础设施专项与产品回归](docs/day06_08_enterprise_regression.md)
- [2026-12-31 优先级修复与证据](docs/day06_priority_hardening.md)
- [2026-12-31 审批、公开 MCP 与持续回归](docs/day06_review_search_hardening.md)
- [Day05-08 真实知识库与评测](docs/day05_08_evaluation.md)
- [Day05-09 Text-to-SQL](docs/day05_09_query.md)
- [Day05-10 报价工作流](docs/day05_10_quote_analysis.md)
- [Day06-01 报价评测与观测](docs/day06_01_quote_evaluation.md)
- [部门 Agent 与业务单](docs/day06_department_agents.md)

本地实验的报告和语料默认写到仓库外数据目录，可用 `AGENT_OS_DATA_DIR` 指定。旧文件仍可能留在 Git 忽略的 `local_data/`。参考实现、真实组件、真实模型和真实平台结果分开记账。发布需要完整独立留出数据、真实安全/压力/故障测试和业务验收，不允许用离线满分或小样本代替。

## 能力目录与聊天执行

工作台左侧「能力目录」下只有 Agent、MCP、Skill。用户管理、角色管理、权限管理、菜单管理、审计管理均为一级菜单。菜单管理支持创建一级、二级、三级菜单，编辑父级、关联已注册页面、调整顺序和显示状态。配置按租户保存，隐藏菜单不会授予或撤销 API 权限。Agent 中心用表格管理自建 Agent；支持已授权固定模板及带版本、ACL、测试门禁的能力组合资产，删除或停用保留审计，可恢复。内置模板只读。MCP 行展开可查看实际发现的工具描述和输入结构。Skill 页显示当前账号可访问的技能及可信文件指纹。

角色权限修改按租户保存覆盖值，平台角色默认值保持不变。授权不能超出操作者现有权限，管理员不能撤销本人持有的管理角色。迁移版本为 `d06060000003`。

普通聊天默认只选择一个意图。入职规划具有受限的 Planner、依赖图和并行子任务，部分路径使用离线模拟。完整的路由、并发条件、事件可见性与延迟说明见 [聊天与子 Agent 执行说明](docs/catalog_and_chat_execution.md)。

## 聊天实时处理过程

工作台对话实时展示实际经过的意图识别、能力配置读取、工具发现、MCP 调用、代理执行和结果汇总。每步显示状态与耗时，完成后可展开「处理过程」回看。入职规划通过独立运行事件流展示并行子代理。未执行的步骤不会显示，跨进程内部步骤目前只可观测调用边界。

```bash
uv run --env-file .env pytest tests/unit/test_chat_progress.py -q
cd apps/admin_web
node --experimental-strip-types --test tests/chat-progress.test.mjs
```

```bash
uv run --env-file .env alembic upgrade head
uv run --env-file .env pytest tests/integration/test_catalog_management.py tests/integration/test_tenant_role_permissions.py -q
cd apps/admin_web
npm run build
node --test --test-force-exit tests/capability-management.test.mjs
```

## 无网本地恢复

旧 Docker 数据卷不在当前 Docker 磁盘中时，可用项目迁移和幂等种子重建开发库。这个过程不会还原历史业务记录。先启动本机已有镜像，再迁移和初始化演示数据：

```bash
docker compose up -d --pull never --no-build postgres redis runtime-postgres nacos neo4j litellm
.venv/bin/python -m scripts.bootstrap_local_recovery
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.bootstrap_local_recovery --grants
.venv/bin/python -m scripts.seed_iam
.venv/bin/python -m scripts.seed_file_permissions
.venv/bin/python -m scripts.seed_quote_permissions
.venv/bin/python -m scripts.seed_iam_admin
.venv/bin/python -m scripts.seed_department_agents
PATH="$HOME/.nvm/versions/node/v22.22.1/bin:$PATH" AGENT_OS_OFFLINE=1 UV_OFFLINE=1 ./scripts/dev.sh start
```

`AGENT_OS_OFFLINE=1` 会跳过缺失的 MinIO 镜像和 OpenSandbox 下载，文件对象改存到仓库外数据目录的 `offline_objects/`，数据库元数据与租户鉴权仍走 PostgreSQL。需要本机已有 Python 和前端依赖。在线运行不设置该变量时仍使用 MinIO。演示账号密码沿用本地 `.env` 中的 `LAB_*_PASSWORD`，不会由恢复脚本重置。

## 知识库管理与 RAG

「数据与知识库 → 知识库」支持创建私有库、上传和版本发布、切片修订、混合检索调试、标注评估与部门及个人授权。流程、权限边界和离线限制见[知识库使用与验收](docs/knowledge_center_plan.md)。

迁移至最新版本 `d06060000008` 后重启 API。原件通过文件与附件保存为不可变版本，知识库保存切片和向量索引。备用联调入口为 [http://127.0.0.1:15174/knowledge](http://127.0.0.1:15174/knowledge)，依赖 18001 API。

```bash
.venv/bin/alembic upgrade head
.venv/bin/python -m pytest tests/unit/test_knowledge_pipeline.py tests/unit/test_knowledge_multimodal.py tests/integration/test_knowledge_libraries.py -q
```

支持 PDF、Word、Excel、文本和图片。视觉识别与生成答案需配置可用的模型网关，默认关闭。配置方法、原件权限和引用边界见[知识库使用与验收](docs/knowledge_center_plan.md)。

新库的 Embedding 选项为本地 BGE 中文和千问 Text Embedding V4。知识库专属 RBAC、密级与部门等 ABAC 策略、资源 ACL 可在角色管理和知识库设置中配置。迁移 `d06060000006` 会为已有角色迁移原有文件权限对应的知识库权限。千问网关配置及权限边界见上面的使用说明。

知识库支持 Milvus REST v2 向量召回，以及父子、语义、句子、规则和固定 Token 切分。迁移至 `d06060000007` 后，在服务端配置 `KB_MILVUS_URI`，即可在新库选择 Milvus。已有库保留原存储。OCR、视觉描述和答案模型的配置及切分选型见[知识库使用与验收](docs/knowledge_center_plan.md)。

### 知识库与聊天快捷操作

「数据与知识库」有知识库、数据问答、数据源目录三个主入口。版本化知识库优先展示答案和引用，检索参数、候选排名与评估记录按需展开。原文件索引和评估位于「数据源目录」。

在工作台普通对话输入 `@` 查找最近会话。`@review-001` 和 `@quote-001` 会填入查询草稿，需再次发送。管理员可用 `@MCP`、`@Skill` 打开目录或选择受权快捷调用。`@Agent`、`@知识库`、`@引用` 支持资产调用、知识查询与本人的历史回答引用；明确的多个只读业务任务可按依赖并行执行。详见[目录、快捷操作与聊天执行](docs/catalog_and_chat_execution.md)。


## 通用 Agent 资产治理

「Agent 中心 → 创建编排 Agent」支持授权能力绑定、独立模型配置、不可变草稿、真实测试、发布、灰度、回滚、停用、实际执行回执。工作台可用 @ 选择已发布资产或在同一句话中执行多个明确的只读任务。权限默认收敛到创建人，租户隔离和底层资源 ACL 继续生效。详细操作、测试命令、实测及生产边界见[通用 Agent 治理与协作](docs/governed_agent_platform.md)。

新接口已通过本地 15174 → 18001 联调。15173 若还指向旧 API，应重启 API 服务使路由生效，避免重建数据卷。

## 产品界面升级

本轮统一工作区导航、品牌标识、冷白色页面与蓝色交互状态。Agent 中心增加深蓝资产总览、真实资产数量、版本及灰度状态，知识库列表展示当前可访问库、文档与异常数量。工作台保留实时事件和快捷命令。界面以当前租户实际数据为准。

体验入口为 [Agent 中心](http://127.0.0.1:15174/catalog/agents)，使用有目录管理权限的账号。知识库和工作台从左侧菜单进入。视觉参考图保存在 `generated_images/exec-486bcc8a-b92b-48ee-82db-39339405cd7f.png`。本轮使用 Vue 原生组件实现交互，参考图中的示意数字和虚构账号未进入产品。

### 工作台执行图与时间线

聊天流程图与「处理过程」共用执行事件。圆角节点和箭头展示调用与执行先后，蓝色虚线展示调度器记录的 DAG 依赖。点击节点查看来源、去向、状态和耗时。生成时可打开「查看实时流程图」。旧对话未保存详细事件时保留原审计节点，无法补回当时未记录的步骤。

聊天进行时点击「查看实时执行时间线」，历史回答展开「处理过程」后可查看时间线。时间轴显示服务端记录的开始偏移、耗时、状态和并发区间。「依赖图」展示调度器实际执行的子任务及其前置依赖。旧记录缺少偏移或依赖时保留步骤列表，不推测执行关系。

### 全站主题

主题源文件为 `apps/admin_web/src/assets/theme.css`。品牌蓝、深海军蓝、画布、表面、文字、边框与语义状态统一定义在此。工作台、审批中心、文件与附件、数据与知识库、Agent 中心、MCP 目录、Skill 目录、用户、角色、权限、菜单与审计页面共享主题。能力目录是导航分组。登录页和侧栏共用品牌标识，头像使用稳定的账号首字与蓝色纹理。头像按钮可点击查看账号信息。

修改品牌色时同步检查 Element Plus 的主色阶和文字对比度。主题测试位于 `apps/admin_web/tests/theme.test.mjs`。

## 配额管理

左侧「配额管理」给租户管理员使用。页面同时展示当前窗口已用次数、用户个人上限、治理网关 RPM/日预算、单次请求 Token 窗口，以及 LiteLLM 工作台密钥和模型限额。保存后写入数据库或调用 LiteLLM 管理接口，后续对话立即按新上限执行。客服账号访问该页会回到工作台，跨租户改别人的配额返回 404。密钥明文不会出现在页面或接口响应里。迁移版本 `d07010000004`。

## 沙箱管理

左侧「沙箱管理」查看审计、Coding 构建、预览和调试实例。沙箱按一次运行隔离，不按人或会话共用。列表按当前账号的角色权限、租户和按人授权过滤。详情页可看文件、指标、网络策略，所有者或被授权人可回收、续期、授权。到期实例由后台扫描销毁。调试沙箱创建时启用凭据代理，才能注入凭据。说明见 [沙箱管理](docs/sandbox_admin.md)。迁移版本 `d07010000003`。

## 平台治理工作台

在「Agent 中心 → 平台治理工作台」发现并注册 MCP/A2A 能力，配置动态计划、查看持久化任务、运行 Arena、审核回归样本和查看模型预算。编排 Agent 可绑定已授权的连接器，聊天调用使用持久化子图。模型价格、外部连接器及严格发布门禁需按部署环境配置。

配置示例、权限与恢复边界、压测和灾备操作见[平台治理工作台](docs/platform_governance.md)。迁移版本为 `d06060000011`。本地入口为 [Agent 中心](http://127.0.0.1:15174/catalog/agents)。

### 文件预览、撤销和 Nacos 目录同步

文件与附件支持直接预览 PDF、Markdown、图片、文本、CSV、JSON 和音频。Word、Excel 提供只读文本预览，复杂排版以原件为准。知识库原件页也支持 Office 文本预览。知识库可在当前在线版本点击「撤销本次发布」，恢复上一在线版本并保留记录。

任务暂停、继续、取消和重新执行位于「任务与编排 → 任务与恢复」。现有持久化子图只允许只读能力，远程写操作的通用补偿尚未接入。

Nacos 用于配置和能力发现。平台支持将 Agent、连接器和 Skill 的目录引用摘要同步为带内容指纹的 Nacos 配置，并回读校验。入口为「平台治理工作台 → 能力接入 → 同步目录摘要到 Nacos」。配置了 `NACOS_BASE_URL` 时后台每 60 秒检查变化，可用 `NACOS_CATALOG_SYNC_ENABLED=false` 关闭。同步方式与限制见[治理文档](docs/platform_governance.md)。

### 目录维护与任务续跑

Agent 中心支持版本化编辑和停用。MCP 目录可管理注册及授权。Skill 目录支持自定义技能的创建、修改和停用，并可绑定到编排 Agent。聊天输入 `@Agent`、`@MCP`、`@Skill` 可在当前对话选择授权资源。长任务在「任务与编排 → 任务与恢复」暂停后可继续，已完成的检查点会复用。取消后可重新执行，系统创建新任务并从头运行。远端只读请求可能重复执行，详见治理文档。

本地简历已导入私有知识库并通过真实检索。模型网关应用凭据在本次验证中返回 401，依赖模型的生成能力仍需配置有效凭据后验收。
