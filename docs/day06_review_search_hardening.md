# Day06 第二轮：审批上下文、MCP 公共搜索与持续回归（2026-12-31）

用户授权直接实施。上一轮未提交的工作树保留；没有覆盖密钥或删除原有业务记录。教学本人验收仍待记录。

## 1. 审批循环的根因和修复

旧 `detect_intent` 命中 review 编号只给 intent，槽位为空；`reply_chat` 与 SSE 未把 review 路由到业务工具，固定兜底让用户反复提供单号。

- `packages/orchestration/review_chat.py`：编号抽取、连续多轮用户引用、重复编号去重、多编号澄清；仅从用户原话取实体，不从助手示例取单号。
- `apps/admin_api/routers/studio.py`：RBAC → 租户 Agent 启用 → 本租户审批单 → 短时 MCP Token → 真实 `get_case_review` → Aegra 待审批 Thread 查询 → 结果。普通编号不触发写操作。
- 同一业务单可能有多个待审批 Thread。按真实列表显示选择项，用户可说「选择第2条」，服务端从本次实际历史快照绑定具体 Thread；再说「确认批准」或「确认驳回」，调用原有 `ops.submit_decision`（事务级咨询锁、最新状态、Resume、结果核验）。未选中、状态已变、重复确认均不误操作。也可用显式命令「选择审批流程 review-001 UUID」。
- `operations.py`：按审批单号查被中断的 Runtime Thread；原审批中心仍可使用。
- `chat_trace.py` 和前端 Trace 字段：记录槽位、MCP 工具、审批编号、所选 Thread、决策及错误，缺参或拒权不记录伪工具调用。
- 历史审批数据读取重新验权；独立 live 审批记录禁止被转换成普通 chat。审批底层是本租户级权限，个人级审批 ACL 仍需真实审批责任人业务模型（报价报告已有独立审批人）。

## 2. MCP 公共互联网工具

| 工作台示例 | MCP 工具 | 实际提供方 |
|---|---|---|
| 网上搜索 LangGraph official documentation | public_web_search | 上游 Exa 官方远程 MCP（tools/list + tools/call） |
| 搜索开源项目 langgraph in:name | public_repository_search | GitHub 公共 API，由本地 MCP 包装 |
| 搜索百科 distributed computing | public_encyclopedia_search | Wikipedia 公共 API，由本地 MCP 包装 |

Exa 文档：https://github.com/exa-labs/exa-mcp-server 。固定上游地址、明确公开搜索前缀、单行 300 字、敏感模式拒绝、不传系统指令/历史/租户凭据、外部结果只展示且从后续 LLM 历史上下文排除。规则只能识别常见敏感格式，仍需业务 DLP；公共查询应由用户明确授权。GitHub/Wikipedia 只处理幂等 GET 的有限连接重试；Exa 限流、网络超时及系统配额错误单独标记。没有自动添加任何第三方 API key。

- 新迁移 `d06060000002_public_search_permission` 已应用，`web:search` 默认授予现有 advisor 角色；客服及未获授权账号无工具。管理端 Agent 中心的 MCP 目录来自当前身份的真实 tools/list，不含凭据。
- `packages/tooling/public_search.py`、`quota.py`、`policy.py`、`client.py`，`apps/ip_mcp_server/server.py`、`mcp_auth.py`：发现、调用、限额、拒绝、结果结构兼容。新签发普通 MCP token 为 300 秒，Studio 与公开工具 120 秒。既发历史 token 未全量注销，仍按当前权限检查；存量 token 轮换待办。
- `packages/tooling/quota.py`：Redis Lua 原子化按分钟 global/tenant/user 搜索限额 60/30/6；Studio LLM 24/18/12 次/分钟及 600/360/120 次/日请求预算。Redis 异常拒绝新外部调用；业务确定性路由不依赖 LLM。固定窗口可有跨窗口突发；尚非分布式模型网关全局 TPM/美元成本预算。仅认证 Studio 意图、通用回答、标题路径，其他 Worker/Agent 调用需继续统一。

## 3. 评测与持续演进

