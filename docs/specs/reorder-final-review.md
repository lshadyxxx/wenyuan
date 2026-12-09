# 翻单终审评估 Skill 与演示中台 MCP

设计稿 · 2026-12-06 · 状态：待实施

## 背景与范围

问源面向跨境电商公司。公司中台由销售、采购、工厂、仓库、核算等 Spring 微服务组成。翻单终审流程为：销售提出需求，物控给出建议数量，采购分配工厂并报价，核算按平台算出毛利，最后由终审人决定通过、驳回或结束。

本期新增三项内容：

1. 只读演示服务 `examples/demo-hub-mcp`，服务 ID 为 `demo-hub`，按子系统模拟中台查询接口。
2. Skill 包 `skills/reorder-final-review`，即翻单终审评估。
3. 内置计算器 `calc.reorder_review`，以及配套的来源绑定、完成判定和答案核对。

Skill 只给出终审建议。审批、驳回、结束翻单、生成合同等写操作均不在范围内。

前端不改，新 Skill 沿用通用聊天和能力中心。真实模型批量验收（`validate_skill_flows.py`）不在本期范围。

### 规则来源

演示规则分两类，SOP 文档中统一标注为演示规则。

| 规则 | 来源 |
|---|---|
| 状态码、终审数量默认取 `suggestedQuantity ?? quantity`、补货时效 = 下单 + 提货 + 安全天数、在库周转 < 补货时效判为待补货、Temu/Wayfair 用自提毛利、毛利为负或售价低于采购价报风险、以利润最低平台判定、批次号 = 最大批次 + 1（无则 2）、交期 = 当日 + 交货天数、单箱立方 = 长×宽×高 ÷ 1,000,000、采购金额截断到分 | 中台现有代码 |
| 计算建议量公式、日均销量取 7 天与 30 天的较大值、数量差异阈值 30%、低毛利阈值 10%、三档结论 | 本期自定的演示规则 |

中台的毛利核算公式在另一个服务里，本地仓库中没有。所以毛利、售后占比、广告占比由 ERP 直接返回，计算器只做判定，不重算毛利。

## 演示中台 MCP：`demo-hub`

### 实现方式

实现方式与 `examples/demo-erp-mcp` 相同：

- 官方 MCP SDK，服务对象为 `MCPServer`，使用 streamable HTTP，开启 `json_response` 和 `stateless_http`。
- 数据为内存 SQLite，由 `seed.sql` 初始化，并设置 `PRAGMA query_only=ON`。
- 每个工具都标注 `ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)`。
- 返回结构沿用 `pack()`：`{records:[{record_type, record_id, ...}], as_of, truncated:false, data_label:'demo'}`。

### 运行配置

| 项 | 值 |
|---|---|
| 端口 | 8766，可用 `DEMO_HUB_PORT` 改 |
| 路径 | `/mcp` |
| 令牌 | `DEMO_HUB_TOKEN` 非空时校验 Bearer |
| 基准日期 | `DEMO_HUB_BASE_DATE` 可固定基准日 |

数据全部虚构。不出现中台公司名、内网地址或真实 SKU。

### 工具清单

工具名前缀对应模拟的子系统：`pur` 采购，`wms` 仓库，`scm` 供应链计划，`fac` 工厂，`fin` 核算。

| 工具 | 参数 | record_type / record_id | 主要字段 |
|---|---|---|---|
| `pur_list_reorders` | `keyword`：翻单号、SKU 或型号，模糊匹配，最多 20 条 | `reorder` / `reorder_id` | reorder_id, marque, sku, name, platforms（逗号分隔）, state, state_label, quantity, suggested_quantity（可为 null）, supplier_id, supplier_name, sales_reason, control_remark |
| `wms_get_stock_turnover` | `sku` | `stock_turnover` / `sku` | sku, stock, in_transit, undelivered, avg_sale_7d, avg_sale_30d |
| `scm_get_replenish_params` | `sku` | `replenish_params` / `sku` | sku, order_days, pickup_days, safety_days, target_coverage_days |
| `fac_get_quotes` | `reorder_id` | `reorder_quote` / `reorder_id` | reorder_id, supplier_id, supplier_name, unit_price, currency, delivery_days, moq, box_quantity, box_length_cm, box_width_cm, box_height_cm, quote_state |
| `fin_get_reorder_accounting` | `reorder_id` | `reorder_accounting` / `reorder_id:platform` | reorder_id, platform, estimation_price, currency, gross_profit_delivered, gross_profit_pickup, refund_ratio, ad_ratio |
| `fin_get_fx_rate` | `from_currency`、`to_currency` | `fx_rate` / `from_currency` | from_currency, to_currency, fx_rate |
| `pur_get_contract_batches` | `sku` | `contract_batches` / `sku` | sku, batch_numbers（整数数组，可为空）, contract_count |

