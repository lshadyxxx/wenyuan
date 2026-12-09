# Agent 基础能力缺口

只记录，未排期。按 Agent 项目的基础要求（链路追踪、评估集、预算阈值、工具边界）对照当前代码。"现状"来自 2026-12-09 的代码阅读，未做运行验证。

## 已具备的部分

- 预算阈值：Skill 任务最多 8 步、48 次模型调用、16 次工具调用、总时长 120 秒，单次工具结果不超过 32KB；咨询类请求最多 4 次模型调用（`backend/app/core/config.py:56`）。每次调用模型前先在数据库登记，额度用完就拒绝（`backend/app/modules/skill_runtime/model_budget.py:18`）。问答各阶段有独立超时和输出上限，上下文按 tokenizer 加余量准入，本地计数偏差过大时自动关闭（`backend/app/integrations/models/chat_budget.py:16`）。
- 工具边界：只有访问级别为 `read` 的工具能被调用（`backend/app/modules/capabilities/registry.py:36`）；Skill 阶段声明 `allowed_tools`，加载时校验（`backend/app/modules/skill_runtime/loader.py:97`）。
- 业务事件：`run_events` 按序号记录运行事件，工具步骤带耗时和重试次数；Skill 执行记录含 Skill 内容哈希、已确认输入、步骤、资料和校验结果。
- 问答评估集：`backend/tests/qa_routing/cases.v1.json` 共 82 个案例，`run_baseline.py` 用真实模型跑基线并保存完整证据。

## GAP-1 链路追踪

状态：设计已确认（`docs/specs/agent-tracing.md`），未实施

### 现状

- `run_events` 的事件类型为 `answer_delta`、`stage_changed`、`run_finished`、`history_compaction`、`agent_step`、`activity`，用于前端流式展示，不是调用级的追踪记录。
- 模型调用登记表 `model_dispatches` 只有 id、phase、method、status、时间（`model_budget.py:36`），没有 token、耗时、模型名和错误详情。
- 供应商返回的 usage 由 `prompt_usage` 提取，只用于 tokenizer 偏差检测和一条 info 日志（`chat_budget.py:53`），不落库。
- 运行时不保存实际发送的 prompt 和模型原始返回；只有离线基线脚本 `run_baseline.py` 会保存。
- request id 只在 API 层生成（`backend/app/api/middleware.py:36`），未见传到 Celery 任务和 MCP 调用。
- 未接 OpenTelemetry、Langfuse、Phoenix 等追踪工具；后端日志调用约 11 处。
- 只有记忆抽取有 prompt 版本号（`config.py:126`），问答、规划、Skill 的 prompt 改动在运行记录里看不出来。

### 问题

- 无法回答"这次运行调了几次模型、各花了多少 token 和时间、哪一步慢、哪一步出错"。
- 无法从生产运行中取样做离线回放。
- 出问题后无法确定是 prompt、模型还是工具 schema 的改动造成的。

## GAP-2 Token、延迟和费用不落库，阈值无法校准

状态：未实施，依赖 GAP-1

### 现状

- 当前阈值是估出来的初值，`docs/plans/optimization-backlog.md` 也写明"待基线数据调整"。
- 基线 README 说明现有适配器不暴露计费 token 和费用，记为 unavailable。

### 问题

- 没有每次调用的 token 和耗时数据，就算不出 p50/p95，阈值只能靠猜。

### 方向

- GAP-1 落地后跑一遍基线，按 p95 加余量重新设定步数、调用次数和超时。

## GAP-3 没有金额预算和按用户、按天的总量限制

状态：需求已对齐（`docs/specs/usage-quota.md`），未实施，依赖 GAP-1。2026-12-09 定为只告警、不拦截的用量额度（按 token，工作空间和每账户各有日、月两个阈值），所以不再等 GAP-2 校准；费用上限和超额拦截暂不做。

### 现状

- 预算只限制单次运行的次数和时间，没有费用上限，也没有每用户、每天的累计限制。

### 问题

- 单机自用影响小；多人使用时无法控制总支出。

## GAP-4 Skill/SOP 没有真实模型评估集

状态：未实施

### 现状

- `backend/tests/skill_runtime` 测试较多，主要验证流程逻辑。
- 基线 README 写明：当前没有针对新 QA、Skills、MCP、个人记忆或计算器的交付声明。

### 方向

- 为利润核算、补货复核各准备 10 到 20 个真实模型案例，覆盖正常路径和缺参、工具失败、用户改主意等失败场景。

## GAP-5 评估判分靠人工，没有定期回归

状态：未实施

### 现状

- `catalog.py` 只判断可观察的硬条件，语义判定由 agent 逐条阅读回答后记录。
- 仓库没有 CI 配置，回归需要手动运行。
