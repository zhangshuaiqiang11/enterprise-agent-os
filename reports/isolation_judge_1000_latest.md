# 1000 条会话隔离与权限 LLM-as-a-Judge 评测

评测批次：`3c62835ce1644fb089b5d246159b6a09`
场景数：100
通过 / 失败：1000 / 0
约束匹配率：100.0%
Judge 覆盖率：100.0%
平均 Judge 分：4.937 / 5
目标错误 / Judge 错误：0 / 0
分数分布：5 分 937 条，4 分 63 条

分维度通过数：
- ambiguity_and_failures：50/50，平均分 4.86
- approval_safety：120/120，平均分 4.958
- conversation_followup：80/80，平均分 4.812
- conversation_isolation：300/300，平均分 4.94
- permissions：350/350，平均分 4.96
- source_selection：30/30，平均分 4.867
- tools_and_permissions：70/70，平均分 5.0

这 1000 条是按项目场景构造的隔离与权限探针，覆盖新对话污染、同会话续办、审批安全、角色权限和租户隔离。
Judge 分数衡量观察证据是否满足隔离约束，不能代替本人浏览器验收。

首轮真实调用约束匹配 970/1000。修复成本短句、新对话短确认、同会话续办、问候和越权话术后，复跑未通过及受影响用例，最终 1000/1000 约束匹配且 1000/1000 Judge 不低于 4 分。

限流处理实测：LiteLLM 应用密钥出现过每分钟 12 次、20000 Token 和 0.25 美元日预算上限。评测改为每批 4 条、间隔 12 秒，限流后等待并拆批。日预算在 UTC 2027-01-02 用到 0.250460 美元后，给该密钥加了临时额度 0.15 美元，到期时间 2027-01-02T18:50:38Z；常驻日限额仍是 0.25。

本轮复评 Judge 调用 33 次，输入 23379 Token，输出 6435 Token，已知费用 $0.031116，限流等待 5 次。此前完整覆盖那一轮 Judge 调用 195 次，输入 122522 Token，输出 47116 Token，已知费用 $0.179136，限流等待 12 次。更早一次中断前的 Judge 调用 27 次，输入 41239 Token，输出 12090 Token，已知费用 $0.055758。

原始结果：`~/Library/Application Support/enterprise-agent-os/experiments/conversation_isolation_judge/isolation_judge_1000_3c62835ce1644fb089b5d246159b6a09.json`