字段类型约定：

- 金额和比率用字符串，例如 `"980.00"`、`"12.4"`。
- 数量、天数、批次号用整数。

`pur_get_contract_batches` 对任何 SKU 都返回且只返回一条记录，没有历史合同时 `batch_numbers` 为 `[]`。这样完成判定中的“必需工具有记录”不会被误判。

翻单状态码沿用中台：

| 码 | 含义 |
|---|---|
| 0 | 待报价 |
| 1、7 | 报价审核 |
| 2 | 报价驳回 |
| 3 | 翻单成功 |
| 4 | 翻单失败 |
| 5 | 物控审批 |
| 6 | 核算驳回 |
| 8 | 待终审 |

`state_label` 返回中文含义。

### 种子数据

以下数据同时作为测试的黄金值。日期均为相对值，以基准日计算。

| 翻单 | 型号 / SKU | 状态 | 需求 | 物控建议 | 工厂 | 平台 | 用途 |
|---|---|---|---|---|---|---|---|
| RO-2601 | SOFA-M3 / SOFA-M3-GRY 三人位布艺沙发（灰） | 8 | 450 | 400 | F101 演示家具一厂 | Amazon,Wayfair | 完整，建议通过 |
| RO-2602 | SOFA-M3 / SOFA-M3-BEI 三人位布艺沙发（米） | 8 | 1200 | null | F101 | Amazon | 数量差异大，需人工判断 |
| RO-2603 | STOOL-F2 / STOOL-F2-WHT 折叠收纳凳 | 8 | 800 | 480 | F203 演示五金二厂 | Amazon,Temu | Temu 毛利为负，建议驳回 |
| RO-2604 | SHELF-B5 / SHELF-B5-OAK 五层置物架 | 8 | 200 | 160 | F305 演示木业三厂 | Amazon | 完整，建议通过 |
| RO-2605 | DESK-L1 / DESK-L1-BLK 升降书桌 | 8 | 300 | 260 | F101 | Amazon | 无报价，部分结果 |
| RO-2606 | SOFA-M3 / SOFA-M3-GRY | 3 翻单成功 | 300 | 300 | F101 | Amazon,Wayfair | 历史单，不可终审 |

库存、计划参数和批次：

| SKU | 在库 | 在途 | 未交 | 7 天日均 | 30 天日均 | 下单 | 提货 | 安全 | 目标覆盖 | 历史批次 |
|---|---|---|---|---|---|---|---|---|---|---|
| SOFA-M3-GRY | 320 | 400 | 0 | 12.4 | 10.8 | 35 | 7 | 14 | 90 | [2,3] |
| SOFA-M3-BEI | 150 | 0 | 200 | 6.0 | 7.5 | 35 | 7 | 14 | 90 | [] |
| STOOL-F2-WHT | 200 | 0 | 0 | 9.0 | 8.2 | 30 | 7 | 10 | 75 | [2] |
| SHELF-B5-OAK | 90 | 60 | 0 | 3.2 | 4.0 | 30 | 7 | 10 | 75 | [2,3,4] |
| DESK-L1-BLK | 40 | 0 | 0 | 2.1 | 2.5 | 30 | 7 | 10 | 75 | [] |

报价。币种均为 CNY，`quote_state` 均为 `submitted`。RO-2605 没有报价。

