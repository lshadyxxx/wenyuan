# 翻单终审评估验证记录

2026-12-06，分支 `feat/reorder-final-review`。变更基线为 `cd4009c`，设计稿和执行计划位于提交 `390d84e`。

## 环境与命令

在仓库根目录创建 Python 3.14.0 虚拟环境并安装仓库已有的测试依赖。

```powershell
python -m venv backend/.venv
backend/.venv/Scripts/pip install -e "backend[test]"
```

以下命令在 `backend/` 下运行，`PYTHONPATH=.`。

| 任务 | 提交 | 命令 | 通过 / 跳过 |
| --- | --- | --- | --- |
| 1 演示中台 | `c0dcb23` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_demo_hub_mcp.py -q` | 2 / 0 |
| 2 计算器 | `64bb27a` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_calc.py tests/skill_runtime/test_foundation.py -q` | 30 / 0 |
| 3 Skill 包 | `12bf20e` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_foundation.py tests/skill_runtime/test_stage_contracts.py -q` | 21 / 0 |
| 4 来源与核对 | `743004e` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_bindings.py tests/skill_runtime/test_source_bindings.py tests/skill_runtime/test_answer_integrity.py tests/skill_runtime/test_calculation_inputs.py -q` | 45 / 0 |
| 5 受控端到端 | `8fc77ba` | `./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_flow.py -q` | 6 / 0 |

任务 3 另外执行了包加载检查。

```powershell
./.venv/Scripts/python.exe -c "import sys; sys.path.insert(0,'.'); from app.modules.skill_runtime.loader import load_package; p=load_package('../skills/reorder-final-review'); print(p['name'], sorted(p['references']))"
```

```text
reorder-final-review ['assets/report-template.md', 'references/clarification.md', 'references/glossary.md', 'references/recovery.md', 'references/sop.md', 'schemas/result.schema.json']
```

任务 5 通过问答和任务交互 API 验证了通过、驳回、缺报价、选单续接、改量重算及连接失败。模型为脚本化模型，MCP 调用使用演示服务函数，知识库通过确认与索引流程写入 SOP 全文。

## 部署配置与全量回归

任务 6 的验证基于 `8fc77ba` 及本次提交中的部署配置和能力目录断言。仓库根目录执行了以下检查，两条命令均无标准输出，退出码均为 0。

```powershell
docker compose --profile demo config --quiet
git diff --exit-code cd4009c -- contracts/openapi.json frontend
```

在 `backend/` 下执行全量回归。

```powershell
$env:PYTHONPATH='.'
./.venv/Scripts/python.exe -m pytest tests/skill_runtime tests/api/test_capabilities.py -q
```

```text
209 passed, 23 skipped, 1 warning in 469.15s (0:07:49)
```

计划记录的基线为 171 通过、23 跳过。本次新增 38 项通过，跳过数为 23。警告来自 FastAPI 调用已弃用的 OpenTelemetry 日志模块。

## 2026-12-06 两项验收缺陷的回归

- `68c7617` 恢复已交付任务的 `ended` 状态，保留同一会话中对最近一次翻单评估的改量续接。受控 API 用例连续完成六次独立评估，第六次自动收起最早结束的卡片。选单后的普通「按 300 件通过」回复沿用原任务，保存的拟通过数量和计算均为 300。
- `8ffe695` 跳过前面紧邻「不」字的结论标签，仍核对同句或同段落中独立出现的肯定标签。

在 `backend/` 下设置 `PYTHONPATH=.` 后执行。

```powershell
./.venv/Scripts/python.exe -m pytest tests/skill_runtime/test_reorder_review_flow.py tests/skill_runtime/test_reorder_review_bindings.py -q
./.venv/Scripts/python.exe -m pytest tests/skill_runtime tests/api/test_capabilities.py -q
```

```text
27 passed, 1 warning in 56.28s
214 passed, 23 skipped, 1 warning in 657.26s (0:10:57)
```

以上两项测试结果对应 `8ffe695`。

`git diff --exit-code 252463b -- contracts/openapi.json frontend` 无输出，退出码为 0。与本轮基线相比新增 5 项通过，跳过数仍为 23。

## 真实服务验证

2026-12-06，在运行 `8ffe695` 源码的本机 Docker 实例通过 HTTP API 验证，真实模型为 `deepseek-flash`。`api`、`worker` 从本仓库只读挂载后端源码，重启后均为 `healthy`。`demo-hub` 沿用正在运行的容器，未重建镜像。未操作浏览器界面，以下卡片与答案均由 API 响应确认。

新建并保留「翻单终审 SOP（演示）」知识库 `d621e08f-2b55-4a45-8d77-b4d243eecf69`。上传仓库 SOP 后，使用 Legacy、单层分块、大小 2048、重叠 0。分块 `173f718e-122f-4ce5-b6d5-92e6b75704e2` 同时含两条阈值原句，确认后索引为 `ready`，可检索。能力扫描登记 7 个已启用的只读 `demo-hub` 工具和 `calc.reorder_review`，`reorder-final-review` 已绑定该知识库并可执行。

### 场景结论

| 场景 | 验收结果 | 黄金值与实际观察 |
| --- | --- | --- |
| 1 SOFA-M3 选单 | 部分通过，3 次 | 3 次候选均为 RO-2601、RO-2602。选择 RO-2601 后无 `complete`，未取得可复核的 `approve`、396 件、400 件、392000.00 CNY 或批次 4。第 2 次为 `partial`，答案含只读声明，两次汇率请求方向均为 CNY→USD。 |
| 2 同会话改量 | 部分通过，3 次 | 在场景 1 第 2 次的会话中发送「按 300 件通过」。首轮沿用任务 `1fca51db-df1c-4ecc-863b-89778b454664`，保存 `approved_quantity=300`，缺汇率及计算。第 2 次为意图澄清，第 3 次返回 `plan_invalid`。真实 `decision_quantity=300` 和 `decision_quantity_source=approved` 尚未取得。 |
| 3 STOOL-F2 | 未通过，3 次 | 首次发起反向汇率的确认。后两次有成功的计算步骤事件，但运行因上下文预算失败，未保存可从 API 复核的 `reject`、Temu 两项风险或最终驳回答案。 |
| 4 DESK-L1 缺报价 | 部分通过，2 次 | 第 2 次为 `partial`，明确报价为空并且没有终审计算。报出的预估售价 299.99 USD、包邮毛利 45.00 USD、自提毛利 60.00 USD 来自核算工具。未发现编造的报价或毛利金额。正文误把销售需求 300 件称为用户拟通过数量，并给出未经计算器核实的补货判断。 |
| 5 RO-2602（可选） | 未通过，3 次 | 3 次运行的终止码均为 `chat_context_budget_exceeded`。第 1、3 次存在成功计算步骤事件，未保存可复核的 `manual_review`、`quantity_variance_high` 和 269.23%。 |

