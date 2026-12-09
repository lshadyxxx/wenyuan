# 链路追踪与用量额度：技术设计

状态：待确认（2026-12-09）。需求以 `docs/specs/agent-tracing.md`（第一期）和 `docs/specs/usage-quota.md`（第二期）为准，界面以 `docs/prototypes/capability-center-telemetry.html` 为准。本文只规定实现方式。执行顺序见 `docs/plans/telemetry-execution.md`。术语见 `CONTEXT.md`。

代码位置均为 2026-12-09 `f1bba6f` 的阅读结果，路径相对 `backend/app/`。

## 1. 对需求 spec 的修正

代码和 `agent-tracing.md` 的假设有出入，按下表处理。确认后同步改 spec 原文。

| spec 的假设 | 代码实际 | 处理 |
|---|---|---|
| `model_dispatches` 是一张表 | 是 `SkillTask.runtime` 或 `Message.execution_context` 里的 JSON 列表，只有 Skill 路径的 `BudgetedModels` 才登记（`skill_runtime/model_budget.py:18-53`） | `dispatch_id` 可空，只在 Skill 调用上填写，由 `BudgetedModels` 通过 ContextVar 传给 `Models` |
| `Models` 有四个方法 | 还有第五个 `verify`，内部调用 `invoke`（`integrations/models/chat.py:178`） | 采集放在 `invoke` 里，`verify` 只负责标注用途 |
| 流式调用只在 tokenizer 模式下读 usage | 还要求 DeepSeek 端点和 `deepseek-flash` 模型（`chat_budget.py:116-122`）；`stream` 丢掉了所有块的元数据（`chat.py:199-200`） | 流式调用默认带 `stream_options.include_usage`，在 `stream` 内部读取最后一块的 usage。新增开关 `TRACE_STREAM_USAGE=true`，供应商拒绝这个参数时可以关掉 |
| 运行结束时把合计写入 `messages.usage` | 运行结束有五个写入点（`qa/executor.py:1614`、`qa/service.py:312`、`accounts/service.py:55`、`conversations/service.py:94`、`executor.py:1738`）；记忆抽取在运行结束后才在 worker 里执行 | 不写 `messages.usage`。运行列表和用量汇总一律从 `trace_spans` 聚合，后到的后台调用也能算进去。目前没有任何代码读取 `messages.usage` |
| 记忆任务的载荷带 `trace_id` | `MemoryJob` 只关联用户消息，不知道是哪次运行（`memory/models.py:217-244`） | `memory_jobs` 新增 `trace_id` 列，在 `qa/service.py` 的 `question()` 里写入第一次回答的 `answer.id` |
| 工具调用在 `step_event` 处记录 | 每次工具调用已经写入 `capability_calls` 表（`capabilities/registry.py:245-248`） | `capability_calls` 不动。另在 Skill 工具循环里写工具 span，供运行明细统一列出 |
| `purpose` 沿用现有标签 | `inspect_budget` 的用途是固定集合，Skill 和检索 agent 借用了 `plan`、`answer`、`rewrite`（`chat_budget.py:227`） | span 的用途单独定义，见第 4 节；`compact` 改名为 `compaction`，与代码一致 |

## 2. 模块结构

新增 `modules/telemetry/`：

| 文件 | 内容 |
|---|---|
| `models.py` | `TraceSpan`；第二期加 `UsageQuota`、`UsageAlert`。在 `db/registry.py` 登记 |
| `context.py` | ContextVar 和绑定、标注函数（第 3 节） |
| `capture.py` | 根据请求和响应构造 span：读 usage、模型名、`finish_reason`，计算费用和哈希，必要时保存全文 |
| `sink.py` | `AsyncSpanSink(session_factory, store, settings)` 和 `SyncSpanSink(engine, store, settings)`，各自用独立短事务插入 span |
| `prompts.py` | `prompt_id(name, text)`，返回名字加模板文本 sha256 的前 12 位 |
| `usage.py` | 按北京时间计算日和月的起点，聚合 token |
| `service.py` | 读取接口的查询 |
| `retention.py` | 清理过期全文和元数据 |
| `quota.py`（第二期） | 额度判定和告警写入 |

新增 `api/v1/telemetry/router.py` 和 `schemas.py`。

## 3. 上下文传递

两个 ContextVar：

- `trace_scope`：保存一个**可变对象** `TraceScope(trace_id, task_id, account_id, sink)`。Skill 的 `task_id` 在 `load_skill` 之后才知道，直接改这个对象的属性，已经复制了上下文的子任务也能看到。
- `call_label`：保存 `(purpose, dispatch_id)`。用 `with span_purpose('review'):` 设置，退出时还原，嵌套时内层覆盖外层。