| 翻单 | 单价 | 交期天数 | 起订量 | 每箱件数 | 箱长×宽×高 cm |
|---|---|---|---|---|---|
| RO-2601 | 980.00 | 30 | 50 | 1 | 210×90×75 |
| RO-2602 | 1010.00 | 30 | 50 | 1 | 210×90×75 |
| RO-2603 | 118.00 | 25 | 200 | 4 | 60×55×45 |
| RO-2604 | 365.00 | 28 | 100 | 1 | 120×60×12 |

核算。币种均为 USD。

| 翻单 | 平台 | 预估售价 | 包邮毛利 | 自提毛利 | 售后占比 | 广告占比 |
|---|---|---|---|---|---|---|
| RO-2601 | Amazon | 459.99 | 62.30 | 88.10 | 0.031 | 0.082 |
| RO-2601 | Wayfair | 429.00 | 40.10 | 71.50 | 0.024 | 0.050 |
| RO-2602 | Amazon | 469.99 | 58.00 | 80.40 | 0.031 | 0.082 |
| RO-2603 | Amazon | 79.99 | 6.20 | 9.40 | 0.045 | 0.110 |
| RO-2603 | Temu | 15.99 | -9.30 | -1.85 | 0.060 | 0.000 |
| RO-2604 | Amazon | 149.99 | 21.60 | 30.20 | 0.028 | 0.075 |
| RO-2605 | Amazon | 299.99 | 45.00 | 60.00 | 0.030 | 0.080 |

汇率只有一条：USD→CNY `7.20`。

## Skill：`reorder-final-review`

### 包结构

包结构与 `skills/supplier-quote-compare` 相同：

- `SKILL.md`
- `wenyuan.yaml`
- `references/{sop,glossary,clarification,recovery}.md`
- `assets/report-template.md`
- `schemas/result.schema.json`
- `evals/conversations.yaml`

### 输入

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `reorder_keyword` | string，minLength 1 | 是 | 翻单号、SKU 或型号 |
| `approved_quantity` | integer，minimum 1 | 否 | 用户拟通过数量；缺省按物控建议或需求数量 |

`input_dependencies: {reorder_keyword: [approved_quantity]}`：更换翻单后清除拟通过数量。

### 清单要点

```yaml
display_name: 翻单终审评估
domain: supply_chain
tools: [demo-hub.pur_list_reorders, demo-hub.wms_get_stock_turnover, demo-hub.scm_get_replenish_params,
  demo-hub.fac_get_quotes, demo-hub.fin_get_reorder_accounting, demo-hub.fin_get_fx_rate,
  demo-hub.pur_get_contract_batches]
builtins: [calc.reorder_review]
knowledge: true
manifest_version: 2
```

其余配置与现有 Skill 保持一致：

- `stages` 依次为 inputs、act、compose、verify，`act` 允许上述 7 个工具、`kb.search` 和 `calc.reorder_review`。
- `completion.required_tools` 为全部 7 个 ERP 工具加 `calc.reorder_review`。
- `knowledge_required: true`，`source_binding: strict-v1`。
- `operation_dependencies` 中 ERP 工具和 `kb.search` 依赖 `[reorder_keyword]`，计算器依赖 `[reorder_keyword, approved_quantity]`。

### 执行步骤（写入 `references/sop.md`）

1. 用 `reorder_keyword` 调用 `pur_list_reorders`，只保留 `state=8` 的记录。
   - 没有待终审记录：说明原因并结束。命中的非待终审记录列出状态。
   - 多条待终审记录：单独调用 `user__request` 发起 select。候选 id 用 `reorder_id`，source_ref 用该工具步骤编号。
   - 只有一条：直接继续。
2. 按选定翻单的 SKU 查询库存周转、补货参数和合同批次，按 `reorder_id` 查询报价和核算。
3. 以 `fin_get_reorder_accounting` 返回的 `currency`（平台售价币种）为 `from_currency`，以 `fac_get_quotes` 返回的 `currency`（工厂报价币种）为 `to_currency`。演示数据为 USD→CNY。该方向无汇率时列为缺口，禁止自行取倒数。
4. 检索翻单终审 SOP，取得数量差异阈值和低毛利阈值。
5. 把原始字段原样交给 `calc.reorder_review`。`approved_quantity` 仅在用户给出时传入。
   - 缺报价、缺核算或缺规则时不调用计算器，交付已核实部分并列出缺口。
