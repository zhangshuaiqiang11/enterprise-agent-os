# Day06-08 · 基础设施专项评测与产品回归

## 证据等级和发布边界

- **reference**：43 个教学对照用例。14/43 → 43/43 属于隔离模拟，不能证明 OpenSandbox、MinIO、Celery 或线上 RAG 已通过。
- **project_component**：28 个固定用例，直接运行真实项目的权限决策、工具白名单、检索排名、DAG 编译、记忆缓存键、对象键、文件头、SQL 解析和队列状态函数。相同数据与 evaluator 0.2.1：24/28 → 28/28（4 个修复，0 个回归）。不包含真正的 LLM、RAG ACL 查询或实际 broker 消费。RAG 小样本只含 1 个有答案与 2 个无答案场景：Recall@1、Precision@1、MRR、NDCG 均为 1.0，无答案准确率 2/2；样本量极小，仅用于回归机制验证。
- **production regression**：最初从原始源码运行 15 个针对性 badcase（15 未通过），候选全部通过。另加沙箱报告合同、项目 Benchmark、冻结/删除绑定与 ACL 撤回后读取回归。全部仓库单测及 Day06 新增测试运行结果：261 passed，其中 6 个 PostgreSQL 夹具实验（真实 SQL、真实 FileService 查询、RLS、只读、并发条件更新、Studio 范围）；其余含 mock、纯函数、SQLite 等。未进行线上部署。
- **live**：现有 Day06-03 的 33 条，21 PASS，12 NOT_RUN（未授权付费模型）；旧 Day06-01 的 28 条，18 PASS，10 NOT_RUN（缺少原始 Adapter）。缺失不能用离线近似观测冒充通过；发布始终待验。无生产基线、峰值性能、真实模型幻觉率、真实沙箱逃逸成功率或端到端运营 SLO 结论。

同一数据 SHA-256、同一评分版本、相同范围和相同依赖才允许成对比较。关键断言异常或缺失记为 UNOBSERVED，并阻断 Gate。基础设施完整性红线采用 100% 实验用例通过；线上指标需基于独立数据、统计置信区间和业务负责人签字。

## 如何复现实验

先用开发隔离环境运行；下列环境变量仅用于离线单元测试，不是生产凭证：

```sh
export PLATFORM_DB_USER=fixture PLATFORM_DB_PASSWORD=fixture
export PLATFORM_DB_HOST=127.0.0.1 PLATFORM_DB_PORT=15488 PLATFORM_DB_NAME=postgres
export JWT_SECRET_KEY=fixture-only-not-a-production-secret
export JWT_ISSUER=fixture JWT_AUDIENCE=fixture EVAL_LIVE_MODEL=0
uv sync --locked --group dev
uv run pytest tests/unit tests/day06 -q
uv run python -m packages.evaluation.engine \
  --dataset packages/evaluation/datasets/day06_04_08_project.json \
  --target-version "$(git rev-parse HEAD)" --out /tmp/project-eval-$(date +%s).json
cd apps/admin_web && npm ci && npm run build && npm run test:markdown
```

PostgreSQL 专项须使用独立端口 15488 的一次性数据库、fixture 用户和测试密码。禁止连生产 DB；测试会创建测试角色、表和 iam schema，并用事务清理。文件中心现有浏览器测试用 `CHROME_BIN` 指向实际 Chrome。沙箱、队列、模型、跨租户和完整报价链路的 live tests 应在单独部署的 staging 实例运行，核验真实日志和数据源，不能将本地组件 Gate 当生产 Release Gate。

## 工程改动与决策

| 风险 | 修复 | 可观察证据 |
|---|---|---|
| 未授权访问文件列表和其他人的草稿/归档 | 统一 RBAC、Agent chain、ACL、tenant，数据库过滤；所有者/管理者保留归档元数据用于恢复 | HTTP 403，SQL 返回行 ID 集 |
| 相同文件/租户前缀碰撞 | 拒绝非法标识、版本、哈希与扩展名 | 对象 key 生成拒绝码 |
| 任务附件执行期间被换绑 | 行锁、运行状态检查、已删除 run 拒绝 | BINDINGS_FROZEN / RUN_NOT_FOUND |
| 报告无效仍 Completed | 宿主比对 manifest ID、version、hash、大小、重复项；结算再次 fail closed | SANDBOX_REPORT_INVALID / job.failed |
| 重试耗尽不可辨认 | retry_exhausted 随 job.failed 事件落档 | 末次 attempt 状态 |
| 隔离记忆键冲突与 TTL 语义错误 | JSON tuple 哈希 v2、过期值不写、无 TTL 时 PERSIST | 最新缓存版本；需在真实 Redis 再验 |
| 无效 query plan 丢筛选条件 | 检查 metric 类型、limit 真整数、金额范围和适用性 | invalid_metric / row_budget / invalid_filter |
| 无法评分被误判为零关键失败 | ERROR/NOT_RUN 保留 UNOBSERVED 检查、覆盖率 | critical_unobserved、all_case_pass_rate |
| Studio 无差异证据 | 仅当前租户当前 owner 未删除 run；实际事件与隔离参考分开 | seq、attempt、cleanup、状态；无标签时 UNOBSERVED |

v2 cache key 切换会产生冷缓存；上线先做灰度验证，避免混合版本 Worker 并存。Redis outbox 的失效与迟到写入竞争仍需 live 并发评测。现有任务台账已保留失败 attempt，新增 retry_exhausted 标记；本次没有引入 broker 独立 DLQ 队列或自动重放机制。文件管理列表仍允许 owner/manager 查归档元数据，内容读取和沙箱执行维持现有更严格策略。

## 后续发布门槛

对真实服务逐条采集：租户泄露次数、授权拒绝率、沙箱越界被阻断/清理率、重复副作用率、任务成功和重试耗尽率、文件 hash 和版本一致率、Text2SQL execution accuracy、引用覆盖、业务审计一致性、trace coverage、端到端延迟 P95。正确性按独立黄金标签比较，未执行场景单列；安全红线零容忍。在十课收官前仍需实测真实模型、OpenSandbox + MinIO + Redis worker、多 Agent 执行轨迹、RAG 知识库 ACL、授权热更新以及并发、压力、成本和发布回退。