绑定点：

| 路径 | 进程 | 绑定位置 | sink |
|---|---|---|---|
| 问答和 Skill 运行 | API | `Execution.run` 开头（`qa/executor.py:1673`），`trace_id = self.id`，`account_id` 取 `execution_context['principal_id']` | `AsyncSpanSink` |
| Skill 任务 id | API | `SkillExecution.load_skill` 拿到任务后设置 `scope.task_id`（`skill_runtime/graph.py:157`） | 同上 |
| 记忆抽取 | worker（同步） | `capture_runtime.run_capture` 调用抽取之前（`memory/capture_runtime.py:199`），`trace_id = job.trace_id`，`account_id = job.owner_id` | `SyncSpanSink` |
| 检索 agent 的 MCP `kb_search` | API | `retrieval_agent/mcp_server.py:102`，`trace_id` 为空，`account_id` 取请求的认证账户（拿不到时为空） | `AsyncSpanSink` |

没有绑定 `trace_scope` 的调用不记录，例如启动探测（`bootstrap.py:58`，每个进程只调用一次并会缓存）和 `backend/scripts` 下的脚本。

## 4. 用途标注

| purpose | 界面名称 | 调用位置 | 方法 |
|---|---|---|---|
| `plan` / `repair` | 规划 / 规划修复 | `qa/planning.py:423`（第 421 行已区分） | `invoke` |
| `rewrite` | 改写 | `qa/query.py:19` | `invoke` |
| `compaction` | 压缩 | `qa/executor.py:625` | `invoke` |
| `answer` | 回答 | `qa/executor.py:1493`、`executor.py:224` | `stream` |
| `review` | 评审 | `qa/evidence_review.py:899` | `invoke` |
| `verify` | 校验 | `qa/evidence_review.py:530` | `verify` |
| `retrieval_analyze` / `retrieval_hyde` / `retrieval_refine` / `retrieval_judge` | 检索分析 / 假设文档 / 检索细化 / 检索判断 | `retrieval_agent/graph.py:58/81/158/176`，在 `model()`（35-43）里按传入的提示常量标注 | `invoke` |
| `skill_relation` | Skill 关联判断 | `skill_runtime/routing.py:25` | `invoke` |
| `skill_intent` / `skill_consult` | Skill 意图 / Skill 咨询 | `skill_runtime/semantic.py:31` | `invoke` |
| `skill_inputs` | 参数整理 | `skill_runtime/graph.py:221` | `invoke` |
| `skill_act` | 执行步骤 | `skill_runtime/graph.py:454`；工具 span 也用这个用途 | `invoke_tools` |
| `skill_compose` / `skill_repair` | 结果整理 / 结果修复 | `skill_runtime/graph.py:688` | `invoke` |
| `memory_extract` | 记忆抽取 | `memory/extraction.py:193` | `invoke_sync` |

- Skill 路径不逐处加 `with`，由 `BudgetedModels` 根据 `phase` 映射用途：`inputs`→`skill_inputs`，`act`→`skill_act`，`compose`→`skill_compose`，`repair`→`skill_repair`，`skill_intent`/`skill_consult` 原样使用。`BudgetedModels.call`/`stream` 在 `reserve` 之后设置 `call_label`，带上 dispatch id。
- Skill 里嵌套调用检索 agent 时，内层的 `retrieval_*` 覆盖外层用途，dispatch id 保留。
- 没有标注的调用记为 `unlabeled`。测试逐条覆盖上表的路径，断言它们都不出现 `unlabeled`。

## 5. `Models` 采集

`integrations/models/chat.py` 的四个方法各包一层 `observe(method)`：

- 调用前记下开始时间和请求哈希（规范化后的消息 JSON 的 sha256），以及工具 schema 哈希（只有 `invoke_tools` 有）。
- 正常返回：从 `AIMessage.response_metadata['token_usage']` 读 `prompt_tokens` 和 `completion_tokens`，没有时读 `usage_metadata` 的 `input_tokens` 和 `output_tokens`；同时读 `model_name` 和 `finish_reason`。读不到 token 时记为空，不用本地估算值代替。
- 抛出异常：`status = 'error'`。`QAFailure` 取它的 `code`；其他异常用 `core/qa_errors.py` 的 `execution_error()` 映射成错误码。
- `CancelledError`：`status = 'cancelled'`，写入后继续抛出。
- 写入用 `asyncio.shield(sink.write(span))`，和 `executor.py:294-319` 的写法一致，取消时也能留下记录。写入失败只记 warning 日志。
- `stream`：在内部记录首字时间，读取最后一个只带 usage 的块，`try/finally` 中写入 span。调用方提前停止读取时，`aclose()` 会走到 `finally`，记为 `cancelled`。
- `verify` 只在外面套一层 `span_purpose('verify')`。

