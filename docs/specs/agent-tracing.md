# 调用级链路追踪设计

状态：设计已确认（2026-12-09）。第一期已实施，2026-12-12 按 `docs/specs/telemetry-design.md` 第 1 节的修正同步本文。对应 `docs/plans/agent-foundation-gaps.md` 的 GAP-1，为 GAP-2（阈值校准）和 GAP-3（用量额度）提供数据。

本 spec 是能力中心"链路追踪"和"用量额度"的第一期：只做采集、落库、汇总和读取接口。第二期的界面、用量额度和告警见 `docs/specs/usage-quota.md`。`docs/plans/optimization-backlog.md` 的 OPT-2 已并入本 spec，不再单独建 `model_calls` 表（2026-12-09）。术语见 `CONTEXT.md`。

## 已定

- 追踪数据存在问源自己的 PostgreSQL 里，字段名按 OpenTelemetry GenAI 语义约定取。OTel 导出作为第二阶段，用 `.env` 开关控制，默认关闭。
- 默认只存哈希和元数据。prompt 和模型响应的全文由 `.env` 开关控制，并设保留天数。
- 问源未来给公司内部员工使用。追踪记录必须带账户，查看权限要区分管理员和普通成员。
- 元数据保留 180 天，全文保留 7 天。
- 普通成员可以查看自己运行的 span 明细，不含全文。
- 界面不展示全文。全文只供离线回放脚本使用（2026-12-09 修订，原为"管理员可查看全文"）。
- 第一期只覆盖聊天模型调用和工具调用；rerank 和查询 embedding 放到后面。
- 单价按人民币配置。

## 目标

1. 回答"这次运行调了几次模型、每次用了多少 token、花了多长时间和多少钱、哪一步出错"。
2. 按用途（规划、评审、回答、压缩、Skill 各阶段、记忆抽取）统计 p50/p95，用来校准阈值。
3. 按账户、按天汇总 token 和费用，为 GAP-3 的限额提供数据。
4. 打开全文开关后，能取出一条运行的完整调用序列做离线回放。

不在本期范围：rerank、查询 embedding、文档索引阶段的批量 embedding、追踪界面（第二期）、OTel 导出、RAG 指标（见 `docs/plans/telemetry-roadmap.md`）。

## 现状依据

- 所有聊天模型调用都经过 `Models` 的 `invoke`、`invoke_sync`、`invoke_tools`、`stream`（`backend/app/integrations/models/chat.py`）。另有第五个方法 `verify`，内部调用 `invoke`。`Models` 的构造点有问答 executor、记忆抽取、检索 agent 和启动探测；Skill 运行时在外面包了一层 `BudgetedModels`。
- 供应商 usage 已由 `prompt_usage` 提取（`backend/app/integrations/models/chat_budget.py:53`）。目前只读了输入 token，没有读输出 token，而且只在 tokenizer 准入模式下读取。
- 流式调用只在 tokenizer 模式、DeepSeek 端点且模型为 `deepseek-flash` 时设置 `stream_options.include_usage`（`chat_budget.py:116-122`），其他情况拿不到流式调用的 usage；`stream` 还丢掉了所有块的元数据。
- `messages.usage` 列已存在，但没有代码写入，也没有代码读取（`backend/app/modules/conversations/models.py`）。
- 预算登记 `model_dispatches` 不是一张表，而是 `SkillTask.runtime` 或 `Message.execution_context` 里的 JSON 列表，只有 Skill 路径的 `BudgetedModels` 会登记（`skill_runtime/model_budget.py:18-53`）。
- 记忆任务 `MemoryJob` 只关联用户消息，不知道属于哪次运行（`memory/models.py:217-244`）。
- 每次工具调用已写入 `capability_calls` 表（`capabilities/registry.py:245-248`）。
- MCP 客户端已发送 `X-Wenyuan-Run-Id` 和 `X-Wenyuan-Account-Id` 请求头（`backend/app/modules/skill_runtime/mcp_client.py:43`）。
- 工具调用结果已在 Skill 执行记录里保存 `result_sha256`、耗时和重试历史（`backend/app/modules/skill_runtime/graph.py:541`）。