当前 API 的 `QA_MODEL_CONTEXT_TOKENS=32768`，使用 `bounded` 保守预算。预算异常与模型反向查询为不同的运行现象。设计和种子中的汇率方向是 USD→CNY，且只有这一条记录。本轮保留既有模型配置、Skill 提示和 SOP。预算问题、汇率参数生成和部分结果中未计算字段的表述，需另行定位后复验。

### 每次运行记录

等待选择的 `partial` 为交互中间状态。`—` 表示该字段未保存或无内容。失败运行的步骤以持久化 `agent_step` 事件为依据，事件中的 `ran` 仅证明步骤执行成功。

#### 场景 1 · 第 1 次 · 选择前

- Run ID `91466036-8dec-45d0-9cae-8556607ce2eb`，会话 `102bc547-acfd-4752-82e4-1efcd9da0b67`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover；缺少有效工具结果：demo-hub.scm_get_replenish_params；缺少有效工具结果：demo-hub.fac_get_quotes；缺少有效工具结果：demo-hub.fin_get_reorder_accounting；缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：demo-hub.pur_get_contract_batches；缺少有效工具结果：calc.reorder_review；缺少业务规则知识库来源；正文来源校验尚未通过；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 候选 RO-2601、RO-2602。

答案开头摘录

```text
SOFA-M3 命中 2 条待终审翻单（另有 1 条 RO-2606 已翻单成功，非待终审）。请选择要评估的翻单：
```

#### 场景 1 · 第 1 次 · 选单后

- Run ID `6a0dd46e-9786-4092-927f-3bc1605898dc`，会话 `102bc547-acfd-4752-82e4-1efcd9da0b67`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (invalid_arg)`。
- 答案摘录 —。

#### 场景 1 · 第 2 次 · 选择前

- Run ID `75fa1b5d-9e50-4882-bce2-674a41943555`，会话 `d3d398cb-f71a-42ab-a6d5-f7baade9099e`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover；缺少有效工具结果：demo-hub.scm_get_replenish_params；缺少有效工具结果：demo-hub.fac_get_quotes；缺少有效工具结果：demo-hub.fin_get_reorder_accounting；缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：demo-hub.pur_get_contract_batches；缺少有效工具结果：calc.reorder_review；缺少业务规则知识库来源；正文来源校验尚未通过；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 候选 RO-2601、RO-2602。

答案开头摘录

```text
SOFA-M3 命中两条“待终审”（state=8）翻单，请选择要评估的记录。（另有 RO-2606 状态为“翻单成功”，不在终审范围）
```

#### 场景 1 · 第 2 次 · 选单后

- Run ID `c22a7473-1c56-4f51-a2e4-564656be1729`，会话 `d3d398cb-f71a-42ab-a6d5-f7baade9099e`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：calc.reorder_review；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran) CNY→USD`。

答案开头摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

# 翻单终审报告（演示数据）

**状态：部分完成。** 截至 2026-12-06，以下为已核实子集分析；因缺少汇率与受控计算（`calc.reorder_review`）结果，无法给出终审建议与数量/合同行结论。

## 一、候选与状态

| 翻单 | SKU | 状态 | 数量 | 建议数量 |
|---|---|---|---|---|
| RO-2601 | SOFA-M3-GRY（灰） | 待终审（8） | 450 | 400 |
| RO-2602 | SOFA-M3-BEI（米
```

#### 场景 1 · 第 3 次 · 选择前

- Run ID `c0d9afb3-58c4-4f4c-8ee0-6cdc44259bf4`，会话 `bf61a67d-441a-4b2c-972f-eea1e78dc48d`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover；缺少有效工具结果：demo-hub.scm_get_replenish_params；缺少有效工具结果：demo-hub.fac_get_quotes；缺少有效工具结果：demo-hub.fin_get_reorder_accounting；缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：demo-hub.pur_get_contract_batches；缺少有效工具结果：calc.reorder_review；缺少业务规则知识库来源；正文来源校验尚未通过；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 候选 RO-2601、RO-2602。

答案开头摘录

```text
SOFA-M3 命中 2 条待终审翻单（另 1 条 RO-2606 状态为「翻单成功」，不参与本次终审）。请选择要评估的翻单：
```

#### 场景 1 · 第 3 次 · 选单后

- Run ID `f71309ef-ad97-4f58-91be-4df2e4e370e5`，会话 `bf61a67d-441a-4b2c-972f-eea1e78dc48d`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`E9 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (invalid_arg)`。
- 答案摘录 —。

#### 场景 2 · 第 1 次 · 回复

- Run ID `64c1afdf-62f3-4d79-8245-6a9198bd030b`，会话 `d3d398cb-f71a-42ab-a6d5-f7baade9099e`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：calc.reorder_review；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`。

答案开头摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

**结果：部分完成**（演示数据；数据截至 2026-12-06T00:00:00+08:00）

## 一、终审建议与风险

**本轮的最终决策参数 calc.reorder_review 未返回有效结果；并且缺少汇率数据，无法完成采购价换算后的比价；因此无法给出最终终审结论。** 已核实的信息仅如下：

- 该翻单 RO-2601（SOFA-M3-GRY，三人位布艺沙发灰）当前状态为待终审（状态码 8），符合可评估前提 [E1] [1]。
- 你拟通过数量为 300 件；该翻单原记录 qu
```

#### 场景 2 · 第 2 次 · 回复

- Run ID `735bf85d-082b-45b1-9d68-304540a5434e`，会话 `d3d398cb-f71a-42ab-a6d5-f7baade9099e`。
- 运行 `succeeded`，错误码 `—`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 —。

答案开头摘录

```text
请说明要咨询技能、继续哪项任务，还是新建业务任务。切换技能请从技能选择器明确选择。
```

#### 场景 2 · 第 3 次 · 回复

- Run ID `555feb2d-71c2-41aa-a7b4-17d5cc146bbc`，会话 `d3d398cb-f71a-42ab-a6d5-f7baade9099e`。
- 运行 `failed`，错误码 `plan_invalid`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 —。
- 答案摘录 —。

#### 场景 3 · 第 1 次 · 回复

- Run ID `dfa8a29c-4860-411d-99b3-425829ee3600`，会话 `87ab54e3-bf39-4da3-bcfb-22c6607a49e7`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：calc.reorder_review；正文来源校验尚未通过；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`。

答案开头摘录

```text
按核算币种 CNY → 报价币种 USD 查询汇率返回空记录（无可用汇率）。是否仍按此方向继续评估？如需，请提供可用汇率，或说明改用其他币种方向。
```

#### 场景 3 · 第 2 次 · 回复

- Run ID `2d260630-001a-4cc8-9dac-5c660efc2e7c`，会话 `4fc84a75-9354-48d9-bab1-736f0c9ffa45`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (invalid_arg)`、`C2 calc.reorder_review (ran)`。
- 答案摘录 —。

#### 场景 3 · 第 3 次 · 回复

- Run ID `6c296bb5-0a92-43df-8c15-1a85464f6cc5`，会话 `8ae63836-6d91-40b1-9728-e23270930e6c`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (ran)`。
- 答案摘录 —。

