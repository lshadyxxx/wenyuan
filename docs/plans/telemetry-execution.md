# 链路追踪与用量额度执行计划

依据 `docs/specs/telemetry-design.md`（技术设计），需求见 `docs/specs/agent-tracing.md` 和 `docs/specs/usage-quota.md`，界面见 `docs/prototypes/capability-center-telemetry.html`。本计划只规定顺序、文件、验收命令和完成标准，实现细节以技术设计为准。

## 工作约定

- **执行人**：Claude。用户确认本计划和技术设计后开始。
- **分支**：直接在 `main` 上工作。每完成一个任务提交一次，提交信息用英文祈使句。用户验收后再推送到 origin。
- **分期**：任务 1–7 为第一期（采集、落库、读取接口），任务 8–11 为第二期（界面、额度、告警）。第一期完成并通过验收后再开始第二期。
- **范围**：
  - 不改 `capability_calls`、`run_events`、`model_dispatches` 的结构和用途。
  - 不新增第三方依赖。
  - 不重构与本任务无关的代码。
- **仓库规范**：遵守 `AGENTS.md`。改部署配置前读 `docs/docker-environment.md`。新配置项写进 `.env.example`，不改根 `.env` 中已有的值。
- **Python 环境**：`backend/.venv` 已存在。下文的 `$PY` 指 `backend/.venv/Scripts/python.exe`。pytest 在 `backend/` 下执行，并设置 `PYTHONPATH=.`。
- **报告**：区分受控测试、真实服务和未验证项。测试失败时贴出原始输出，不改写或删除断言来让测试通过。

## 任务 0：记录基线

在 `f1bba6f` 上跑一次全量后端测试和前端构建，把 passed、skipped、failed 的数量和失败用例名单写入 `docs/validation/telemetry/README.md`。已有的失败不在本计划范围内，但后续任务不能让失败数增加。

```powershell
cd backend; $env:PYTHONPATH='.'; $PY -m pytest -q
cd frontend; npm run build
```

## 第一期

### 任务 1：表、上下文和写入通道

**文件**

| 操作 | 路径 |
|---|---|
| 新增 | `backend/app/modules/telemetry/{__init__,models,context,sink,prompts}.py` |
| 修改 | `backend/app/db/registry.py` |
| 新增 | `backend/migrations/versions/0027_trace_spans.py` |
| 修改 | `backend/app/core/config.py`、`.env.example` |
| 新增 | `backend/tests/telemetry/test_migration.py`、`test_context.py`、`test_sink.py` |

**要求**

- 表结构按技术设计第 7 节。
- 配置项：`TRACE_CAPTURE_CONTENT`、`TRACE_CONTENT_RETENTION_DAYS`、`TRACE_METADATA_RETENTION_DAYS`、`TRACE_CONTENT_BUCKET`、`TRACE_STREAM_USAGE`、`TRACE_PRICE_INPUT_CNY_PER_MTOKEN`、`TRACE_PRICE_OUTPUT_CNY_PER_MTOKEN`，每项上方加一行中文注释。
- `sink.write` 失败时只记 warning，不抛异常。

**测试**

- 迁移 upgrade/downgrade/upgrade。
- `span_purpose` 的嵌套和还原；子任务能看到修改后的 `TraceScope.task_id`。
- 数据库不可用时 sink 不抛异常。

### 任务 2：聊天模型调用采集

**文件**：`backend/app/integrations/models/chat.py`、`chat_budget.py`（按需修改），新增 `modules/telemetry/capture.py`、`tests/telemetry/test_chat_capture.py`。

**要求**：按技术设计第 5 节实现。测试用假的 LangChain 聊天模型返回带 usage 的 `AIMessage` 和流式块，不发网络请求。

**测试**

- 四个方法和 `verify` 都写出 span，`method` 和 token 正确。
- 流式调用拿到 usage 和首字时间；调用方提前停止读取时记为 `cancelled`。
- `QAFailure`、SDK 异常、`CancelledError` 分别记为 `error`（带正确错误码）、`error`、`cancelled`。
- 没有 usage 时 token 为空。
- 单价为空时费用为空；配置单价后费用正确。
- 没有绑定 `trace_scope` 时不写入。
- 默认不保存全文。

### 任务 3：上下文绑定和用途标注

**文件**：`qa/executor.py`、`qa/planning.py`、`qa/query.py`、`qa/evidence_review.py`、`retrieval_agent/graph.py`、`retrieval_agent/mcp_server.py`、`skill_runtime/model_budget.py`、`skill_runtime/graph.py`、`skill_runtime/routing.py`、`skill_runtime/semantic.py`、`memory/capture_runtime.py`、`memory/models.py`、`qa/service.py`，新增 `migrations/versions/0028_memory_job_trace.py`、`tests/telemetry/test_labels.py`。

**要求**：绑定点按技术设计第 3 节，用途按第 4 节。记忆任务在 `question()` 中写入 `trace_id`。

**测试**

- 用现有的问答和 Skill 测试夹具各跑一次完整运行，断言 span 的 `trace_id`、`account_id`、`task_id` 正确，第 4 节表中的每条路径都不出现 `unlabeled`。
- Skill 调用带 `dispatch_id`，并且与 `model_dispatches` 里的 id 一致。
- 记忆抽取的 span 带触发它的 `trace_id`，`background` 为真。
- 回归：`tests/skill_runtime`、`tests/qa_routing`、`tests/integration` 中与 memory 相关的用例不新增失败。

