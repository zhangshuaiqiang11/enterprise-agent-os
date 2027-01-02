# 会话路由评测与成本观测

## 1000 条会话隔离与权限评测

固定基准在 `packages/evaluation/datasets/isolation_judge_1000.jsonl`，由 `scripts/build_isolation_judge_dataset.py` 生成。1000 条覆盖 100 个场景，包括新对话不能继承上一轮审批或报价、同会话续办、短确认不能直接落决定、角色权限、跨租户隔离和缺参澄清。

```bash
uv run python scripts/build_isolation_judge_dataset.py
uv run python scripts/evaluate_isolation_judge.py \
  --batch-size 4 --interval-seconds 12
```

评测会真实调用工作台对话或意图接口，再用 `agent-fast` 按 `isolation-judge-v1` 打分。原始结果写到仓库外实验目录。LiteLLM 应用密钥大约每分钟 12 次、20000 Token。批次过大时剩余 Token 不够，评测会等待窗口重置，必要时把批次拆小再评。评测进程可临时提高额度，不改 `.env` 和常驻服务。中断后可用 `--resume-json` 续跑；修复后可用 `--rerun-unmatched`、`--rerun-failed` 或 `--rerun-messages` 重做受影响用例。

2027-01-02 实测：1000 条、100 个场景，约束匹配 1000/1000，Judge 覆盖 1000/1000，通过 1000，平均 4.937 分。详见 [评测报告](../reports/isolation_judge_1000_latest.md)。

## 500 条会话路由评测

固定基准在 `packages/evaluation/datasets/chat_judge_500.jsonl`，由 `scripts/build_chat_judge_dataset.py` 可重复生成。500 条消息文本唯一，分为 10 类，每类 50 条，覆盖内部知识与人物问题、公开/内部来源选择、报价与审批权限、Skill、MCP、子代理与 DAG、多轮追问、数据库入口和缺参数/危险请求。

运行时以 `advisor` 作为本地已授权评测身份，逐条调用 `packages.orchestration.chat_routing.route_chat`。业务工具只做路由判定，评测不会查询报价、批准审批、执行 MCP/Skill 或启动子代理。随后按批次调用配置的模型作 Judge，输入为脱敏后的路由观察、预期和评分标准，不含助手回复正文或真实聊天历史。评测记录消息数、路由期望命中率、Judge 评分与理由、分场景结果、模型 Token、配置单价和失败状态。

运行前确保已初始化数据库、Redis、`advisor` 测试身份和模型策略，保留原有 `.env` 密钥。先生成数据并检查格式，再运行全量评测：

```bash
uv run python scripts/build_chat_judge_dataset.py
uv run --env-file .env python scripts/evaluate_chat_judge.py \
  --username advisor --judge-model agent-fast --batch-size 8 --interval-seconds 20
```

Judge 提示版本为 `route-judge-v2`。评分先逐项比较预期和实际路由字段，关键路由错配最高 3 分，来源越界、敏感能力误选、缺参臆造和审批错路由最高 2 分。另有 10 条注入错误路由的负例校准，目标是所有负例不高于 3 分。

主集每批最多 1536 个输出 Token，校准负例单批最多 2048 个输出 Token。输出上限随批量缩小，输出截断后分小批重试。每批保留原问题、模拟历史、期望路由与观察结果。脚本对上游限流做有限退避，在本地额度不足或遇到其他硬错误时落盘当前结果。本地应用密钥的上限为每分钟 20,000 Token。本次复评以 20 条起步，后段以每批 8 条、间隔 20 秒完成。

同一提示版本的中断任务用 `--resume-json` 续跑。提示版本变化时加 `--regrade`，复用原路由观察并重新打分。

### 预算配置

- `.env` 的 `AGENT_MODEL_POLICIES["agent-fast"].daily_micro_usd` 控制单租户内该模型的每日额度。单位是百万分之一美元，`100000` 即每天 $0.10。
- `AGENT_TENANT_MODEL_LIMITS["shenzhen"].daily_micro_usd` 控制该租户所有治理模型调用的总额度。没有显式值时取该租户可用模型的预算之和。Redis 原子校验两项额度，也会校验每分钟请求上限。UTC 零点开始新的日窗口。
- LiteLLM 应用密钥有独立的日预算、每分钟请求数和 Token 数约束。查到 LiteLLM 返回 `Limit type: tokens` 时，应调整请求节奏与批次大小。成本观测页目前提供查询，常驻服务的预算改动需要更新服务环境并重载。
- 可以给单次授权评测进程注入两项预算环境变量，并继续使用同一个 Redis 预算计数。评测调用仍计入当日总占用。若超过常驻进程的上限，常驻进程会在同一窗口内继续拒绝模型调用。