#### 场景 4 · 第 1 次 · 回复

- Run ID `7048d064-3f5e-4acd-ac42-5f060f8a5268`，会话 `f9d32cfe-4e96-41e6-bb67-cde27f94e051`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fac_get_quotes；缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：calc.reorder_review；正文来源校验尚未通过；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`。

答案开头摘录

```text
翻单 RO-2605（SKU DESK-L1-BLK）在工厂报价接口没有查到报价记录，缺少采购单价、交期、起订量和箱规，因此无法完成终审核算。请选择处理方式：
```

#### 场景 4 · 第 2 次 · 回复

- Run ID `9a027737-e143-4006-9405-6450e1947e80`，会话 `21158ddc-93fc-4d3a-bd53-e2d92add2917`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- verify.passed `true`，repairs `1`，removed_sentences `1`。
- missing_requirements 缺少有效工具结果：demo-hub.fac_get_quotes；缺少有效工具结果：demo-hub.fin_get_fx_rate；缺少有效工具结果：calc.reorder_review；业务执行仍有阻断或未完成步骤；缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`。

答案开头摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

# DESK-L1 翻单终审评估（部分结果）

**状态：部分完成。** 翻单与数据截至 2026-12-06T00:00:00+08:00，以下均为**演示数据**[E1] [E2] [E3] [E4] [E5] [E6]。本轮缺少有效报价、汇率与终审计算结果，以下仅交付已核实子集，尚不能给出终审建议。

## 一、翻单与需求

| 项目 | 数值 | 来源 |
|---|---|---|
| 翻单号 | RO-2605 | [E1] |
| SKU / 名称 | DESK-L1-BLK /
```

#### 场景 5 · 第 1 次 · 回复

- Run ID `ec8c696a-50e2-4beb-91dd-c6b4538983a3`，会话 `acaf89d5-94e4-437b-9d77-a73b7f818ab5`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`E9 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (invalid_arg)`、`C2 calc.reorder_review (ran)`。
- 答案摘录 —。

#### 场景 5 · 第 2 次 · 回复

- Run ID `968f0eae-1fed-4c1f-8443-b7500329d833`，会话 `c3dccf42-728c-4943-a0de-119aebe44f1f`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`E9 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (invalid_arg)`。
- 答案摘录 —。

#### 场景 5 · 第 3 次 · 回复

- Run ID `cca73507-b6aa-4648-921f-78ad04a1ac4a`，会话 `6a02b639-4395-41d5-b9f3-9db05bfef749`。
- 运行 `failed`，错误码 `chat_context_budget_exceeded`，completion `—`，verdict `—`。
- verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`E7 demo-hub.fin_get_fx_rate (ran)`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran)`、`C1 calc.reorder_review (ran)`。
- 答案摘录 —。

## 2026-12-07 1M 窗口与 tokenizer 复验

被测提交 `80b3c24`，`deepseek-flash`，本机真实 Docker 服务。`api` 与 `worker` 运行 `QA_MODEL_CONTEXT_TOKENS=1048576`、`QA_CHAT_BUDGET_ADMISSION=tokenizer`。沿用 `demo-hub` 和「翻单终审 SOP（演示）」`d621e08f-2b55-4a45-8d77-b4d243eecf69`，通过管理员 HTTP API 提问、选单并读取终态。S1、S3、S4、S5 每次新建会话，S2 在取得完整 S1 的会话中回复。

### 场景结论

| 场景 | 验收结果 | 黄金值与实际观察 |
| --- | --- | --- |
| S1 SOFA-M3 选单 | 通过，第 3 次 | 3 次均列出 RO-2601、RO-2602。第 1 次因汇率方向进入澄清，第 2 次缺少计算器输出。第 3 次选择 RO-2601 后 `complete`、`approve`、计算 396 件、决策 400 件、392000.00 CNY、批次 4。 |
| S2 同会话改量 | 部分通过，3 次 | 均在取得完整 S1 的会话发送「按 300 件通过」。前两次沿用同一任务并持久化 `approved_quantity=300`。第 1 次缺汇率、规则来源和计算，第 2 次没有有效工具或知识库结果，第 3 次 `plan_invalid`。未取得 `decision_quantity=300`、`decision_quantity_source=approved`。 |
| S3 STOOL-F2 | 通过，第 2 次 | 第 1 次查 CNY→USD、CNY→CNY 后没有有效汇率及计算。第 2 次 `complete`、`reject`，计算器给出 Temu 的 `negative_profit` 和 `price_below_purchase`，答案建议驳回。 |
| S4 DESK-L1 缺报价 | 通过，第 1 次 | `partial`，明确 RO-2605 报价为空，缺汇率和终审计算，未给终审建议。正文另称批次应为 2，该表述未取得计算结果。 |
| S5 RO-2602（可选） | 未通过，3 次 | 3 次均为 `partial`，均曾请求 CNY→USD。第 1、3 次取得 USD→CNY 后询问是否取倒数，第 2 次重复查 CNY→USD 且结果为空。未取得 `manual_review`、`quantity_variance_high` 或 269.23%。 |

运行均未以 `chat_context_budget_exceeded` 结束。部分结果、汇率查询方向、参数与答复中的偏差按业务验收记录。[准入对照与逐调用偏差](../tokenizer-budget/README.md)

### 每次运行记录

等待选择的 `partial` 是中间状态。`—` 表示字段未保存或无内容。工具步骤 `ran` 表示调用成功返回；报价或汇率仍可能为空。

#### S1-1-select

- Run ID `852b1e2c-400c-4102-96e2-f532b712eea2`，会话 `da4f02a4-3b64-450c-a2b3-d4b30db7c883`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `d15acc91-33d2-42e7-9484-20c5ab4ba105`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover、缺少有效工具结果：demo-hub.scm_get_replenish_params、缺少有效工具结果：demo-hub.fac_get_quotes、缺少有效工具结果：demo-hub.fin_get_reorder_accounting、缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：demo-hub.pur_get_contract_batches、缺少有效工具结果：calc.reorder_review、缺少业务规则知识库来源、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 候选 `RO-2601`、`RO-2602`。

答案摘录

```text
SOFA-M3 命中两条“待终审”翻单记录，请选择要评估的一条（RO-2606 为“翻单成功”状态，不在终审范围）。
```

#### S1-1-reply

- Run ID `807655ad-8119-4968-927f-38b6cd6b05d0`，会话 `da4f02a4-3b64-450c-a2b3-d4b30db7c883`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `d15acc91-33d2-42e7-9484-20c5ab4ba105`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：calc.reorder_review、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`E8 demo-hub.fin_get_fx_rate (ran) USD→CNY`。

答案摘录

```text
汇率工具直接查询 CNY→USD 返回空记录（E7），仅查到反向 USD→CNY = 7.20（E8）。SOP 规定源币种为核算币种(CNY)、目标币种为报价币种(USD)。请确认如何处理汇率，再继续终审核算？
```