### 任务 4：工具 span

**文件**：`skill_runtime/graph.py`，新增 `tests/telemetry/test_tool_spans.py`。

**要求**：按技术设计第 6 节。

**测试**：成功、重试后成功、最终失败三种情况，分别检查 span 的状态、耗时和 `response_sha256`。

### 任务 5：全文存储和清理

**文件**：`integrations/minio.py`、`modules/telemetry/{capture,retention}.py`、`qa/executor.py`（清理循环），新增 `backend/scripts/trace_replay.py`、`tests/telemetry/test_content.py`、`test_retention.py`。

**要求**：按技术设计第 8、9 节。

**测试**

- 开关打开时对象写入独立的桶，`content_ref` 有值，内容里没有 API key 和请求头。
- 全文到期后删除对象并清空 `content_ref`；元数据到期后删除 span 行。
- 回放脚本能按 `trace_id` 导出一条运行的完整调用序列。

### 任务 6：读取接口

**文件**：新增 `api/v1/telemetry/{__init__,router,schemas}.py`、`modules/telemetry/{service,usage}.py`；修改 `api/router.py`、`contracts/openapi.json`、`frontend/src/api/generated.ts`；新增 `tests/api/test_telemetry.py`。

**要求**：按技术设计第 10 节。

**测试**

- 管理员能查看所有账户；普通成员只能看到自己的运行和用量，访问他人运行返回 404；未登录返回 401。
- 任何响应里都没有提问、回答和全文。
- 后台 span 出现在触发它的运行明细里，并计入该账户。
- 日和月按北京时间切分：一条 23:59 开始的 span 和一条 00:01 开始的 span 分别计入两天。
- 游标分页正确，筛选条件正确。

**验收**

```powershell
cd backend; $env:PYTHONPATH='.'; $PY scripts/export_contract.py --check
cd backend; $env:PYTHONPATH='.'; $PY -m pytest tests/telemetry tests/api/test_telemetry.py tests/api/test_openapi_contract.py -q
```

### 任务 7：第一期真实验证

**文件**：`docs/validation/telemetry/README.md`。

**要求**

- 重建容器，执行迁移。在运行中的应用里用管理员和一个普通账号各跑一次问答和一次 Skill。
- 查询接口，核对 span 条数、用途、token 和运行明细是否一致。
- 用 `qa_routing` 基线跑一个子集（不少于 10 个案例），输出第一版按 `purpose` 统计的 p50/p95。
- 把同一时间段内 span 的 token 合计，和 DeepSeek 控制台的用量做对比。这一步需要用户在控制台读数，报告里如实写明谁核对、核对了什么。
- 全量回归：失败数不超过任务 0 的基线。

**第一期完成标准**：任务 1–7 的测试全部通过，真实验证的结果已写入文档，交给用户验收。

## 第二期

### 任务 8：额度和告警后端

**文件**：新增 `modules/telemetry/quota.py`、`migrations/versions/0029_usage_quota.py`；修改 `telemetry/models.py`、`api/v1/telemetry/`、`qa/executor.py`（判定循环）、契约文件；新增 `tests/telemetry/test_quota.py`、`tests/api/test_telemetry_quota.py`。

**要求**：按技术设计第 11 节。

**测试**：与 `usage-quota.md` 的"后端测试"一节逐条对应。另外检查：普通成员访问额度和告警接口返回 403 `admin_required`；`PUT` 不带 CSRF 头时被拒绝。

### 任务 9：链路追踪标签

**文件**：`pages/capabilities/CapabilitiesPage.vue`，新增 `components/telemetry/TraceRuns.vue`、`RunSpansDrawer.vue`、`src/api/telemetry.ts`、`src/utils/telemetry.ts` 及其 `.test.ts`。

**要求**

- 按原型实现标签栏、运行列表、筛选和调用明细抽屉。
- 状态补充"进行中"和"已中断"。
- 用途显示为技术设计第 4 节的界面名称。

### 任务 10：用量额度标签和侧栏红点

**文件**：新增 `components/telemetry/UsageQuota.vue`；修改 `src/api/telemetry.ts`、`components/shared/WorkspaceSidebarContent.vue`、`src/main.ts`。

**要求**：按原型和 `usage-quota.md` 的"界面"一节实现。"查看运行"跳转时带上账户和周期筛选。

### 任务 11：前端测试、真实验证和收尾

**文件**：新增 `frontend/tests/telemetry.browser.ts`；修改 `docs/validation/telemetry/README.md`；把技术设计第 1 节的修正同步到 `docs/specs/agent-tracing.md`。

**要求**

- 浏览器测试覆盖 `usage-quota.md` 的"前端测试"一节，同时检查桌面和手机宽度下不出现横向溢出。
- 真实验证按 `usage-quota.md` 的"真实验证"一节执行。
- 全量回归和前端构建。

**验收**

```powershell
cd frontend; node --experimental-strip-types --test src/utils/telemetry.test.ts
cd frontend; npm run build
cd backend; $env:PYTHONPATH='.'; $PY -m pytest -q
```

**第二期完成标准**：全量回归的失败数不超过基线，前端构建通过，真实验证的结果已写入文档，交给用户验收。

## 交给用户验收的内容

每期结束时提供：

1. 本期的提交列表。
2. 各任务验收命令的原始输出尾部。
3. 与技术设计不一致的地方及理由；没有时写"无"。
4. 未完成或未验证的项。
