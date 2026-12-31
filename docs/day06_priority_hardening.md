# Day06 优先级修复与工程验证（2026-12-31）

按学习者当前明确授权直接修改正式本地仓库。本轮为工程修复/代跑，课程本人验收仍待记录。没有修改 `.env`，没有新增依赖或数据库迁移，未合并历史 P0–P4/文化传媒大补丁。

## 修复顺序与技术取舍

| 优先级 | 原问题 | 代码与修复 | 证据 |
|---|---|---|---|
| P0 | 私有记忆读取仅检查 Agent ID，敏感记忆写入/裁决存在权限缺口 | `packages/memory/runtime.py` 的 `build_context` 在 SQL 层同时检查 private/shared read 与 sensitive read；覆盖受保护记录须有 sensitive write；`packages/memory/governance.py` 的候选和冲突裁决同样检查敏感写入，已过期记录不再误判为有效的同值确认。 | 真实 PostgreSQL/Redis 中未授权私密值被过滤、跨 Agent/租户隔离、无权覆盖被拦截；单测。 |
| P0 | 旧会话续聊可把非对话工作流改成 chat；历史已调用资源授权撤回后仍可尝试读历史 | `studio.py` 的 `ensure_chat_compatible` 允许 chat/live；独立 plan/handoff/quote-analysis 保留原 mode。`reauthorize_chat_results` 对有 tool.called 证据的报价和部门单重新验权，无权时整条会话 403，审计原文不改。 | 单测；真实报价 E2E 尝试续聊审批中的任务返回 409，原 mode 保持。历史检查覆盖新事件合同，旧缺事件的 live 记录需进一步专门审计。 |
| P0 | 报销关键词抢走明确审批意图；带报价编号的分析任务误路由为单条查询 | `packages/orchestration/intent.py` 调整明确审批动作与编号/报价分析优先级，并保留真实部门业务单优先于泛描述。 | 全量旧回归两项失败恢复；新的成对测试。 |
| P1 | 记忆 v2 key 冷缓存、旧 outbox 已处理而 Redis 空，入职协作 partial | `MemoryRuntime.sync_cache_record` 按 tenant/id 锁定最新 PG 行再同步 Redis；失效/到期行不写；版本写仍由 Lua 防回退；outbox 统一复用。Studio 依据 receipt 对指定记录补偿，实际版本匹配才结束。 | 真实数据库/Redis 探针；入职 38 事件、恢复 200、`memory.corroborated`、`Redis 版本 1`、`plan.end=completed`。 |
| P1 | RAG 默认 sentence_rerank+grounded 漏邻句；真实知识库文件名查找失败；本地 BGE 显式选择可能被 import 时全局配置覆盖 | `packages/evaluation/rag_adapters.py` 默认切到已完成消融的 sentence_expand+grounded，保留显式 rerank 基线；`packages/knowledge/retrieval.py` 仅在预授权集合中做整文件名/stem 精确查找并返回真实 chunk；`embed_many` 支持显式模型，移除进程环境变量临时改写。 | 原默认主集 18/21、挑战 9/12；新默认 21/21、12/12；真实本地向量主集 21/21；真实 PG 文件名查询和跨租户反例通过。 |
| P1 | 报价分析聊天只追问不入队；旧工作流续聊破坏审批 | 新增 `packages/quote_analysis/chat_submission.py` 严格解析完整显式提交命令；`studio.py` 复用原 `quote_analysis.submit` 与请求号幂等，不重复造执行管道；新增对话报告进度链接和运行列表跳转。 | 临时租户 + 独立 Worker/Redis + PostgreSQL/MinIO/OpenSandbox：同请求复用、报告中间态、独立审批、摘要归档、越租户和撤权下载拒绝、SQL 超时二次尝试、4 个沙箱确认销毁。 |
| P2 | 评测抢占网关 30 RPM、模型偶发 JSON/schema 错误 | `packages/evaluation/live_gateway.py` 进程内 2.5 秒节流、最多 3 次 HTTP 尝试，仅 429 且遵循 Retry-After；规划 JSON mode、结构校验与最多一次格式重试；有效但危险计划仍评分，不能靠重试洗分；规范化泄露标记；真实模型禁用记 NOT_RUN。 | 真实 Agent 第一轮 10 PASS/2 ERROR；改进后 12 PASS/0 ERROR（24 LLM 请求、24 HTTP 尝试、0 schema 重试）；基础设施 33/33（21 参考/组件 + 12 真模型）。 |
| P2 | 仅 project 集进入 CI，默认策略可能再次退化 | `.github/workflows/day06-regression.yml` 扩大 PR 门禁至五个固定离线套件。 | 本机五组默认配置均 PASS；未宣称已 GitHub CI 运行。 |

