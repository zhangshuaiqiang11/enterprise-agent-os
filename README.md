# Enterprise Agent OS

面向企业的多 Agent 运行、协作与治理平台。通过统一身份、能力目录、权限链、任务运行时和可追踪工作流，将异构 Agent、MCP/Skill、业务数据与知识库接到同一工作台。

> 当前为本地工程实战项目，部分组件及真实基础设施已联调；生产发布门禁尚未放行。实操进度以本机 `PROGRESS.md` 为准。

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

审批编号命中后实际调用授权 MCP 查询；多个待审流程先选择，明确确认才执行原审批管道。短确认必须绑定当前会话上一轮真实待审 Thread，不会把模型生成的 ID 当作批准对象。外部搜索只接受用户主动提交的公开词，要求 `web:search` 权限；外部结果不进入后续模型指令上下文。管理员可在 Agent 中心查看当前身份的真实 MCP 工具目录。Exa 官方远程 MCP、GitHub 及 Wikipedia 公共 API 的失败不会伪装成搜索成功。

配额（可继续按业务调优）：实际 Redis 原子化按分钟搜索 60/30/6、Studio LLM 24/18/12（全局/租户/个人），模型日请求预算 600/360/120；范围仅 Studio 与搜索，不等同全平台 Token/费用预算。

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

## 文档与验收

- [Day06-08 基础设施专项与产品回归](docs/day06_08_enterprise_regression.md)
- [2026-12-31 优先级修复与证据](docs/day06_priority_hardening.md)
- [2026-12-31 审批、公开 MCP 与持续回归](docs/day06_review_search_hardening.md)
- [Day05-08 真实知识库与评测](docs/day05_08_evaluation.md)
- [Day05-09 Text-to-SQL](docs/day05_09_query.md)
- [Day05-10 报价工作流](docs/day05_10_quote_analysis.md)
- [Day06-01 报价评测与观测](docs/day06_01_quote_evaluation.md)
- [部门 Agent 与业务单](docs/day06_department_agents.md)

本地实验的报告和语料保存在 Git 忽略的 `local_data/experiments/`。参考实现、真实组件、真实模型和真实平台结果分开记账。发布需要完整独立留出数据、真实安全/压力/故障测试和业务验收，不允许用离线满分或小样本代替。
