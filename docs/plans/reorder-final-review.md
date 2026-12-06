# 翻单终审评估执行计划

依据 [翻单终审评估设计稿](../specs/reorder-final-review.md)。实现细节、种子数据、公式和黄金值以设计稿为准。本计划只规定顺序、文件、验收命令和完成标准。

## 工作约定

- **分支**：在 `feat/reorder-final-review` 上工作，基线提交为 `cd4009c`。每完成一个任务提交一次，提交信息用英文祈使句。
- **范围**：
  - 不改前端，不改 `contracts/openapi.json`，不改根 `.env`。
  - 不重构与本任务无关的代码。
  - 现有 Skill 和 `demo-erp` 的行为保持不变。
  - 按 Skill 名或工具名写分支，沿用 `completion.py`、`source_bindings.py` 的现有模式，不做通用化抽象。
- **仓库规范**：遵守根目录 `AGENTS.md`。改部署配置前阅读 `docs/docker-environment.md`。不新增第三方依赖，`demo-hub` 只用 `mcp==2.3.0` 和 `uvicorn==0.54.0`。
- **Python 环境**：本仓库目前没有 `backend/.venv`。先创建环境：

  ```powershell
  python -m venv backend/.venv
  backend/.venv/Scripts/pip install -e "backend[test]"
  ```

  下文的 `$PY` 指 `backend/.venv/Scripts/python.exe`。所有 pytest 命令在 `backend/` 目录下执行，并设置 `PYTHONPATH=.`。
- **报告**：区分受控测试、真实服务和未验证项。测试失败时贴出原始输出，不要改写或删除断言来让测试通过。

## 任务 1：演示中台 MCP 服务 `examples/demo-hub-mcp`

**文件**

| 操作 | 路径 |
|---|---|
| 新增 | `examples/demo-hub-mcp/server.py` |
| 新增 | `examples/demo-hub-mcp/seed.sql` |
| 新增 | `examples/demo-hub-mcp/pyproject.toml` |
| 新增 | `examples/demo-hub-mcp/Dockerfile` |
| 新增 | `examples/demo-hub-mcp/README.md` |
| 新增 | `backend/tests/skill_runtime/test_demo_hub_mcp.py` |

**要求**

- 照 `examples/demo-erp-mcp` 的结构实现设计稿中的 7 个工具。字段名、类型和种子数据必须与设计稿表格一致。
- 每个工具都要有 `title` 和中文 `description`，并标注只读注解。
- `keyword` 模糊匹配 `reorder_id`、`sku` 和 `marque`，`limit` 上限为 20。
- `suggested_quantity` 为空时返回 JSON `null`。
- `batch_numbers` 返回整数数组。`pur_get_contract_batches` 对未知 SKU 也返回一条记录，`batch_numbers` 为 `[]`，`contract_count` 为 0。
- 鉴权、日志、`DEMO_HUB_BASE_DATE`、`DEMO_HUB_PORT` 的处理方式与 demo-erp 相同。默认端口为 8766。
- 日志只记录账号 ID，不记录请求体。
- README 写明本机运行方式、接入问源的 `MCP_SERVERS` 配置（同时包含 demo-erp 和 demo-hub）、知识库上传步骤和示例问句。

**测试 `test_demo_hub_mcp.py`**

1. 在导入前设置 `DEMO_HUB_BASE_DATE=2026-12-07`，再用 `importlib` 按路径导入服务模块。
2. 用 `httpx2.ASGITransport` 连接 `app`，写法参考 `tests/skill_runtime/test_mcp_server.py`，走真实 MCP 协议完成 initialize 和 list_tools。
3. 断言：
   - 共 7 个工具，全部 `readOnlyHint=True`。
   - `pur_list_reorders('SOFA-M3')` 返回 RO-2601、RO-2602、RO-2606。
   - `fac_get_quotes('RO-2605')` 的 records 为空。
   - `pur_get_contract_batches('SOFA-M3-BEI')` 的 `batch_numbers == []`。
   - 每个返回都带 `as_of`，且 `data_label == 'demo'`。
4. 设置令牌后，不带 Bearer 的请求返回 401。

**验收**

```powershell
cd backend; $env:PYTHONPATH='.'; $PY -m pytest tests/skill_runtime/test_demo_hub_mcp.py -q
```

## 任务 2：计算器 `calc.reorder_review`

**文件**

| 操作 | 路径 |
|---|---|
| 修改 | `backend/app/modules/skill_runtime/calculators.py` |
| 修改 | `backend/app/modules/capabilities/sources.py` |
| 修改 | `backend/app/modules/capabilities/registry.py` |
| 修改 | `backend/app/modules/skill_runtime/graph.py`（只改 as_of_date 相关的两处） |
| 新增 | `backend/tests/skill_runtime/test_reorder_review_calc.py` |

