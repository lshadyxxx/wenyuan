# 问源文档中心

[项目首页](../README.md) · [工作台图集](product/overview.md) · [系统架构](architecture/overview.md) · [工程实践](engineering/decisions.md) · [本地部署](docker-environment.md)

![问源知识与业务工作台，新对话页使用合成示例](assets/brand/banner.png)

## 从一个业务问题开始

| 你想验证什么？ | 案例 | 核对依据 |
| --- | --- | --- |
| 查到的费率来自哪一版原文？ | [知识库问答](../README.md#知识库问答) | [费率原文](../test-data/skill-flows/demomart-fees.md) · [引用快照测试](../backend/tests/api/test_citation_evidence.py) |
| 19.99 美元售价如何算出 7.09 美元利润？ | [新品利润核算](showcases/profit-analysis.md) | [定价规则](../test-data/skill-flows/pricing-sop.md) · [核算流程](../skills/new-product-profit/references/sop.md) |
| 报价最低的供应商为什么需要续签？ | [询报价比价](showcases/supplier-comparison.md) | [采购规则](../test-data/skill-flows/procurement-sop.md) · [比价流程](../skills/supplier-quote-compare/references/sop.md) |
| 补货计算量和终审数量为何不同？ | [翻单终审](showcases/reorder-review.md) | [终审规则](../test-data/skill-flows/reorder-review-sop.md) · [终审流程](../skills/reorder-final-review/references/sop.md) |

## 试用与开发

1. **先看交互**：[五个模块与移动端图集](product/overview.md)。图集使用隔离接口，真实部署需要模型与存储服务。
2. **先跑问答**：[本地启动](../README.md#本地启动) → [模型与端口](docker-environment.md) → [可导入样本](../test-data/README.md)。已有数据与空库试用是两条路径，请勿把恢复步骤当成初始化必选项。
3. **再跑技能**：[只读 ERP（利润、采购）](../examples/demo-erp-mcp/README.md) 与 [只读中台（翻单）](../examples/demo-hub-mcp/README.md) 分开配置。技能定义、依赖、知识库绑定与账号授权缺一不可。
4. **本地开发**：[前端](../frontend/README.md) · [后端与接口契约](../backend/README.md) · [协作规范](../AGENTS.md) · [领域术语](../CONTEXT.md)。

## 技术深读

| 主题 | 先读什么 | 原始设计与历史证据 |
| --- | --- | --- |
| 检索与引用 | [入库、检索和修订](architecture/overview.md) | [任务分流设计](specs/cross-border-qa-task-routing.md) · [分流用例](specs/cross-border-qa-routing-cases.md) |
| 问答入口 | [工作台图集](product/overview.md) | [资料菜单](specs/chat-composer-plus-menu.md) · [技能推荐](specs/skill-suggestion.md) · [推荐验证](validation/skill-suggestion/README.md) |
| 工具与业务执行 | [技能时序](architecture/overview.md) | [工具管理](specs/mcp-skill-management.md) · [翻单规格](specs/reorder-final-review.md) · [翻单验证](validation/reorder-final-review/README.md) |
| 上下文预算 | [工程取舍](engineering/decisions.md) | [分词计数设计](specs/deepseek-tokenizer-budget.md) · [计数验证](validation/tokenizer-budget/README.md) |
| 观测与额度 | [调用明细图](assets/screenshots/calls.png) | [追踪](specs/agent-tracing.md) · [遥测设计](specs/telemetry-design.md) · [额度](specs/usage-quota.md) · [数据库决策](adr/0001-usage-quota-in-database.md) · [历史验证](validation/telemetry/README.md) |

## 如何判断一项能力是否已验证

本次展示的版本、测试命令、图像来源与未覆盖项见[展示验证记录](validation/repository-showcase/README.md)。[设计规范](specs/)说明预期，[实施计划](plans/)记录阶段安排，[历史验证](validation/)只对应各自列出的版本与环境。计划中的功能不等于公开版本已交付。第三方组件与素材遵循[相关许可](../THIRD_PARTY_NOTICES.md)。

历史分流设计与用例引用的部分早期规格、基线报告未随公开版本分发。要核对当前行为，可直接查阅[分流代码](../backend/app/modules/qa/planning.py)和[分流测试说明](../backend/tests/qa_routing/README.md)。