6. 输出终审建议、风险、数量对比、各平台毛利、周转与补货判断和合同行预览，附 K/E/C 来源和数据截至时间。
   - 结论为需人工判断且差异来自数量时，提示用户可以回复拟通过数量重新评估。

连续任务的规则：

- 用户改拟通过数量：沿用当前翻单，重新计算。
- 用户更换翻单关键词：清除拟通过数量，重新取数。

### 任务额度

同一个翻单任务的选单、完整评估和每次改量共用以下累计额度。上限在任务创建时写入 `runtime.limits` 和 `runtime.model_call_limit`，之后修改根 `.env` 只对新任务生效。

| 额度 | 配置项 | 本机取值 | 默认值 | 一次改量约消耗 |
|---|---|---:|---:|---|
| 外部工具实际调用 | `SKILL_MAX_TOOL_CALLS` | 32 | 16 | 2（参数不变的 demo-hub 查询复用回执，不计次；`kb.search` 和计算器计次） |
| 模型调用 | `SKILL_MAX_MODEL_CALLS` | 96 | 48 | 约 8 |
| 运行时长（秒） | `SKILL_TOTAL_TIMEOUT_SECONDS` | 300 | 120 | 约 20 |

`SKILL_MAX_STEPS`（默认 8）是单次评估内的工具轮数，已结束的翻单任务重新评估时从 0 开始计。

按本机取值，一个任务在选单和完整评估之后大约还能改量 9 次。任何一项累计额度用完后，该任务不再续接，回复中必须说明「本翻单任务的累计额度已用完」，并提示用户重新发起评估（例如再次发送「评估 SOFA-M3 翻单」）。重新发起会新建任务，额度重新计算，原任务和历史结果保留。

### SOP 知识库文档

文档为 `test-data/skill-flows/reorder-review-sop.md`。来源绑定依赖其中两句的原文，必须逐字保留：

- `数量差异阈值为 30%。`
- `毛利率低于 10% 时提示低毛利`

全文不得出现“假设”“示例值”“仅供参考”“不再适用”等词，否则来源绑定会忽略这份文档。全文内容见执行计划任务 3。

## 计算器：`calc.reorder_review`（formula_version `reorder-review-v1`）

### 输入

`as_of_date` 由应用注入，不暴露给模型，处理方式与 `calc.quote_compare` 相同。

| 分组 | 字段 |
|---|---|
| 翻单 | `reorder_id` str；`demand_quantity` int≥1；`suggested_quantity` int≥1 或 null；`approved_quantity` int≥1，可省略 |
| 库存 | `stock`、`in_transit`、`undelivered` int≥0；`avg_sale_7d`、`avg_sale_30d` 非负数值 |
| 计划 | `order_days`、`pickup_days`、`safety_days` int≥0；`target_coverage_days` int≥1 |
| 报价 | `supplier_id` str；`unit_price` 正数；`currency` str；`delivery_days` int≥0；`moq`、`box_quantity` int≥1；`box_length_cm`、`box_width_cm`、`box_height_cm` 正数 |
| 汇率 | `fx_rate` 正数，含义为 1 单位核算币种折合多少报价币种 |
| 核算 | `accounting` 数组，1~10 条，平台不重复、币种一致；每条含 platform、estimation_price、currency、gross_profit_delivered、gross_profit_pickup、refund_ratio、ad_ratio |
| 合同 | `existing_batches` 整数数组，可为空 |
| 规则 | `variance_threshold`、`low_margin_rate`，取值 0~1，例如 `"0.3"`、`"0.1"` |

### 公式

数值计算用 `Decimal`，精度 28。舍入规则：

- 未特别说明：保留 2 位，HALF_UP。
- 采购金额：截断到分（ROUND_DOWN），与中台一致。
- 立方：截断保留 6 位。

计算步骤：