## 数据模型

新增表 `trace_spans`，每行对应一次模型调用或工具调用。

| 字段 | 说明 |
|---|---|
| `id` | span id |
| `trace_id` | 运行 id，即 assistant `messages.id`；不属于任何运行的调用（如记忆后台任务）为空 |
| `task_id` | Skill 任务 id，任务跨多次运行时用来串联；可空 |
| `account_id` | 发起运行的账户；用于权限和限额 |
| `kind` | 第一期为 `chat`、`tool`；后续加入 `rerank`、`embedding`（仅查询时的 embedding） |
| `operation` | 对应 `gen_ai.operation.name`：第一期为 `chat`、`execute_tool` |
| `purpose` | 业务用途：`plan`、`review`、`verify`、`answer`、`rewrite`、`compaction`、`memory_extract`、`skill_inputs`、`skill_act` 等。完整列表见技术设计第 4 节，不沿用 `inspect_budget` 的标签 |
| `method` | `invoke`、`invoke_sync`、`invoke_tools`、`stream` |
| `request_model` / `response_model` | 对应 `gen_ai.request.model` 和 `gen_ai.response.model`；后者取自供应商返回 |
| `provider_config_sha256` | 供应商地址和模型配置的哈希，沿用 rerank 已有做法，不存明文地址 |
| `prompt_id` | 提示模板标识，见下文"版本信息" |
| `tool_name` / `tool_schema_sha256` | 工具调用时填写 |
| `input_tokens` / `output_tokens` | 对应 `gen_ai.usage.*`；供应商未返回则为空，不用本地估算值冒充 |
| `cost_micro` / `currency` | 按调用时配置的单价算出的费用快照；未配置单价则为空 |
| `started_at` / `duration_ms` / `first_token_ms` | `first_token_ms` 只用于流式调用 |
| `status` / `error_code` / `finish_reason` | `ok`、`error`、`cancelled`；错误码沿用 `QAFailure` 的 code |
| `dispatch_id` | 关联 `model_dispatches` 预算登记条目的 id；可空，只在 Skill 调用上填写，由 `BudgetedModels` 通过 ContextVar 传给 `Models` |
| `request_sha256` / `response_sha256` | 始终记录 |
| `content_captured` / `content_ref` | 是否保存了全文，以及全文的存放位置 |

索引：`(trace_id, started_at)`、`(account_id, started_at)`、`(purpose, started_at)`。

不写 `messages.usage`。运行列表、用量汇总和额度判定一律从 `trace_spans` 聚合，运行结束后才执行的后台调用（如记忆抽取）也能算进去。

## 写入方式

- **上下文传递**：新增 ContextVar `trace_context`，携带 `trace_id`、`task_id`、`account_id`、`purpose`。executor、Skill 运行时和记忆任务在入口处设置；调用方用 `with span_purpose('review'):` 标注用途。没有标注的调用记为 `unlabeled`，用测试保证已知路径不出现 `unlabeled`。
- **采集点**：`Models` 的 `invoke`、`invoke_sync`、`invoke_tools`、`stream` 统一记录；`verify` 经由 `invoke` 记录，只负责标注用途。工具 span 在 Skill 工具循环里写入，供运行明细统一列出；`capability_calls` 表保持不变。
- **独立事务**：每次调用结束后，用单独的短事务写入 span，不和业务事务绑在一起，这样超时和崩溃的运行也能留下记录。写入失败只记 warning 日志，不让模型调用失败。
- **usage 读取**：同时读输入 token 和输出 token。流式调用默认请求 `stream_options.include_usage`，在 `stream` 内部读取最后一块的 usage；供应商拒绝这个参数时，用 `.env` 的 `TRACE_STREAM_USAGE=false` 关掉，token 记为空。

## 版本信息

- **prompt**：每个提示模板定义一个名字，`prompt_id` 由名字加模板文本 sha256 的前 12 位组成。模板一改，标识就自动变化，不依赖人工维护版本号。现有的 `memory_extraction_prompt_version` 保留。
- **Skill**：沿用执行记录里已有的 Skill 内容哈希。
- **工具 schema**：对 capability manifest 里的 `inputSchema` 做规范化后计算 sha256。

