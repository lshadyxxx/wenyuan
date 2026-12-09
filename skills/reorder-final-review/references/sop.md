# 翻单终审评估流程

1. 用 `reorder_keyword` 调用 `pur_list_reorders`，只保留 `state=8` 的记录。没有待终审记录时，列出命中的非待终审记录及状态，说明原因并结束。多条待终审记录时，单独调用 `user__request` 发起 `select`，将 `field` 设为 `reorder_keyword`，候选 `id` 用 `reorder_id`，`source_ref` 用该工具步骤编号。`question` 只写一句话说明命中几条待终审翻单、请用户选择，候选的 SKU、品名和数量由界面展示，不在 `question` 里重复。只有一条时直接继续。面向用户的文字用 `state_label` 中的中文状态（如「待终审」），不写 `state` 编码或字段名。
2. 按选定翻单的 SKU 查询库存周转、补货参数和合同批次，按 `reorder_id` 查询报价和核算。
3. 调用 `fin_get_fx_rate`。`from_currency` 取 `fin_get_reorder_accounting.records[].currency`（平台售价币种），`to_currency` 取 `fac_get_quotes.records[].currency`（工厂报价币种）。演示数据为 USD→CNY，即 `from_currency="USD"`、`to_currency="CNY"`。查不到该方向的汇率时直接列为缺口，禁止自行取倒数。
4. 检索翻单终审 SOP，取得数量差异阈值和低毛利阈值。
5. 将原始字段交给 `calc.reorder_review`。顶层 `currency` 是工厂报价币种（`fac_get_quotes.records[].currency`，演示数据为 CNY），不是 `accounting[].currency` 的平台售价币种；`fx_rate` 原样传入第 3 步返回的 `fx_rate`。仅在用户给出 `approved_quantity` 时传入该值，日期由平台注入。缺报价、缺核算或缺规则时，直接交付已核实部分并列出缺口。
6. 输出终审建议、风险、数量对比、各平台毛利、周转与补货判断和合同行预览，附 K/E/C 来源与数据截至时间。标注演示数据。数量差异导致需人工判断时，提示用户可回复拟通过数量重新评估。

## 连续任务

- 更改拟通过数量时，沿用当前选定的翻单并重新计算。
- 更改翻单关键词时，清除原拟通过数量并重新取数。
- 改量与选单、完整评估共用任务累计额度。平台提示额度已用完时，说明原因并请用户重新发起评估，不要继续调用工具。