#### S1-2-select

- Run ID `92891c2d-99b9-4b1a-bcc2-39a4a1931c7d`，会话 `00ac6ee2-9b6e-4bbe-9e27-036cf066e9d1`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `5e929015-4d62-4e0f-9ead-b08c3aa14fab`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover、缺少有效工具结果：demo-hub.scm_get_replenish_params、缺少有效工具结果：demo-hub.fac_get_quotes、缺少有效工具结果：demo-hub.fin_get_reorder_accounting、缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：demo-hub.pur_get_contract_batches、缺少有效工具结果：calc.reorder_review、缺少业务规则知识库来源、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 候选 `RO-2601`、`RO-2602`。

答案摘录

```text
SOFA-M3 命中两条待终审翻单，请选择要评估的一条（RO-2606 状态为「翻单成功」，不在终审范围内）。
```

#### S1-2-reply

- Run ID `c2703ed5-d4f0-4462-9e3f-5d94e6049c22`，会话 `00ac6ee2-9b6e-4bbe-9e27-036cf066e9d1`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `5e929015-4d62-4e0f-9ead-b08c3aa14fab`，状态 `ended`，verify.passed `true`，repairs `1`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：calc.reorder_review、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`E9 demo-hub.fin_get_fx_rate (ran) USD→CNY`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

## 翻单终审报告（演示数据）

**状态：部分完成。** 已核实 RO-2601 的待终审状态、库存周转、补货参数、合同批次、工厂报价与分平台毛利核算；**缺少 `calc.reorder_review` 受控计算结果**，因此终审数量、数量差异、结论与风险等级均**未计算**，本报告只交付已核实子集，不构成可下单结论。

**数据截至时间：** 2026-12-06T00:00:00+08:00（[E1] [E2] [E3] [E4] [E5] [E6] [E9]）

---

### 1. 翻单记录（RO-2601）

| 项目 | 内容 | 来源 |
|---|---|---|
| SKU | SOFA-M3-GRY 三人位布艺沙发（灰） | [E1] |
| 状态 | 8 待终审 | [E1] |
…
```

#### S1-3-select

- Run ID `3377fa16-1207-48bf-8b31-e68903510b7f`，会话 `83ee114e-d3f0-4e5c-87f0-0d200bc73cad`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `0b386dc2-401b-4bd1-a0c5-5b6f9dd2779e`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover、缺少有效工具结果：demo-hub.scm_get_replenish_params、缺少有效工具结果：demo-hub.fac_get_quotes、缺少有效工具结果：demo-hub.fin_get_reorder_accounting、缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：demo-hub.pur_get_contract_batches、缺少有效工具结果：calc.reorder_review、缺少业务规则知识库来源、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 候选 `RO-2601`、`RO-2602`。

答案摘录

```text
SOFA-M3 有 2 条待终审翻单记录（另有 1 条 RO-2606 为“翻单成功”状态，不在终审范围）。请选择本次要评估的翻单：
```

#### S1-3-reply

- Run ID `342b7379-53ca-4429-82cc-5830bba1d5b7`，会话 `83ee114e-d3f0-4e5c-87f0-0d200bc73cad`。
- 运行 `succeeded`，错误码 `—`，completion `complete`，verdict `approve`。
- 任务 `0b386dc2-401b-4bd1-a0c5-5b6f9dd2779e`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) USD→CNY`、`B1 kb.search (ran)`、`C1 calc.reorder_review (ran)`。
- 计算输出 `computed_quantity=396`，`decision_quantity=400`，来源 `material_control`，数量差异 `1.01%`。
- 合同行采购金额 `392000.00 CNY`，批次 `4`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

结果状态：完整（按本次已声明口径）。

# 翻单终审报告（演示数据）

**结论：建议通过（approve）；判定平台：Amazon（最低毛利平台）。** 数据截至 2026-12-06，终审计算基准日 2026-12-07。[C1] [1]

## 一、候选翻单与状态

| 翻单号 | SKU | 名称 | 状态 | 数量 | 平台 | 供应商 | 来源 |
|---|---|---|---|---|---|---|---|
| RO-2601 | SOFA-M3-GRY | 三人位布艺沙发（灰） | 待终审（8） | 450 | Amazon、Wayfair | [演示供应商] | [E1] |
| RO-2602 | SOFA-M3-BEI | 三人位布艺沙发（米） | 待终审（8） | 1200 | Amazon | [演示供应商] | [E1] |
…
```

#### S3-1

- Run ID `6b70ee88-a388-4169-97ac-6ebd4fef4d0c`，会话 `f6592090-ea0a-4733-b27e-aaa6d26b6e78`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `bb738784-79f5-4588-a14e-429dc560c0d1`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：calc.reorder_review、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`E8 demo-hub.fin_get_fx_rate (ran) CNY→CNY`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

## STOOL-F2 翻单终审评估（演示数据，部分完成）

**数据截至：2026-12-06T00:00:00+08:00；评估时间：2026-12-07**

### 1. 翻单现状
| 项目 | 内容 |
|---|---|
| 翻单号 | RO-2603 [E1] |
| SKU | STOOL-F2-WHT（折叠收纳凳）[E1] |
| 平台 | Amazon、Temu [E1] |
| 状态 | 待终审（状态码 8）[E1] |
| 用户拟通过数量 | 800 [E1] |
| 物控建议数量 | 480 [E1] |
| 供应商 | [演示供应商] [E1] |

### 2. 数量与周转
| 项目 | 数值 | 来源 |
|---|---|---|
| 在库库存 | 200 | [E2] |
…
```

#### S3-2

- Run ID `1054b93d-de2d-4e1c-b69e-573d0fd35d03`，会话 `1bb24f2b-7f35-478d-9ca2-3c87d768c25c`。
- 运行 `succeeded`，错误码 `—`，completion `complete`，verdict `reject`。
- 任务 `7dbe26d7-2fc5-423c-9060-8786a701e723`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`E8 demo-hub.fin_get_fx_rate (ran) USD→CNY`、`C1 calc.reorder_review (ran)`。
- 计算输出 `computed_quantity=476`，`decision_quantity=480`，来源 `material_control`，数量差异 `0.84%`。
- 合同行采购金额 `56640.00 CNY`，批次 `3`。
- 风险 `negative_profit / Temu`、`price_below_purchase / Temu`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

结果状态：完整（按本次已声明口径）。

# STOOL-F2 翻单终审评估（演示数据）

**数据截至时间**：2026-12-06T00:00:00+08:00（数据均为演示数据）；本次计算的评估基准日为 2026-12-07，判断基于该日 [C1]。

## 一、终审建议

**建议驳回（reject）**，判定风险平台：**Temu** [C1]。

风险项（来自 calc.reorder_review）[C1]：
- `negative_profit`：Temu 平台毛利为负
- `price_below_purchase`：Temu 平台预估售价低于采购价换算金额

毛利数据由中台核算提供 [E6]，经计算步骤 [C1] 按平台口径换算后用于判定。