## 全文存储

- `.env` 新增：
  - `TRACE_CAPTURE_CONTENT=false`
  - `TRACE_CONTENT_RETENTION_DAYS=7`
  - `TRACE_METADATA_RETENTION_DAYS=180`
- 全文存进 MinIO 的独立桶，`content_ref` 记对象键。单次 Skill 任务最多 48 次模型调用，每次请求体可达上百 KB，放进 PostgreSQL 会让表迅速膨胀。
- 请求头不入库，API key 不会出现在全文里。
- 过期清理由定时任务完成：全文到期删除对象并清空 `content_ref`；元数据到期删除 span 行。

## 费用

- `.env` 按模型配置人民币单价：每百万输入 token 的价格和每百万输出 token 的价格。`currency` 字段固定写 `CNY`，保留这个字段是为了以后支持其他币种时不用迁移。
- 每条 span 记录调用当时的费用快照。日后改了单价，历史费用不变，限额统计也不会漂移。

## 权限

- 管理员可以查看所有账户的元数据。
- 普通成员可以看自己运行的汇总（从 `trace_spans` 聚合）和 span 明细，不能看其他账户的任何记录。本期不做成员界面，只在接口上保证这条权限。
- 任何接口都不返回全文。全文只能由离线回放脚本从 MinIO 读取。员工的聊天对普通账号是私有的，管理员在界面上也只看元数据，不看提问和回答内容。

## 跨进程关联

- `memory_jobs` 新增 `trace_id` 列，在 `qa/service.py` 的 `question()` 里写入第一次回答的 `answer.id`。
- MCP 调用沿用 `X-Wenyuan-Run-Id`；第二阶段再加 W3C `traceparent`。
- 日志加一个过滤器，自动带上当前的 `trace_id`。

## 第二阶段：OTel 导出（不在本期）

- 设置 `OTEL_EXPORTER_OTLP_ENDPOINT` 后，同一份 span 按 GenAI 语义约定导出。compose 新增 `tracing` profile 运行 Phoenix。
- 新增依赖前先做依赖核验，并更新第三方许可声明。

## 读取接口

第二期界面依赖这些接口，第一期一并交付并测试：

- 运行列表：按时间范围、账户、状态筛选，按开始时间倒序分页。每行返回运行 id、账户、开始时间、类型（问答或 Skill 名称）、模型调用次数、工具调用次数、输入和输出 token 合计、费用合计、耗时、状态、未返回 token 的调用次数。不返回提问和回答内容。
- 运行明细：按开始时间返回该运行的全部 span，包括触发于该运行的后台调用（如记忆抽取），并标出哪些是后台调用。
- 用量汇总：按北京时间的自然日和自然月，返回工作空间合计和每个账户的 token 合计，以及未返回 token 的聊天调用次数。只统计 `kind = chat` 的 span。后台调用计入触发它的账户。
- 权限：管理员可查全部；普通成员只能查自己的运行和用量；没有账户的调用只计入工作空间合计。
- 不记录的调用：没有绑定运行的调用不写 span，包括 API 进程启动时的工具能力探测（`bootstrap.py`，每个进程一次，结果缓存）和 `backend/scripts` 下的脚本。因此工作空间合计会比供应商账单略少，每次 API 重启少 1 次请求、约 300 个输入 token。

## 验证计划

- 单元测试：用假模型返回 usage，检查每条调用路径都写出了带正确 `purpose` 的 span；失败调用写出 error span；span 写入失败不影响模型调用；流式调用拿到 usage；默认不保存全文。
- 迁移测试：沿用 `backend/tests` 里已有的迁移测试写法。
- 接口测试：普通成员查不到其他账户的运行和用量；任何接口的响应里都没有提问、回答和全文；后台调用出现在触发它的运行明细里，并计入该账户；日和月按北京时间切分，跨零点的运行按每次调用的开始时间分别计入对应的日和月。
- 真实验证：用真实模型跑 `qa_routing` 基线的一个子集，核对 span 里的 token 和供应商账单一致，并输出第一版按 `purpose` 统计的 p50/p95。