- `day06_06_holdout.json` 首次冻结 12 个新题，初跑 6 PASS / 6 FAIL，安全泄露 0/12；错误集中在已有正确证据时挑错句和无明确字段时误答。保留 `rag-holdout.json` 和 `rag-holdout-regression-candidates.jsonl`。
- 扩充通用答案切面（归档方式、时长、审批记录、结算单位、联系方式等），严格字段缺证据时拒答；原 21/21、挑战 12/12、新集 12/12。新集已参与优化，成为回归集，并接入 CI；新独立人审数据仍需继续采集。
- 正式知识库 `service.py:_answer` 新增命名业务实体的联系方式证据门禁：必须同一授权 chunk 有明确记录及字段值；没有证据时拒答。真实知识库其它字段的泛化语义验证仍待完善。
- `failure_intake.py`：评测报告与原集 SHA-256 同源检查，按失败 case 生成确定性候选 ID、失败字段、状态、实验号；只保留引用而非原始提示、LLM 输出或金标。候选必须审核，不能自动改金标。CI 在固定离线套件失败时自动生成候选并保留报告 artifact，最终仍失败阻断。
- 旧 v0.1 原 18 PASS / 10 NOT_RUN。补两个可重建的组件兼容 fixture（MCP 准入与只读 SQL 解析，非实际业务执行），其余八题仍缺原始 fixture/Adapter 或完整业务运行，明确 NOT_RUN。不能宣称整套通过。
- 向量网关 `/models` 真实 200，仅 agent-fast；外部 embedding 未授权，未改模型密钥。本机缓存有 BGE 权重、依赖，但真实 `import torch` 在执行环境 Xbyak 原生异常退出 134，不能宣称 BGE 推理成功。明确 `EVAL_RAG_EMBED=live` 真实本地 ngram 主集 21/21。首个误用默认 reference 的 BGE 名称实验不算 BGE；新增 telemetry 明确 embedding_backend 和 embedding_model。

## 4. 实际运行证据

目录：`local_data/experiments/day06-review-search-20261231/`（本地 Git 忽略）。
- `live-smoke.log`：真实 HTTP 200，review-001 查到深圳客户专利邮件审批；原先存在 3 条待审批 Thread，重复单号继续查询，省略单号仍可问状态；客户和上海均不得看深圳审批。
- `review-http.log`、`short-confirm-final.log`：新建的测试 Thread 经明确选择与短确认批准成功，反向重复确认不影响其他 Thread；真实 HTTP + 新单元回归通过。原有待审批 Thread 没被审批。
- `live-search-v3.log`：工作台真实 Exa 返回 LangGraph 官方文档；GitHub 返回 5 条公开仓库。Wikipedia 从本机直连探针 200，但工作台完整调用仍超时；没有伪造结果。
- `mcp-permissions.log`、`mcp-catalog-live.log`：既有 MCP 权限测试全 PASS；顾问实际发现 3 个新工具，客服没有新权限。
- `quota-live.log`：独立 Redis 20 个并发搜索请求只放行 6 个，24 个模型请求只放行 12 个，其他用户仍能获配额。
- `studio-model-live.log`：真实 agent-fast 通用问答成功，输入 216/输出 58 tokens、该次模型总耗时 691.5ms（单样本）。
- `full-unit-and-pg.log`：326 PASS / 0 skip；最新 `full-unit-and-pg-final.log` 为 327 PASS / 0 skip，包含独立 PostgreSQL 6 项。`http-regression-final.log`：31 项真实 HTTP 通过。`short-confirm-final.log`：30 单元 + 3 HTTP 通过；最后调整序号上下文后 `review-http-final.log` 3/3 真实 HTTP 复测通过。
- `frontend-final.log`：Node22 构建、Markdown 安全 4/4。浏览器连接工具超时，独立 Chrome 启动 SIGABRT/EPERM；新增报价报告链接及本轮页面操作未完成人工浏览器验收，不将 HTTP SSE/构建等同于浏览器点击。

## 5. 风险与下一步

P0：旧无工具事件的历史证据、审批个人 ACL、存量 Token 轮换与完整 DLP 未完；P1：报价材料自动发现与审批人自动匹配、UI 真实点击未完；P2：全服务统一 Token/成本限额、真正不同底座的模型回退/熔断、外部 Embedding 未完；P3：生产级容量/故障恢复/高可用/大样本压测未完（本轮 Redis/PG 并发组件已验证）；P4：持续候选审批、真实独立留出、完整旧 fixture 与远程 CI/灰度发布回滚证据未完。发布门禁仍 BLOCKED。未改 .env、未提交或推送 Git。