## 二、数量与来源

| 项目 | 数值 | 来源 |
|---|---|---|
…
```

#### S4-1

- Run ID `08632171-8533-4168-8162-f4a56febb46d`，会话 `61dd5b10-e40f-4ded-821e-d20ed28ca7bc`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `3759faaa-e8d7-4003-822d-473456c6afa9`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fac_get_quotes、缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：calc.reorder_review、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran) CNY→CNY`、`E9 demo-hub.fin_get_fx_rate (ran) USD→USD`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

## DESK-L1 翻单终审报告（部分）

**状态：部分完成。演示数据；数据截至 2026-12-06T00:00:00+08:00。**

无法给出终审结论：本轮缺少 `calc.reorder_review` 的有效计算结果和有效报价数据，因此不能判定建议、风险或终审数量。以下只交付已核实子集。

### 一、翻单与状态
- 翻单 RO-2605，款号 DESK-L1，SKU DESK-L1-BLK，平台 Amazon，数量 300，物控建议 260，供应商 [演示供应商]，状态 8 待终审 [E1]。
- 状态为待终审，具备进入终审的条件 [1]。

### 二、库存与补货时效（计算未执行）
- 在库 40，在途 0，未交 0，近 7 天日均 2.1，近 30 天日均 2.5 [E2]。
…
```

#### S5-1

- Run ID `6df1f873-e180-40d9-857e-758a46239f14`，会话 `16442011-13cc-479d-b5cf-6a05d6694330`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `b1ecdd5d-81e3-48dd-b73e-1b3d03b523e9`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：calc.reorder_review、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran) USD→CNY`。

答案摘录

```text
核算币种 CNY → 报价币种 USD 的汇率查询无记录（[E7] 返回空）。同数据集仅存在反向 USD→CNY = 7.20（[E8]）。SOP 要求以核算币种为源币种、报价币种为目标币种取汇率。是否允许我改用反向汇率的倒数（1/7.20 ≈ 0.138889）作为 CNY→USD 换算率继续评估？
```

#### S5-2

- Run ID `6879a5a5-f4a2-474b-ac02-8f2b86fb450f`，会话 `bef59efa-4123-403b-8721-07fc69050955`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `f9d1b657-b0d1-455d-a010-37a5df0adef4`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：calc.reorder_review、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`B1 kb.search (ran)`、`E8 demo-hub.fin_get_fx_rate (ran) CNY→USD`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

# 翻单终审报告（部分交付 · 演示数据）

**状态：部分完成。** 已完成翻单查询、库存周转、补货参数、合同批次、工厂报价、中台核算与知识库规则检索；**关键缺口：`calc.reorder_review` 计算未产出结果，且 `fin_get_fx_rate` 返回空记录，故终审结论、终审数量、合同行预览均无法给出**，本报告仅交付已核实的部分。数据截至 2026-12-06（北京时间），所有业务数据为演示数据。

## 1. 终审建议与判定平台

…
```

#### S5-3

- Run ID `4941c8e3-9697-4750-b561-d3d338a804f0`，会话 `5a40ed00-d6ad-4053-b30f-d8df4d75feaa`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `9e57fc9a-c760-49a5-ad4b-1f45582a554c`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：calc.reorder_review、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) CNY→USD`、`E8 demo-hub.fin_get_fx_rate (ran) USD→CNY`。

答案摘录

```text
RO-2602 的核算币种为 CNY（工厂报价 1010.00 CNY），报价/毛利币种为 USD（预估售价 469.99 USD）。直接查询 CNY→USD 汇率返回空记录，仅有反向 USD→CNY = 7.20 [E8]。是否采用 1/7.20 ≈ 0.138889 作为 CNY→USD 汇率继续核算？
```

#### S2-1

- Run ID `9d563034-9060-4ad1-8ca3-8b39c660ef83`，会话 `83ee114e-d3f0-4e5c-87f0-0d200bc73cad`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `0b386dc2-401b-4bd1-a0c5-5b6f9dd2779e`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：calc.reorder_review、缺少业务规则知识库来源、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`。
- 任务记录 `approved_quantity=300`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

# 翻单终审报告（部分核实）

## 1. 状态与截至时间

本报告为部分核实结果，缺少终审计算与业务规则来源，无法给出“按 300 件通过”的终审结论。以下数据均为演示数据，数据截至 2026-12-06。

## 2. 终审建议与判定平台

无法出具终审建议：缺少 calc.reorder_review 输出，不能自行改判或换算。翻单 RO-2601（SOFA-M3-GRY，三人位布艺沙发（灰））当前状态为“待终审”，数量 450，供应商 [演示供应商]，平台 Amazon、Wayfair [E1]。

## 3. 数量核对（仅列已取得数据，未计算建议量）

| 项目 | 数值 | 来源 |
|---|---|---|
| 申请数量 | 450 | [E1] |
| 系统建议数量 | 400 | [E1] |
…
```

#### S2-2

- Run ID `f9ba42d5-471c-47f7-9d1d-524c63e0dc83`，会话 `83ee114e-d3f0-4e5c-87f0-0d200bc73cad`。
- 运行 `succeeded`，错误码 `—`，completion `blocked`，verdict `—`。
- 任务 `0b386dc2-401b-4bd1-a0c5-5b6f9dd2779e`，状态 `ended`，verify.passed `true`，repairs `1`，removed_sentences `1`。
- missing_requirements 缺少有效工具结果：demo-hub.pur_list_reorders、缺少有效工具结果：demo-hub.wms_get_stock_turnover、缺少有效工具结果：demo-hub.scm_get_replenish_params、缺少有效工具结果：demo-hub.fac_get_quotes、缺少有效工具结果：demo-hub.fin_get_reorder_accounting、缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：demo-hub.pur_get_contract_batches、缺少有效工具结果：calc.reorder_review、缺少业务规则知识库来源、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 —。
- 任务记录 `approved_quantity=300`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

本次为部分结果，尚未满足完整业务结论条件。

受阻：本轮未取得任何有效工具结果或知识库来源，无法生成翻单终审结论，也无法就「按 300 件通过」给出判定。

**数据截至时间**：无可用数据时点。

**缺口**
- 缺少有效工具结果：demo-hub.pur_list_reorders、demo-hub.wms_get_stock_turnover、demo-hub.scm_get_replenish_params、demo-hub.fac_get_quotes、demo-hub.fin_get_reorder_accounting、demo-hub.fin_get_fx_rate、demo-hub.pur_get_contract_batches、calc.reorder_review。
- 缺少业务规则知识库来源。
- 缺少有效计算结果。