1. **日均销量**：`daily_sales = max(avg_sale_7d, avg_sale_30d)`。`daily_sales_basis` 取 `7d` 或 `30d`，相等时取 `7d`。两者都为 0 时报错 `no_sales`，字段为 `daily_sales`。
2. **周转**：
   - `stock_turnover_days = stock / daily_sales`
   - `overall_turnover_days = (stock + in_transit + undelivered) / daily_sales`
3. **补货判断**：
   - `replenish_lead_days = order_days + pickup_days + safety_days`
   - `diff = stock / daily_sales − replenish_lead_days`，用未舍入值。diff < 0 时 `replenish_status = needs_replenishment`，否则为 `normal`。
   - `replenish_gap_days = ceil(|diff|)`
4. **计算建议量**：`need = target_coverage_days × daily_sales − (stock + in_transit + undelivered)`。
   - `need ≤ 0` 时 `computed_quantity = 0`。
   - 否则先向上取整，再向上取整到 `box_quantity` 的倍数。结果小于 `moq` 时，取不小于 `moq` 的最小整箱数。
5. **终审数量**：`decision_quantity = approved_quantity ?? suggested_quantity ?? demand_quantity`。`decision_quantity_source` 对应 `approved`、`material_control` 或 `demand`。
6. **数量差异**：`quantity_variance_pct = |decision − computed| / computed × 100`。computed 为 0 时输出 null，并加警告 `computed_quantity_zero`。
7. **采购价换算**：`purchase_price_site = unit_price / fx_rate`。
8. **各平台**，输出到 `platforms[]`：
   - `basis`：Temu、Wayfair 取 `pickup`，其他取 `delivered`。
   - `gross_profit`：按 basis 取对应毛利。
   - `margin_pct = gross_profit / estimation_price × 100`
   - `below_purchase`：`estimation_price < purchase_price_site`，用舍入后的值比较。
   - 其余字段原样带出。
9. **判定平台**：`lowest_profit_platform` 取 gross_profit 最小的平台，并列时取输入顺序靠前者。
10. **风险** `risks[]`，每项为 `{code, platform?}`。只有判定平台参与利润类风险：

    | code | 条件 | 档位 |
    |---|---|---|
    | `negative_profit` | 判定平台 gross_profit < 0 | 驳回 |
    | `price_below_purchase` | 判定平台 below_purchase | 驳回 |
    | `low_margin` | 判定平台 0 ≤ margin_pct < low_margin_rate×100 | 人工 |
    | `quantity_variance_high` | quantity_variance_pct > variance_threshold×100 | 人工 |
    | `replenishment_not_needed` | replenish_status = normal | 人工 |
    | `below_moq` | decision_quantity < moq | 人工 |

11. **结论** `verdict`：有驳回档风险时为 `reject`；否则有人工档风险时为 `manual_review`；都没有时为 `approve`。
12. **合同行** `contract_line`：
    - `quantity = decision_quantity`
    - `boxes = ceil(decision / box_quantity)`
    - `unit_cube_m3 = L×W×H / 1,000,000`，截断 6 位
    - `total_cube_m3 = unit_cube_m3 × boxes`，截断 6 位
    - `purchase_amount = unit_price × decision`，截断到分
    - `currency`
    - `delivery_date = as_of_date + delivery_days`
    - `batch_no = max(existing_batches) + 1`，数组为空时为 2
    - decision 不是箱规整数倍时加警告 `quantity_not_box_multiple`。

返回结构：`{formula_version, inputs, outputs, units, excluded, warnings}`。

- `units`：天数字段为 `day`，比例字段为 `%`，`purchase_price_site` 和平台金额为核算币种，`purchase_amount` 为报价币种。
- `excluded`：`['gross_profit_formula']`，毛利由中台核算提供，计算器不重算。

### 黄金值

`as_of_date = 2026-12-07`，规则取 `0.3` 和 `0.1`。