**要求**

- 按设计稿的“公式”一节实现 `reorder_review`。
  - 用 `@calculation` 装饰，输入错误返回 `{'error':{code, field}}`。
  - 整数字段拒绝 bool 和浮点数。
  - 金额输出为字符串。
- 注册方式：在 `CALCULATORS` 中加入 `'calc.reorder_review'`，在 `builtin_entries()` 中加入 Schema。
  - Schema 设 `additionalProperties:false`。
  - `approved_quantity` 和 `suggested_quantity` 允许为 null。
  - `as_of_date` 列为必填。
- 新增模块常量 `DATE_INJECTED_CALCULATORS = {'calc.quote_compare', 'calc.reorder_review'}`，放在 `calculators.py`。`registry.py:203`、`graph.py:344` 和 `graph.py:469` 三处都改为引用这个常量。模型看到的 Schema 中隐藏 `as_of_date`，执行时由应用注入。

**测试 `test_reorder_review_calc.py`**

- 4 个黄金用例，即设计稿“黄金值”表的每一列，逐字段断言。
- 边界用例：
  - 7 天和 30 天日均都为 0 时报 `no_sales`。
  - 库存充足时 `computed_quantity == 0`、警告 `computed_quantity_zero`、风险含 `replenishment_not_needed`。
  - moq 下限与整箱取整同时生效。
  - 采购金额截断，例如单价 `"10.019"`、数量 3，结果为 `"30.05"`。
  - `existing_batches` 为空时批次号为 2。
  - `approved_quantity` 优先于物控建议数量。
  - 拟通过数量不是整箱时出现警告 `quantity_not_box_multiple`。
  - 结论优先级：同时存在 reject 档和 manual 档风险时取 reject。
  - 核算币种不一致、平台重复时报错。
  - bool 类型的数量被拒绝。
- 断言 `calc.reorder_review` 在 `builtin_entries()` 中存在，且模型可见的 Schema 中没有 `as_of_date`。可以构造 `SkillExecution` 的最小对象，或者把 graph.py 的 Schema 处理抽成可测试的函数，二选一，以最小改动为准。

**验收**

```powershell
$PY -m pytest tests/skill_runtime/test_reorder_review_calc.py tests/skill_runtime/test_foundation.py -q
```

`test_foundation.py` 中 `added == 5` 这一断言，在任务 3 完成后应改为 7（4 个内置工具加 3 个 Skill）。本任务结束时该断言应为 6。

## 任务 3：Skill 包与 SOP 知识库

**文件**

| 操作 | 路径 |
|---|---|
| 新增 | `skills/reorder-final-review/SKILL.md` |
| 新增 | `skills/reorder-final-review/wenyuan.yaml` |
| 新增 | `skills/reorder-final-review/references/sop.md` |
| 新增 | `skills/reorder-final-review/references/glossary.md` |
| 新增 | `skills/reorder-final-review/references/clarification.md` |
| 新增 | `skills/reorder-final-review/references/recovery.md` |
| 新增 | `skills/reorder-final-review/assets/report-template.md` |
| 新增 | `skills/reorder-final-review/schemas/result.schema.json` |
| 新增 | `skills/reorder-final-review/evals/conversations.yaml` |
| 新增 | `test-data/skill-flows/reorder-review-sop.md` |
| 修改 | `backend/tests/skill_runtime/test_foundation.py`（计数改为 7） |
| 修改 | `backend/tests/support/skill_tasks.py` |

**要求**

- `wenyuan.yaml` 按设计稿“清单要点”一节编写，结构对照 `skills/supplier-quote-compare/wenyuan.yaml`。
- `SKILL.md` 的 frontmatter：
  - `name: reorder-final-review`
  - `description: 查询待终审翻单的库存周转、工厂报价与分平台核算，按翻单终审 SOP 给出通过、驳回或人工判断建议。`
- `SKILL.md` 正文的写法与 supplier-quote-compare 相同：说明只读、不执行审批，并用链接引用 `references/sop.md`。
- `references/sop.md` 写入设计稿“执行步骤”的全部内容，以及连续任务规则。
- `glossary.md` 解释以下概念：状态码、需求数量、物控建议数量、终审数量、计算建议量、自提毛利与包邮毛利、在库周转、补货时效。
- `recovery.md` 和 `clarification.md` 参照现有 Skill 编写。
- `result.schema.json` 可以直接复制 supplier-quote-compare 的版本。
- `evals/conversations.yaml` 至少包含 greeting、field_help、recovery 三个用例。
- `tests/support/skill_tasks.py` 当前把所有 Skill 工具登记为 `server_id='demo-erp'`。改为按工具名中 `.` 之前的部分取 server_id，现有测试行为保持不变。