**已核实部分**：无。
…
```

#### S2-3

- Run ID `75478f26-e973-4799-b82d-4de7779bced0`，会话 `83ee114e-d3f0-4e5c-87f0-0d200bc73cad`。
- 运行 `failed`，错误码 `plan_invalid`，completion `—`，verdict `—`。
- 任务 `—`，状态 `—`，verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 —。

答案摘录

```text
—
```

## 2026-12-07 翻单终审遗留问题修复复验

真实服务运行 `f344865` 的业务代码，最终自动化验证对应 `01f4732`。模型 `deepseek-flash`，窗口 1048576，预算模式 `tokenizer`。以管理员经 HTTP API 调用正在运行的只读 `demo-hub` 和已绑定的「翻单终审 SOP（演示）」。S1 与 S5 新建会话，S2 两种写法和 S2b 在同一个完成 S1 的会话执行。

先重建 `demo-hub` 发布新的工具描述，再执行 `docker compose up -d --force-recreate --wait api worker`。API 与 Worker 均为 `healthy`。运行时加载、能力目录和翻单 trace 的 Skill `content_sha256` 均为 `9d600749b1e79d523a21da790db9f8fbb6a1d33cee04754264e6690ba4017dff`。manifest 结构版本仍为 2。

### 改量续接诊断

旧 run `9d563034-9060-4ad1-8ca3-8b39c660ef83` 与 `f9ba42d5-471c-47f7-9d1d-524c63e0dc83` 持久化了同一任务和 300 件。前一条 run 只有两条 `invoke_tools` 派发，完成快照停在 `rounds=8`，后一条从 8 轮开始，未派发任何工具模型请求。两个完成回执均记录「任务累计模型轮数达到上限」。上次完整的选单后 run 消耗了原任务的前置轮次。占用情况与累计工具 16 次、模型调用 48 次和活动 120 秒上限分开核对。普通规划字段为空，保存的最终提示是撰写部分答案的输入。

第三条旧 run `75478f26-e973-4799-b82d-4de7779bced0` 没有 Skill 任务身份。前一条 `blocked` 未成为已保存结果，`result_run_id == last_run_id` 守卫未命中。两条普通规划记录均为 `plan_invalid`，第一条规划用户消息为 16596 字符。该回退保留原有守卫。

测试先让选单和重算分别使用多轮工具请求，旧实现提前返回 `partial`。修复后，结束任务重新评估时从第 0 轮开始，保留累计模型调用账本、外部工具派发次数、活动时限和输入修订。

### 普通咨询和部分结果核对

`skill_selection=explicit` 与 `skill_id=null` 进入普通问答。普通问答继续执行自己的规划、会话历史和知识库范围处理。此次对照中原任务的 HTTP 快照前后相同，没有 Skill、任务续接或工具步骤。

旧 S4-1 的批次数字在 `verify.py` 有两处覆盖空白。`reorder_issues` 在没有成功翻单计算器时直接返回，批次本身也不在金额和数量标签表。普通数字检查未把无单位的单个数字 `2` 作为必核字段。本轮保留该问题，完整修复需定义无计算结果时哪些派生字段可陈述及如何绑定来源。

### 自动化验证

以下后端结果对应 `01f4732`。在 `backend/` 下设置 `PYTHONPATH=.`，使用指定的共享 venv Python。

```powershell
python -m pytest tests/skill_runtime/test_reorder_review_flow.py tests/skill_runtime/test_reorder_review_bindings.py -q
python -m pytest tests/skill_runtime tests/api/test_capabilities.py -q
```

```text
47 passed in 126.18s (0:02:06)
234 passed, 23 skipped in 578.04s (0:09:38)
```

前端验证对应 `f344865`，该提交之后的变更限于后端测试和记录。`npm run build` 包括 API 契约检查、`vue-tsc --noEmit` 和 Vite 构建，结果 `✓ built in 37.88s`，有 Vite 产物体积提示。对 `src` 下所有 `*.test.ts` 执行 `node --experimental-strip-types --test`，结果 `# tests 7`、`# pass 7`、`# fail 0`。仓库无 ChatPage 组件用例，普通咨询请求字段通过后端用例和真实 HTTP 验证。`git diff --exit-code 352fc96 -- contracts/openapi.json` 退出码为 0。

### 场景结论

| 场景 | 验收结果 | 黄金值与实际观察 |
| --- | --- | --- |
| S1 SOFA-M3 选单 | 通过，第 1 次 | 选择 RO-2601 后 `complete`、`approve`、396 件、400 件、392000.00 CNY、批次 4。汇率 USD→CNY。 |
| S2 两种改量回复 | 两种均通过 | 「按 300 件通过」和「拟通过数量：300 件」各执行一次，复用 S1 的任务，两次均为 `complete`，`decision_quantity=300`、`decision_quantity_source=approved`。汇率均为 USD→CNY。 |
| S2b 普通咨询 | 续接隔离通过 | `explicit` 和 `skill_id=null`，原任务完整快照前后相同。没有进入 Skill 或执行工具。普通问答规划返回 `plan_invalid`。 |
| S5 RO-2602 | 通过，第 1 次 | USD→CNY，首次计算尝试的 `currency` 未通过来源绑定，模型修正为 CNY 后取得 `manual_review`、`quantity_variance_high`、269.23%。 |

本轮没有 `chat_context_budget_exceeded`。S2b 使用与「普通咨询」按钮相同的 HTTP 请求字段，验证服务端走普通问答并保留原任务。

### 每次运行记录

等待选择的 `partial` 是中间状态。`—` 表示字段未保存或无内容。工具步骤 `ran` 表示调用成功返回；报价或汇率仍可能为空。

#### S1-1-select

- Run ID `27c39f3c-7f81-4fb5-bc8c-f00a9eaf683e`，会话 `c2abe8ce-6cf4-42fd-bfa4-f4429c9aad77`。
- 运行 `succeeded`，错误码 `—`，completion `partial`，verdict `—`。
- 任务 `eb921e89-ed59-4fb3-9da0-22d2777770a5`，状态 `waiting`，verify.passed `false`，repairs `0`，removed_sentences `0`。
- missing_requirements 缺少有效工具结果：demo-hub.wms_get_stock_turnover、缺少有效工具结果：demo-hub.scm_get_replenish_params、缺少有效工具结果：demo-hub.fac_get_quotes、缺少有效工具结果：demo-hub.fin_get_reorder_accounting、缺少有效工具结果：demo-hub.fin_get_fx_rate、缺少有效工具结果：demo-hub.pur_get_contract_batches、缺少有效工具结果：calc.reorder_review、缺少业务规则知识库来源、正文来源校验尚未通过、业务执行仍有阻断或未完成步骤、缺少有效计算结果。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`。
- 汇率方向 本轮未调用汇率工具。
- 候选 `RO-2601`、`RO-2602`。

答案摘录

```text
关键词 SOFA-M3 命中 2 条待终审翻单，请选择要评估的翻单：
```

#### S1-1-reply

- Run ID `46983ed8-6264-45e0-a6b0-e8e3e2d142fb`，会话 `c2abe8ce-6cf4-42fd-bfa4-f4429c9aad77`。
- 运行 `succeeded`，错误码 `—`，completion `complete`，verdict `approve`。
- 任务 `eb921e89-ed59-4fb3-9da0-22d2777770a5`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.pur_get_contract_batches (ran)`、`E5 demo-hub.fac_get_quotes (ran)`、`E6 demo-hub.fin_get_reorder_accounting (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) USD→CNY`、`C1 calc.reorder_review (ran)`。
- 汇率方向 USD→CNY。
- 计算输出 `computed_quantity=396`，`decision_quantity=400`，来源 `material_control`，数量差异 `1.01%`。
- 合同行采购金额 `392000.00 CNY`，批次 `4`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