**费用**：`.env` 新增 `TRACE_PRICE_INPUT_CNY_PER_MTOKEN` 和 `TRACE_PRICE_OUTPUT_CNY_PER_MTOKEN`，为空表示未配置。问源目前只配置一个聊天模型（`config.py:48-49`），所以只设一组单价。单价按"元/百万 token"填写，费用以微元为单位，正好等于 `input_tokens × 输入单价 + output_tokens × 输出单价`，结果四舍五入成整数。

**配置哈希**：沿用 rerank 的写法（`chat.py:227-231`），对 `{base_url, model}` 计算 sha256，不包含 API key。

## 6. 工具 span

在 `skill_runtime/graph.py` 工具循环里每次调用结束的位置（540-543 行附近），写一条 `kind='tool'`、`operation='execute_tool'` 的 span：

- `tool_name`、`started_at`、`duration_ms` 与 trace step 一致，`status` 由 step 的状态映射而来。
- `tool_schema_sha256` 对该工具 manifest 的 `inputSchema` 规范化后计算。
- `response_sha256` 取 step 已经算好的 `result_sha256`。
- 重试过程不拆成多条 span，在一条 span 里记录。

## 7. 表结构

`trace_spans` 的字段见 `agent-tracing.md`"数据模型"一节，并做以下调整：

- `dispatch_id String(36)`，可空。
- 新增 `background Boolean`，记忆抽取这类后台调用为真。
- `purpose String(40)`，`error_code String(64)`。
- 索引：`(trace_id, started_at)`、`(account_id, started_at)`、`(started_at)`、`(purpose, started_at)`。

其他迁移：

- `0027_trace_spans`：新建 `trace_spans`。
- `0028_memory_job_trace`：`memory_jobs` 增加可空的 `trace_id`。
- `0029_usage_quota`（第二期）：新建 `usage_quota` 和 `usage_alerts`。

JSON 列沿用 `db/types.py` 的 `JSON_VALUE`。迁移测试采用 `tests/skill_runtime/test_migration.py` 的写法，在 SQLite 上执行 upgrade/downgrade/upgrade；设置 `WENYUAN_TEST_POSTGRES=1` 时再在 PostgreSQL 上跑一遍。

## 8. 全文存储

- `.env` 新增 `TRACE_CAPTURE_CONTENT=false`、`TRACE_CONTENT_RETENTION_DAYS=7`、`TRACE_METADATA_RETENTION_DAYS=180`、`TRACE_CONTENT_BUCKET=wenyuan-trace-content`。
- `MinioObjectStore` 增加 `put_to(bucket, key, data)`，复用 `_ensure_bucket` 的私有桶检查（`integrations/minio.py:21-28`）。
- 对象键为 `trace/{日期}/{span_id}.json`，内容是规范化后的请求消息、工具定义和响应。不保存请求头。
- 没有任何接口读取全文。回放脚本 `backend/scripts/trace_replay.py` 按 `trace_id` 取出全文，第一期只做导出，不重新调用模型。

## 9. 清理

参照 `Executor.cleanup_events`（`qa/executor.py:1722-1731`），在执行器循环里每 30 秒调用一次 `retention.sweep`：

- 全文过期：删除对象，`content_ref` 置空，`content_captured` 保持为真，标示曾经保存过。
- 元数据过期：删除 span 行。
- 每批最多处理 500 行。

## 10. 读取接口（第一期）

路由前缀为 `/api/v1/telemetry`，和 capabilities 一样不挂 `require_business`（`api/router.py:38-39`）。每个接口单独声明 `Depends(require_ready)`，由 service 按角色限定范围。普通成员访问其他账户的运行时返回 404，不返回 403，避免暴露运行是否存在。所有接口都声明 `response_model`，前端可以直接使用生成的类型。时间一律按 `Asia/Shanghai` 处理。

| 接口 | 说明 |
|---|---|
| `GET /telemetry/runs` | 参数：`from`、`to`（日期）、`account_id`、`status`、`missing_usage`、`limit`（默认 50，最大 100）、`cursor`。按 `(created_at desc, id desc)` 做 keyset 分页，沿用 `conversations/service.py:29-55` 的游标格式。返回 `{items, next_cursor}` |
| `GET /telemetry/runs/{run_id}/spans` | 该运行的全部 span（含 `background`），按 `started_at` 排序 |
| `GET /telemetry/usage?date=` | 返回 `{day, month}`。每个周期包含起点、工作空间 token 合计、未返回 token 的聊天调用次数，以及按账户的合计（含用户名）。普通成员只拿到自己的数据，不返回工作空间合计 |