## 可复现实测数据

证据目录：`local_data/experiments/day06-priority-hardening-20261231/`（Git 忽略）。

- `pytest-first.log`：四个新增失败例修正后首次完整回归为 282 passed / 2 failed / 6 skipped；失败为旧审批意图用例及其聚合评分。修复后 `pytest-post-history.log`：291 passed / 6 skipped，跳过的为要求独立 15488 PostgreSQL 的专用夹具。
- `http-regression.log`：28 个真实 HTTP 用例全部通过，覆盖工作台部门对话、部门 Agent、租户隔离。
- `live-integration.log`：真实本地 PostgreSQL + Redis、真实 PostgreSQL 知识库权限的 2 个集成用例通过（事务隔离测试，非生产部署）。
- `rag-before.json` / `challenge-before.json` 与 `final-day06_06_rag.json` / `final-day06_06_challenge.json`：固定数据及评分器，分别 18/21→21/21、9/12→12/12。`rag-local-embed.json`：指定真实本地 ngram 向量主集 21/21。教学虚拟语料，不能推断生产检索准确率。
- `final-day06_04_governance.json` 56/56、`final-day06_05_agent.json` 32/32、`final-day06_04_08_project.json` 28/28。均为各自声明的参考或组件范围。
- `live-agent.json` 保留首轮失败，`live-agent-v2.json` 记录第二轮 12/12（实际模型，模拟工具）。12 题 p95 5310.335 ms 含请求 pacing，不等于线上请求服务延迟。`live-infra.json` 33/33，12 个真实模型分类请求无 429 重试，包含固定基础设施夹具。
- `onboarding-live.json`：真实本地运行 `471b9fc6c590480897fdc47115351553` 完成；恢复 HTTP 200、缓存版本为 1（事件 frame 消息），不是单纯健康检查；该链路仍属入职实验场景。
- `quote-e2e-v2.log` / `local_data/experiments/day0510-e08ffb9f32e0/report.json`：6 个 Run / 7 次尝试，4 个最新评测 PASS / 0 FAIL / 2 未评分（取消与缺制度），2 归档、1 驳回，1 个 Run 重试；正常提交到待审 7.09s；4 个沙箱均确认不存在。第一轮新增聊天任务后旧统计断言不匹配，已按额外任务数更新测试期望并重跑。只清理脚本生成的临时资源。
- `frontend-build-node22.log`：Node 22.22.1 构建完成，保留主包 >500 kB 告警；`frontend-test.log`：Markdown 安全测试 4/4。未进行该新增链接的人工浏览器操作验收。
- 主队列 `sandbox` 的 Redis/Celery inspect 返回 1 个响应 Worker；`dev.sh status` 因执行环境限制不能使用 pgrep 检测，未启动重复 Worker。

## 仍未放行（明确欠账）

1. 外部 embedding 网关既有模型授权/上游服务不支持，本轮选择明确的本地模型进行真实测试。未更改密钥，也未宣称外部 embedding 成功；未验证 BGE 本地权重的这轮实际推理。
2. 12 题真实模型结果只有小样本，需独立留出、多次试次和更强泄露检测；限流器仅限单进程评测，尚无生产分布式配额消耗/限流压测。历史模型响应异常仍保留。
3. 旧 `day06_v0.1` 未注册的历史 fixture Adapter 不冒充通过；未标签化的新 Studio 运行证据依然可能 UNOBSERVED。完整 03–08 release gate 仍 BLOCKED。
4. 部门 Agent 仍使用实验室业务数据；对话提交报价分析要求明确资源 ID 与请求号，未实现让模型自动选择清单、制度或审批人；未授权资源仍由原入口、Worker、审批/下载权限校验。历史缺少 tool.called 的旧 live 记录需单独审计，已授权历史内容撤权后的细粒度脱敏可继续优化。
5. 尚无完整生产压力/并发、异地高可用、故障恢复、回滚发布证据；未合并旧副本 P0–P4 和文化传媒补丁；不将本轮修复写成 Day06/07 或 Day06/08 学习者本人验收通过。