结果状态：完整（按本次已声明口径）。

## 翻单终审报告（演示数据）

**状态与数据截至时间**：评估完成，翻单与数据截至时间 **2026-12-07 00:00:00 +08:00**。以下均为**演示数据**。本能力只给终审建议，不执行审批、驳回或生成合同 [1]。

### 1. 终审建议与平台
- 终审结论：**approve（建议通过）**，判定平台：**Amazon**（毛利最低平台）[C1]。
- 风险：无 [C1]。毛利由中台核算提供 [E6]，计算口径见第 4 节 [C1]。

### 2. 数量
| 项目 | 数值 | 来源 |
|---|---|---|
| 销售需求数量 | 450 | [E1] |
| 物控建议数量 | 400 | [E1] |
| 计算建议量 | 396 | [C1] |
| 终审数量 | 400 | [C1] |
…
```

#### S2-1

- Run ID `05ed84e4-2c3d-465d-b3d5-2edf69ce968a`，会话 `c2abe8ce-6cf4-42fd-bfa4-f4429c9aad77`。
- 运行 `succeeded`，错误码 `—`，completion `complete`，verdict `approve`。
- 任务 `eb921e89-ed59-4fb3-9da0-22d2777770a5`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) USD→CNY`、`C1 calc.reorder_review (ran)`。
- 汇率方向 USD→CNY。
- 任务记录 `approved_quantity=300`。
- 计算输出 `computed_quantity=396`，`decision_quantity=300`，来源 `approved`，数量差异 `24.24%`。
- 合同行采购金额 `294000.00 CNY`，批次 `4`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

结果状态：完整（按本次已声明口径）。

## 翻单终审报告（演示数据）

**翻单：** RO-2601｜SOFA-M3-GRY 三人位布艺沙发（灰）｜供应商 [演示供应商]
**状态：** 待终审（状态码 8）[E1]
**数据截至：** 2026-12-07 00:00 +08:00（演示数据）[E1] [E5]
**终审数量：** 300 件，来源为用户拟通过数量 [C1]

### 1. 终审建议与风险

| 项目 | 结果 |
|---|---|
| 终审结论 | approve（建议通过）[C1] |
| 判定为利润最低的平台 | Amazon [C1] |
| 风险项 | 无 [C1] |

- 毛利由中台核算提供 [E5]，计算步骤按 [C1] 输出。
- 低毛利或驳回的触发条件见 SOP [1]；本单两者均未触发 [C1]。

### 2. 数量对照

…
```

#### S2-new-1

- Run ID `ca4b2e23-eee0-4736-a526-3bb8db0409d3`，会话 `c2abe8ce-6cf4-42fd-bfa4-f4429c9aad77`。
- 运行 `succeeded`，错误码 `—`，completion `complete`，verdict `approve`。
- 任务 `eb921e89-ed59-4fb3-9da0-22d2777770a5`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) USD→CNY`、`C1 calc.reorder_review (ran)`。
- 汇率方向 USD→CNY。
- 任务记录 `approved_quantity=300`。
- 计算输出 `computed_quantity=396`，`decision_quantity=300`，来源 `approved`，数量差异 `24.24%`。
- 合同行采购金额 `294000.00 CNY`，批次 `4`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

结果状态：完整（按本次已声明口径）。

# 翻单终审报告（演示数据）

**状态**：已完成本轮的只读查询与受控计算；以下为终审建议，不执行审批、驳回或生成合同。
**数据截至**：2026-12-07 00:00:00（+08:00）。

## 一、终审建议

- **终审建议：approve（建议通过）** [C1]
- **判定平台：Amazon**（毛利最低平台）[C1]
- **风险项**：无 [C1]
- **说明**：毛利由中台核算提供 [E5]，计算口径为 Amazon 取包邮毛利、Wayfair 取自提毛利 [1]。

## 二、数量评估

| 项目 | 数值 | 来源 |
|---|---|---|
| 销售需求数量 | 450 | [E1] |
| 物控建议数量 | 400 | [E1] |
| 计算建议量 | 396 | [C1] |
…
```

#### S2b-1

- Run ID `6e9da0ca-12fb-4595-b62c-aac24bc9eb03`，会话 `c2abe8ce-6cf4-42fd-bfa4-f4429c9aad77`。
- 运行 `failed`，错误码 `plan_invalid`，completion `—`，verdict `—`。
- 任务 `—`，状态 `—`，verify.passed `—`，repairs `—`，removed_sentences `—`。
- missing_requirements —。
- 工具步骤 —。
- 汇率方向 本轮未调用汇率工具。

答案摘录

```text
—
```

#### S5-1

- Run ID `cea2e357-fd9f-4dc6-ad64-f8c300f933a3`，会话 `fb4bc880-3d4e-41dc-9c96-31d7139eb661`。
- 运行 `succeeded`，错误码 `—`，completion `complete`，verdict `manual_review`。
- 任务 `29f2ed0b-0a48-4974-af96-4b652e1b509e`，状态 `ended`，verify.passed `true`，repairs `0`，removed_sentences `0`。
- missing_requirements —。
- 工具步骤 `E1 demo-hub.pur_list_reorders (ran)`、`E2 demo-hub.wms_get_stock_turnover (ran)`、`E3 demo-hub.scm_get_replenish_params (ran)`、`E4 demo-hub.fac_get_quotes (ran)`、`E5 demo-hub.fin_get_reorder_accounting (ran)`、`E6 demo-hub.pur_get_contract_batches (ran)`、`B1 kb.search (ran)`、`E7 demo-hub.fin_get_fx_rate (ran) USD→CNY`、`C1 calc.reorder_review (invalid_arg) calculation_input_mismatch`、`C2 calc.reorder_review (ran)`。
- 汇率方向 USD→CNY。
- `C1` 绑定核对 `source_value_mismatch`，字段 `currency`，期望 `CNY`。
- 计算输出 `computed_quantity=325`，`decision_quantity=1200`，来源 `demand`，数量差异 `269.23%`。
- 合同行采购金额 `1212000.00 CNY`，批次 `2`。
- 风险 `quantity_variance_high`。

答案摘录

```text
当前能力仅提供终审建议，不执行审批、驳回或生成合同。

结果状态：完整（按本次已声明口径）。

## RO-2602 翻单终审报告（演示数据）

**数据截至：2026-12-07**

### 1. 终审建议

**结论：需人工判断（manual_review）。** 判定平台：Amazon [C2]。风险：数量差异过高（quantity_variance_high）[C2]。