- 运行列表的一行对应一条 assistant `Message`，用 `QASession.principal_id` 确定账户，调用次数、token、费用、耗时从 `trace_spans` 按 `trace_id` 聚合，没有 span 的运行显示为 0。
- 类型：`execution_context` 里有 `skill_task` 时显示该 Skill 的名称，否则显示"问答"。
- 状态由 `run_state` 映射：`queued`/`running`→进行中，`succeeded`→成功，`failed`→出错，`cancelled`→已取消，`interrupted`→已中断。原型只画了三种状态，界面相应补上"进行中"和"已中断"。
- 用量只统计 `kind='chat'`，按每条 span 自己的 `started_at` 归入日和月。
- 改完接口后运行 `backend/scripts/export_contract.py`，重新生成 `contracts/openapi.json` 和 `frontend/src/api/generated.ts`。

## 11. 第二期：额度与告警

**表**

- `usage_quota`：单行（`id = 1`）。字段 `workspace_day`、`workspace_month`、`account_day`、`account_month`（BigInteger，可空）、`warn_ratio`（默认 80）、`updated_by`、`updated_at`。
- `usage_alerts`：
  - 字段：`id`、`source_type`（本期为 `usage_quota`）、`scope`（`workspace`/`account`）、`account_key`（`workspace` 或账户 id 字符串，避免可空列上的唯一约束问题）、`period`（`day`/`month`）、`period_start`（date）、`level`（`warn`/`alert`）、`limit_tokens`、`warn_ratio`、`used_tokens`、`triggered_at`、`acknowledged_by`、`acknowledged_at`。
  - 唯一约束：`(source_type, scope, account_key, period, period_start, level, limit_tokens, warn_ratio)`。

**判定**（`quota.py`）

- 执行器循环每 30 秒调用一次 `evaluate`，保存额度时也立即调用一次。
- 按当前周期聚合工作空间和每个账户的 token。达到某一级别且没有对应记录时插入一条。`triggered_at` 用窗口累计求和找出跨过阈值的那条 span 的 `started_at`。
- "当前条目"指 `period_start` 等于当前周期、且 `limit_tokens`、`warn_ratio` 等于当前配置的条目。阈值改过之后，旧条目自然不再算当前条目。

**接口**（全部用 `require_admin`）

- `GET` / `PUT /telemetry/quota`：校验规则见 `usage-quota.md`，返回 422 和字段错误。
- `GET /telemetry/alerts`：返回当前条目，分成未处理和已知悉两组。
- `POST /telemetry/alerts/{id}/ack`、`POST /telemetry/alerts/ack-all`。
- `GET /telemetry/alerts/summary`：只返回未处理条数，供侧栏轮询。

**前端**

- `src/api/telemetry.ts`：接口函数，以及模块级的 `unreadAlerts` ref 和 `watchAlerts()`。仿照 `api/auth.ts:33-40` 的 `watchIdentity`：只对管理员生效，页面可见时每 30 秒轮询一次，在 `main.ts` 中启动。
- `CapabilitiesPage.vue`：加标签栏，用 `?tab=` 记录当前标签，写法参照 `pages/knowledge-base/DocumentDetailPage.vue:24-25, 94-115, 221-229`。"重新扫描来源"按钮只在"能力"标签显示。
- 新增组件 `components/telemetry/TraceRuns.vue`、`RunSpansDrawer.vue`、`UsageQuota.vue`。抽屉复用 `ModalSurface`。
- `WorkspaceSidebarContent.vue`：导航项增加可选的 `badge` 字段，能力中心绑定 `unreadAlerts`。`aria-label` 带上条数。
- 纯函数（数字和时间格式、状态映射）放在 `src/utils/telemetry.ts`，用 `node --test` 写单元测试。页面行为写成 `frontend/tests/telemetry.browser.ts`，沿用 `tests/servicesCapabilities.browser.ts` 的写法。

## 12. 不做

- 不改 `capability_calls`、`run_events`、`model_dispatches` 的现有结构和用途。
- 不加新的第三方依赖。
- 不做 OTel 导出、W3C `traceparent`、成员界面、日志过滤器。其中 spec 里"日志自动带 trace_id"这一条推迟：应用目前没有任何日志配置（只有 uvicorn 和 celery 的默认配置），要加需要先建立日志配置，超出本期范围。