| 字段 | RO-2601 | RO-2602 | RO-2603 | RO-2604 |
|---|---|---|---|---|
| daily_sales / basis | 12.4 / 7d | 7.5 / 30d | 9.0 / 7d | 4.0 / 30d |
| stock_turnover_days | 25.81 | 20.00 | 22.22 | 22.50 |
| overall_turnover_days | 58.06 | 46.67 | 22.22 | 37.50 |
| replenish_lead_days | 56 | 56 | 47 | 47 |
| replenish_status / gap | needs / 31 | needs / 36 | needs / 25 | needs / 25 |
| computed_quantity | 396 | 325 | 476 | 150 |
| decision_quantity / source | 400 / material_control | 1200 / demand | 480 / material_control | 160 / material_control |
| quantity_variance_pct | 1.01 | 269.23 | 0.84 | 6.67 |
| purchase_price_site | 136.11 | 140.28 | 16.39 | 50.69 |
| 平台 margin_pct | Amazon 13.54；Wayfair(pickup) 16.67 | Amazon 12.34 | Amazon 7.75；Temu(pickup) -11.57 | Amazon 14.40 |
| lowest_profit_platform | Amazon | Amazon | Temu | Amazon |
| risks | 无 | quantity_variance_high | negative_profit、price_below_purchase（Temu） | 无 |
| verdict | approve | manual_review | reject | approve |
| boxes / unit_cube / total_cube | 400 / 1.417500 / 567.000000 | 1200 / 1.417500 / 1701.000000 | 120 / 0.148500 / 17.820000 | 160 / 0.086400 / 13.824000 |
| purchase_amount CNY | 392000.00 | 1212000.00 | 56640.00 | 58400.00 |
| delivery_date | 2027-01-06 | 2027-01-06 | 2027-01-01 | 2027-01-04 |
| batch_no | 4 | 2 | 3 | 5 |

RO-2603 的 Amazon 毛利率 7.75% 低于 10%，但 Amazon 不是判定平台，所以不进入 risks。平台行照常展示这项数据。

## 平台侧改动

| 位置 | 改动 |
|---|---|
| `skill_runtime/calculators.py` | 新增 `reorder_review` 并注册 |
| `capabilities/sources.py` | 新增内置工具 Schema，设 `additionalProperties:false` |
| `capabilities/registry.py:203`、`skill_runtime/graph.py:344,469` | `as_of_date` 的注入和隐藏推广到 `calc.reorder_review`，用一个集合常量统一管理 |
| `skill_runtime/calculation_inputs.py` | `approved_quantity` 与用户输入一致性检查 |
| `skill_runtime/source_bindings.py` | 新增 reorder 分支（下节） |
| `skill_runtime/completion.py` | 新增 `reorder-final-review` 完成条件（下节） |
| `skill_runtime/verify.py` | 新增结论与关键数量的标签核对（下节） |
| `skill_runtime/graph.py` | 撰写提示补充一行翻单口径；verify 通过后加只读声明前缀 |
| `skill_runtime/routing.py` | 解释旧结果时补充 `reorder-review-v1` 的公式说明 |
| `qa/service.py` | 改量回复续接本会话最近一次已结束的翻单任务 |
| `compose.yaml`、`.env.example`、示例 README | 新增 `demo-hub` 服务及接入说明 |

### 来源绑定（strict-v1）

在 `validate()` 中新增独立函数分支。复用 `same`、`bind` 的语义，但不触发站点范围确认，`scope_confirmation` 保持为空。

每个参数的绑定规则：

- **翻单**：按 `args.reorder_id` 在 `pur_list_reorders` 记录中定位。`demand_quantity←quantity`，`suggested_quantity←suggested_quantity`，null 与 null 视为一致。记录中的 sku 是后续 SKU 字段的匹配键。
- **拟通过数量**：用户输入中有 `approved_quantity` 时，参数必须等于该值；没有时，参数必须缺省或为 null。
- **库存**：取 `wms_get_stock_turnover` 中 sku 匹配的记录，5 个字段逐一绑定。
- **计划**：取 `scm_get_replenish_params` 中 sku 匹配的记录，4 个字段逐一绑定。
- **报价**：取 `fac_get_quotes` 中 reorder_id 匹配的记录，10 个字段逐一绑定。另外 supplier_id 必须等于翻单记录的 supplier_id，不一致时报 `supplier_mismatch`。
- **汇率**：from 为核算币种，to 为报价币种。
- **核算**：参数数组与 `fin_get_reorder_accounting` 中该 reorder_id 的全部记录逐条完全一致，顺序无关。多一条、少一条或改值都报 `source_value_mismatch`。
- **合同批次**：`existing_batches` 等于 sku 匹配记录的 `batch_numbers`。
- **规则**：从 KB 原文按正则提取。文中含排除词的文档跳过。没有候选时报 `source_missing`，候选值不一致时报 `source_conflict`。
  - `variance_threshold`：`数量差异阈值为\s*(\d+(?:\.\d+)?)\s*%`，值 ÷100
  - `low_margin_rate`：`毛利率低于\s*(\d+(?:\.\d+)?)\s*%\s*时提示低毛利`，值 ÷100