**知识库文档 `test-data/skill-flows/reorder-review-sop.md`**

全文如下。来源绑定依赖其中两句原文，不得改写：

```markdown
# 翻单终审 SOP（演示）

本文件为演示中台的翻单终审规则，适用于全部平台。

只有状态为待终审（状态码 8）的翻单可以给出终审建议。其他状态的翻单只说明当前状态。

日均销量取近 7 天与近 30 天日均销量中的较大值。在库周转天数等于在库库存除以日均销量。补货时效等于下单时效、提货时效与安全天数之和。在库周转天数小于补货时效时判定为待补货。

计算建议量等于目标覆盖天数乘以日均销量，再减去在库、在途与未交数量，向上取整到整箱，且不低于工厂起订量。

终审数量依次取用户拟通过数量、物控建议数量、销售需求数量。

数量差异阈值为 30%。终审数量与计算建议量的差异超过阈值时，结论为需人工判断。

Temu 与 Wayfair 平台使用自提毛利，其他平台使用包邮毛利。以毛利最低的平台判定利润风险。

该平台毛利为负，或预估售价低于采购价换算后的金额时，结论为建议驳回。毛利率低于 10% 时提示低毛利，结论为需人工判断。在库周转天数不小于补货时效时提示暂无补货需要，结论为需人工判断。

合同批次号为该 SKU 已有最大批次加 1，没有历史批次时为 2。交期为终审当日加工厂交货天数。

终审建议须说明数量、利润、周转与合同的取舍。本能力只给建议，不执行审批、驳回或生成合同。
```

**验收**

```powershell
$PY -c "import sys; sys.path.insert(0,'.'); from app.modules.skill_runtime.loader import load_package; p=load_package('../skills/reorder-final-review'); print(p['name'], sorted(p['references']))"
$PY -m pytest tests/skill_runtime/test_foundation.py tests/skill_runtime/test_stage_contracts.py -q
```

## 任务 4：来源绑定、完成条件与答案核对

**文件**

| 操作 | 路径 |
|---|---|
| 修改 | `backend/app/modules/skill_runtime/source_bindings.py` |
| 修改 | `backend/app/modules/skill_runtime/calculation_inputs.py` |
| 修改 | `backend/app/modules/skill_runtime/completion.py` |
| 修改 | `backend/app/modules/skill_runtime/verify.py` |
| 新增 | `backend/tests/skill_runtime/test_reorder_review_bindings.py` |

**要求**

- **`source_bindings.validate`**：在 `calc.reorder_review` 时进入新的独立函数，按设计稿“来源绑定”一节逐字段绑定。
  - KB 规则复用现有排除词正则。
  - 不产生 `scope_confirmation`。
  - 报价的 supplier_id 与翻单记录不一致时报 `supplier_mismatch`。
- **`calculation_inputs.input_issues`**：对 `calc.reorder_review` 检查 `approved_quantity` 与用户输入是否一致。
- **`completion.evaluate`**：新增 `reorder-final-review` 分支，包含设计稿中的 3 条条件。
- **`verify.py`**：新增结论一致性和标签数字核对，只在存在 `calc.reorder_review` 步骤时生效。现有利润和比价核对的行为保持不变。

**测试 `test_reorder_review_bindings.py`**

步骤数据的构造方式参考 `test_source_bindings.py`。用 RO-2601 的种子记录构造各步骤，覆盖以下场景：

1. 全部来源齐全时没有 issues，且 bindings 覆盖全部字段。
2. 改动报价单价报 `source_value_mismatch`。
3. 核算少传一个平台报 `source_value_mismatch`。
4. KB 缺少阈值句时报 `source_missing`。
5. KB 中出现两个不同阈值时报 `source_conflict`。
6. KB 文本含“示例值”时，这份文档被忽略。
7. 用户没给 `approved_quantity` 但参数中传了时报错。
8. `completion`：
   - state 为 3 的翻单记为 `翻单不在待终审状态`；
   - 缺平台核算记为 `缺少平台核算`；
   - 全部齐全时为 complete。
9. `verify_answer`：
   - verdict 为 reject 时写“建议通过”报 `verdict_mismatch`；
   - `计算建议量 400` 报 `bound_amount_mismatch`；
   - 正确答案没有 issues。

**验收**

```powershell
$PY -m pytest tests/skill_runtime/test_reorder_review_bindings.py tests/skill_runtime/test_source_bindings.py tests/skill_runtime/test_answer_integrity.py tests/skill_runtime/test_calculation_inputs.py -q
```

## 任务 5：编排提示、结果解释与受控端到端测试

**文件**