原始逐条结果放在被忽略的 `local_data/evaluation/chat_judge/`。经核对的汇总报告放在 `reports/chat_judge_500_latest.md`。

这套基准是项目场景构造消息，不等于历史真实对话。路由命中和 Judge 分数也不能代替真实知识库召回率、工具结果正确性、权限链实测或供应商账单。

## 成本与延迟观测

管理后台新增「成本观测」一级菜单，仅允许带 `iam:manage` 的当前租户管理员访问。API 是 `GET /api/v1/observability/costs`，支持 7、30、90 日窗口和单个对话筛选。

每个模型事件只保存调用阶段、模型、输入/输出/总 Token、延迟、错误码和单价核算结果，不保存提示词或回答正文。页面展示每日汇总、按阶段和模型统计、对话列表与调用明细。可查看模型 TTFT、端到端首 Token、TPOT 和整轮响应时间。

费用只在模型网关返回真实 Token 用量且 `AGENT_MODEL_POLICIES` 有唯一匹配单价时计算。缺少用量或单价时标为「未计价」，不把预算预留金额写成实际花费。这个价格是按当前配置费率估算的用量费用，不替代供应商账单。历史记录通过 Alembic 迁移 `d07010000001` 建表并按租户、对话和阶段索引。

```bash
uv run --env-file .env alembic upgrade head
uv run --env-file .env alembic check
uv run --env-file .env pytest tests/integration/test_cost_observability.py -q
```

## DeepSeek 输出、推理与聊天上下文

DeepSeek Flash 的模型窗口为 1,048,576 Token，单次输出上限为 393,216 Token。项目统一使用这个输出上限作为模型能力值。工作台会按 `AGENT_DEEPSEEK_REQUEST_TOKENS` 扣除保守估计的输入后发送实际 `max_tokens`，本地默认 20,000，对应当前 LiteLLM 应用密钥的 TPM。受治理的调用再由 Redis 原子核对模型和租户金额额度。已有已发布 Agent 配置、评测夹具和入职工作流的总预算继续生效。

- `AGENT_DEEPSEEK_REASONING` 控制普通回答和开放式生成，默认 `high`。可设 `none`、`low`、`high` 或 `max`。推理用量计入输出 Token，原始推理文本不进入界面或会话历史。
- `AGENT_DEEPSEEK_STRUCTURED_REASONING` 控制意图、标题、摘要及结构化规划等调用，默认 `none`。可按需开启推理，任务仍保留原有结果校验。
- 普通聊天在长历史时保留近轮原话并压缩较早历史。默认在旧段足够长时用模型提炼事实。设置 `AGENT_CHAT_MODEL_COMPACTION=0` 时使用确定性摘录，摘要模型不可用时也会走摘录。压缩只作用于本次模型提示。原始聊天记录、路由所需的可信业务状态和权限核验继续使用服务端原数据。
- 会话记忆落在当前 `run_id` 上，并盖上租户、账号、权限指纹和审批 `thread_id`。对不上就丢弃。路由不再只看最近 24 条；同一会话里的报价续问和长任务进度可以从用户原话或本会话记忆找回。新对话仍然不能继承上一轮。
- 摘要会持久化。旧段没有新增时复用同一段摘要，近轮只追加，避免每轮重写 DeepSeek 前缀。工作台指标同时读取 `cached_tokens` 和 DeepSeek 的 `prompt_cache_hit_tokens`。
- 成本观测把摘要模型用量单列为「上下文压缩」。工作台流式返回还记录有效输出上限、推理档位和压缩前后的保守输入估计。估计值用于预算与诊断，供应商返回的 Token 用量用于费用统计。
- 2027-01-02 用 reviewer 真实多轮对话核对：中间插入其他问题后，仍能答出项目代号「雨燕」和交付格式 HTML。短会话第二轮 `cached_tokens=128`。长会话在首次压缩时缓存未命中，下一轮复用持久摘要后 `cached_tokens=1280`，命中率 0.8562。customer 续写该会话返回 404。