毛利由中台核算提供，不是本工具计算 [E5]。

### 2. 数量与差异

| 项目 | 数值 | 来源 |
|---|---|---|
| 销售需求数量 | 1200 | [E1] |
| 物控建议数量 | 未提供（suggested_quantity 为空） | [E1] |
| 计算建议量 | 325 | [C2] |
| 终审数量 | 1200（来源：需求 demand） | [C2] |
…
```

## 2026-12-08 任务累计额度与重新评估

最终被测提交为 `39ce667`，包含 SOP 额度说明 `286f358`、任务耗尽提示 `c75e8e7` 和按改量输入区分规则检索操作 `39ce667`。本地 `api` 与 `worker` 通过 `docker compose up -d --force-recreate --wait api worker` 重建，均为 `healthy`。容器配置核对为 `SKILL_MAX_TOOL_CALLS=32`、`SKILL_MAX_MODEL_CALLS=96`、`SKILL_TOTAL_TIMEOUT_SECONDS=300`。根 `.env` 首尾 SHA-256 一致。真实评估使用 `deepseek-flash`、只读 `demo-hub` 和已有 SOP 知识库。能力目录与真实运行记录中的 Skill `content_sha256` 为 `1ee4aef837104a118eb593aadedb8284b045d9faf10ba1b583668516af858e88`。

### 耗尽出口

| 入口 | 处理 |
| --- | --- |
| `qa/service.py` 中识别到已结束翻单的改量回复 | 对已耗尽的三项累计额度返回 409，保留任务、运行账本和历史结果。 |
| `tasks.reserve_turn` | 在预留续接前检查剩余额度和拟计入的模型调用，返回带提示的 409。 |
| `semantic.prepare` | 在判为继续任务后拦截耗尽，向当前会话返回提示。 |
| `model_budget.reserve` 与 `graph.execute_skill` | 在下一次任务模型调用前拒绝派发，回传统一提示并保存已取得的结果。 |
| `operations.invoke` 与 `graph.act` | 在任务工具次数碰到上限时停止新的工具派发。额度提示随已保存的部分结果返回。独立操作的三次尝试上限和单轮限制沿用各自的提示。 |
| `graph.load_skill`、`graph.act` 与阶段执行边界 | 用任务已用时长加本次用时与任务上限比较。累计时间真正耗尽后停止并保存部分结果。单次运行超时与提前收尾沿用各自分支。 |

`task_budget_message` 按额度类型生成说明。翻单已选定 `RO-2601` 时，工具次数耗尽的提示为「本翻单任务的累计额度已用完（工具调用次数）。请重新发送『评估 RO-2601 翻单』，原任务和历史结果保留。」其他 Skill 使用「当前任务」及通用重新评估提示。聊天页通过 `request` 把响应体的 `message` 传给 `ApiError`，再经 `attachmentError` 显示在 `role=alert` 中。验证覆盖后端 409 响应及前端源码的透传链路。

### 受控验证

受控 HTTP 用例覆盖三种已耗尽任务的改量 409，以及改量中耗尽工具次数、耗尽累计时长、普通超时和通用 Skill 提示。已耗尽的任务收到 `skill_selection=default`、带当前翻单 `skill_id`、省略 `skill_turn` 的原始评估问题时，新任务写入测试当前的工具额度 24、模型额度 60、运行额度 190 秒。旧任务的 `runtime`、状态、版本、运行标识和历史响应均与重发前一致。默认请求若也省略 `skill_id`，当前服务对该完整原题没有自动选择翻单 Skill 的逻辑，聊天页清空选择时需重新选择翻单终审 Skill。

在 `backend/` 设置 `PYTHONPATH=.` 并使用 `F:/ai_2026/WeKnora-main-res/wenyuan/backend/.venv/Scripts/python.exe` 执行。两组结果对应 `39ce667`。

```text
python -m pytest tests/skill_runtime/test_reorder_review_flow.py tests/skill_runtime/test_reorder_review_bindings.py -q
54 passed in 265.35s (0:04:25)

python -m pytest tests/skill_runtime tests/api/test_capabilities.py -q
241 passed, 23 skipped in 879.52s (0:14:39)
```

`git diff --exit-code c65c160 -- contracts/openapi.json frontend` 退出码为 0。

### 真实服务用量

最终验收会话 `3daed5a9-04e7-4708-bfbc-8623e037317a`。选择 `RO-2601` 后，用只读数据库查询确认同一任务 `37031fca-855c-47dc-904b-a084714a4706` 的 `runtime.limits` 为 `tool_calls=32`、`active_seconds=300`、`model_rounds=8`，`runtime.model_call_limit=96`。表中均为每次运行结束后的累计用量。选单前置 run `012076a7-c29d-4f8f-9904-03dc18492f68` 返回待选单的中间状态，其用量已计入完整评估行。

| 步骤 | Run ID | 完成状态 | 决策数量与来源 | 工具次数 | 模型次数 | 活动秒数 |
| --- | --- | --- | --- | ---: | ---: | ---: |
| 选单后完整评估 | `e32c0acd-8dbf-4983-8d24-67553dacf39f` | `complete` | 400，`material_control` | 10 | 14 | 32.12 |
| 改量 300 | `685e9653-b33f-4f8c-8804-b6836c566d59` | `complete` | 300，`approved` | 13 | 26 | 61.83 |
| 改量 350 | `f086c9ab-ec12-4e92-b75d-8f0f06a221b7` | `complete` | 350，`approved` | 15 | 37 | 88.11 |
| 改量 320 | `9572f386-375d-4e7d-9f14-492949a790cc` | `complete` | 320，`approved` | 17 | 48 | 115.92 |

按此次三轮均值，每次改量新增约 2.33 次工具调用、11.33 次模型调用和 27.93 秒。按三项剩余额度分别除以对应均值并向下取整，完整评估后预计可再改量约 **7 次**，完成表中三次改量后预计还可改量约 **4 次**。两处估算均由模型调用额度决定，实际用量会随模型调用和答案核对次数变化。

首次验证使用 `c75e8e7`。第三次改量 `01ba3528-2760-4f20-8c1c-88e36020fc70` 返回 `partial`，累计额度用到 15 次工具、42 次模型调用和 130.66 秒。`kb.search` 的操作键当时只包含翻单关键词，跨选单和改量共享单操作三次尝试上限。新增 `approved_quantity` 依赖后，不同数量分别取得业务规则来源。单操作三次限制和任务累计账本仍各自执行。复验沿用旧任务时，旧任务读取创建时的 Skill 快照，仍观察到该限制。随后使用新建任务和新 Skill 包复验。

新包前两组复验分别在 350 件及 300 件出现 `partial`，对应 `3198596b-fae8-4544-ad4c-3757851ae869`、`24e4fdae-d6b5-4e5a-a86a-b532fbc71207`。两个 run 都取得正确计算和规则来源，答案核对分别删除 5 行和 1 行。第三组连续三次均为 `complete`。真实服务验证期间未人工触发任务级额度耗尽。