| 操作 | 路径 |
|---|---|
| 修改 | `backend/app/modules/skill_runtime/graph.py` |
| 修改 | `backend/app/modules/skill_runtime/routing.py` |
| 新增 | `backend/tests/skill_runtime/test_reorder_review_flow.py` |

**要求**

- **`graph.py` 的 compose 提示**：增加一句：“翻单终审结论、风险、数量与合同行只使用 calc.reorder_review 输出，不自行改判或换算。”
- **`graph.py` verify 通过后**：仿照 `supplier-quote-compare` 的写法，为 `reorder-final-review` 加前缀：“当前能力仅提供终审建议，不执行审批、驳回或生成合同。”
- **`routing.py` 的 explain**：为 `reorder-review-v1` 增加公式说明，包括：日均销量取较大值、周转、补货时效、计算建议量、终审数量优先级、结论规则。

**测试 `test_reorder_review_flow.py`**

1. 搭建方式参考 `tests/skill_runtime/test_execution.py` 和 `tests/support/skill_tasks.py`。知识库用 `support.qa.confirmed` 写入 `test-data/skill-flows/reorder-review-sop.md` 的全文。
2. `McpConnections.call` 打桩为：按工具名直接调用导入后的 `demo-hub` 服务模块函数，导入方式同任务 1。这样测试数据与种子保持一致。
3. 模型用脚本化 `tool_calls`，计算参数从种子原值拼装。

至少覆盖以下 5 个场景：

| 场景 | 预期 |
|---|---|
| RO-2604 一次跑完 | `completion.outcome == 'complete'`；答案含只读前缀；`verdict == 'approve'` |
| RO-2605 无报价，模型不调用计算器 | outcome 为 partial；missing 包含计算缺口 |
| 关键词 SOFA-M3 | 模型发起 `user__request` select，候选为 RO-2601 和 RO-2602（不含 RO-2606），任务进入等待；按现有命令接口选择 RO-2601 后继续，结果为 complete |
| 在上一任务基础上回复“按 300 件通过” | `approved_quantity` 更新为 300；重新计算后 `decision_quantity_source == 'approved'` |
| demo-hub 连接失败 | 结果不含业务数字，且标注连接缺口 |

端到端用例中 `as_of_date` 为当天日期，只断言 `delivery_date` 等于当天加交货天数，不写死具体日期。

**验收**

```powershell
$PY -m pytest tests/skill_runtime/test_reorder_review_flow.py -q
```

## 任务 6：部署接入与全量回归

**文件**

| 操作 | 路径 |
|---|---|
| 修改 | `compose.yaml` |
| 修改 | `.env.example` |
| 修改 | `examples/demo-erp-mcp/README.md`（加一句指向 demo-hub 的说明） |
| 按需修改 | `docs/docker-environment.md`（仅在其中列出服务清单时才改） |
| 新增 | `docs/validation/reorder-final-review/README.md` |

**要求**

- **`compose.yaml`**：新增服务 `demo-hub`，写法与 `demo-erp` 相同：
  - `profiles: [demo]`
  - `build.context: ./examples/demo-hub-mcp`
  - `env_file` 指向可选的 `.env`
  - 端口 `127.0.0.1:${DEMO_HUB_PORT:-8766}:8766`
  - `restart: "no"`
- **`.env.example`**：在现有 demo-erp 示例旁加一条注释示例，同时登记两个服务：
  ```
  MCP_SERVERS=[{"id":"demo-erp","url":"http://demo-erp:8765/mcp","auth_env":"DEMO_ERP_TOKEN","timeout_seconds":15},{"id":"demo-hub","url":"http://demo-hub:8766/mcp","auth_env":"DEMO_HUB_TOKEN","timeout_seconds":15}]
  ```
- **验证记录**：在 `docs/validation/reorder-final-review/README.md` 中记录本机执行的命令、提交号、通过数和跳过数。只写实际执行过的内容。

**验收**

```powershell
docker compose --profile demo config --quiet
cd backend; $env:PYTHONPATH='.'; $PY -m pytest tests/skill_runtime tests/api/test_capabilities.py -q
git diff --exit-code cd4009c -- contracts/openapi.json frontend
```

**完成标准**

- 全量回归无失败。基线为 171 passed、23 skipped，新增用例后 passed 数上升，skipped 数不增加。
- OpenAPI 契约和前端目录相对基线没有变化。

## 交付给验收人

完成后请提供以下内容：

1. 分支最新提交号和各任务的提交列表。
2. 每个任务验收命令的原始输出尾部。
3. 偏离设计稿的地方及理由。没有偏离时写“无”。
4. 未完成或未验证的项。

验收人将依次执行：

- 审阅 `cd4009c..HEAD` 的 diff；
- 重跑全部验收命令；
- 在本机 Docker 启动 demo-hub，完成接入，跑设计稿验收标准第 4 条中的真实对话。