### 完成条件（`completion.py`）

通用检查之外，`reorder-final-review` 再加以下 3 条，任一不满足即为 partial：

- 计算所用翻单的记录 `state` 必须为 8，否则记 `翻单不在待终审状态：<id>`。
- 翻单记录 `platforms` 中的每个平台都要出现在计算的 `accounting` 中，否则记 `缺少平台核算：<platform>`。
- 计算输出中 `outputs.verdict` 必须存在。

### 答案核对（`verify.py`）

翻单答案除通用数字成员核对外，还要检查仅由计算器产出的字段和结论。有成功的 `calc.reorder_review` 步骤时，按计算结果核对。没有成功步骤时，直接陈述这些字段的具体数字或使用肯定的结论标签，报 `calculation_missing`，进入现有的修复和删句流程。

- **结论一致性**：肯定的“建议通过”“建议驳回”“需人工判断”分别对应 `approve`、`reject`、`manual_review`，不一致时报 `verdict_mismatch`。`manual_review` 下的否定结论须在同一行配有肯定的“需人工判断”。“不需人工判断”本身报 `verdict_mismatch`。
- **标签数字**：标签后紧跟的数值必须等于对应输出，比较到 0.01，不一致时报 `bound_amount_mismatch`。

  | 标签 | 输出字段 |
  |---|---|
  | `计算建议量` | `computed_quantity` |
  | `终审数量` | `decision_quantity` |
  | `采购金额` | `contract_line.purchase_amount` |
  | `在库周转` | `stock_turnover_days` |
  | `补货时效` | `replenish_lead_days` |
  | `数量差异` | `quantity_variance_pct` |
  | `合同行批次`、`本次批次`、`批次应为`、`新批次`、`批次号`等 | `contract_line.batch_no`，按整数值比较 |

  销售需求、物控建议、库存和日均销量、下单／提货／安全天数及已有合同批次列表可引用对应工具原始结果。`补货时效`是三项天数之和，`在库周转`由库存及加权日均销量计算。采购金额、计算建议量、终审数量、数量差异和新批次均取自计算器输出。

## 验收标准

1. 后端单测覆盖以下内容，全部通过：
   - 计算器黄金值和边界；
   - 来源绑定的伪造、缺失和冲突；
   - 完成条件；
   - 答案核对；
   - MCP 服务的协议与只读标注；
   - Skill 包加载；
   - 受控端到端的完整、部分、选择后完整、改数量重算、连接失败五类场景。
2. 现有 `tests/skill_runtime` 和 `tests/api/test_capabilities.py` 全部通过。基线为 171 passed、23 skipped，新增用例后数量上升。
3. `contracts/openapi.json` 无变化。
4. 验收人在本机 Docker 中启动 `demo-hub`，完成接入，跑真实对话：SOFA-M3 选择后完整、STOOL-F2 驳回、DESK-L1 部分结果。记录中区分受控测试和真实服务观察。

## 已知限制

- 毛利不重算。毛利口径以 ERP 返回为准。
- 只评估单张翻单，不做型号级批量终审。
- 没有处理多箱规报价。中台的报价支持多箱规，本期每张报价只有一种箱规。
- 改量次数受任务累计额度限制（见「任务额度」）。额度不足时不会自动新建任务，由用户重新发起评估。
- 未选 Skill 时的“请选中「翻单终审评估」”提示将由通用的 Skill 建议替代，见 [未选 Skill 时的 Skill 建议](skill-suggestion.md)。
