# 八个可以从测试追到代码的问题

[问源](../../README.md) / [文档中心](../README.md) / 工程实践　·　[系统架构](../architecture/overview.md) · [测试命令与结果](../validation/repository-showcase/README.md)

以下用一条知识和一笔任务解释系统的保证范围。代码链接指向文件，函数名与测试名用于快速定位。文中的 A、B 组对应本次定向验证，未覆盖的外部服务不算作通过。

## 1. 向量写入成功，检索失败怎么办？

文档分块可能已修订，旧版仍在回答问题。直接在写入后切换指针，会让用户过早看到无法被召回的修订。

[Milvus 适配器](../../backend/app/integrations/milvus.py)的 `verify` 先按标识读取，检查内容及向量，再在限定范围内分别做向量、关键词检索。[索引执行器](../../backend/app/modules/indexing/runner.py)重新检查任务和修订后，才更新 `active_revision_id` 与 `active_index_id`。这多花了检索和校验时间，也意味着失败后存储里可能已有尚未启用的记录。

**验证**：B 组 [test_indexing.py](../../backend/tests/api/test_indexing.py) 覆盖写后核验失败保留旧指针、过期执行器和重试。这里使用替身存储，不能据此断言真实集群的可用性或延迟。

## 2. 关键词和语义的得分能直接相加吗？

两种检索的原始分数量纲不同。[检索模块](../../backend/app/modules/qa/retrieval.py)的 `search` 限定工作空间、所选知识库和配置指纹；`fuse` 使用 RRF（倒数排名融合），对每一路去重后累加 `1 / (60 + 名次)`。假设 A 在两路都排第二，B 只在一路排第一，A 的分数 `2/62` 高于 B 的 `1/61`。这是算法示例，不是实测排名。

融合舍弃了原始分数差距，因此排名靠前仍可能不相关。`qualify` 回查索引资格、正文和哈希；即便一致也不意味着片段足以回答问题。B 组 [test_qa.py](../../backend/tests/api/test_qa.py) 的 `test_rrf_and_whole_body_budget` 检查融合和整段预算边界，没有测量准确率提升。

## 3. 为什么模型写出的金额还要核对？

总价 35,000 元在报价表中真实存在，但把它写给 S001 仍然错误。核对数字“出现过”不够，还需核对主体、字段、币种及比较方向。

[计算器](../../backend/app/modules/skill_runtime/calculators.py)按固定公式返回结构化值，[来源绑定](../../backend/app/modules/skill_runtime/source_bindings.py)关联输入依据，[结果检查](../../backend/app/modules/skill_runtime/verify.py)核验报告。约束减少了生成自由度，新增业务公式需要维护输入和检查逻辑。程序也无法保证外部业务系统提供的原始数据永远正确。

**验证**：A 组 [金额归属](../../backend/tests/skill_runtime/test_answer_integrity.py)与[翻单来源检查](../../backend/tests/skill_runtime/test_reorder_review_bindings.py)，涵盖错配金额、历史批次与本次批次混淆等情况。

## 4. 换一个会话，如何继续原任务？

在用户确认售价之前，任务有明确的待回复交互。仅把上轮聊天文字重新发给模型，无法判定回复对应哪个任务、是否已过期、当前是否仍有权限。

[任务状态](../../backend/app/modules/skill_runtime/tasks.py)管理已确认输入、等待和回复；[任务命令](../../backend/app/modules/skill_runtime/commands.py)区分暂停、恢复和转入新会话。恢复前复核技能可执行性。这样能保留任务身份和旧会话记录，但需要处理版本冲突、过期和授权变化。续接不是重新授予权限，也不会自动延长有效期。

**验证**：B 组 [test_conversational_sop.py](../../backend/tests/skill_runtime/test_conversational_sop.py) 中的暂停续接与技能停用两项，采用受控任务模型。

## 5. 上下文预算、任务额度和用量额度有什么不同？

| 机制 | 判断时点 | 影响 |
| --- | --- | --- |
| 上下文预算 | 单次模型请求前 | 为输入与输出留出空间，决定能送入多少资料 |
| 任务额度 | 业务任务执行中 | 约束累计模型调用、工具调用及任务时长 |
| 用量额度 | 账户或工作空间按日、按月汇总 | 触发预警或告警，不拦截用户使用 |

[调用准入](../../backend/app/integrations/models/chat_budget.py)在满足适用条件时可使用本地分词计数，并保留余量。计数不适用或偏差触发保护时退回保守估算。保守估算可能少装入资料，精确计数也依赖模型与分词器的匹配。A 组 [分词计数测试](../../backend/tests/qa_routing/test_tokenizer_budget.py)覆盖计数回放、边界与退回路径，不代表本次调用了外部模型。

[任务模型调用计数](../../backend/app/modules/skill_runtime/model_budget.py) · [术语约定](../../CONTEXT.md) · [为什么用量额度只存数据库](../adr/0001-usage-quota-in-database.md)

## 6. 文件被更名或更新，昨天的回答引用什么？

[检索模块](../../backend/app/modules/qa/retrieval.py)的 `freeze` 在固定引用前重新验证资格，关联来源对象、解析批次和分块修订。历史回复采用当轮证据，当前最新文档有自己的版本。保存额外快照增加存储成本，但读者能区分“当时参考的文本”和“当前原件”。原件删除后，仍有证据文字不等于仍可打开原始文件。

同一原则也适用于理解个性化信息的来源，但个人记忆有独立的所有者、开关和冲突流程，不等同于企业资料引用。

```mermaid
flowchart LR
    item[个人记忆条目] --> rev[当前修订与来源]
    rev --> check{启用且适用于本轮吗}
    check -- 是 --> packet[进入候选上下文]
    check -- 否 --> skip[本轮不采用]
    conflict[待处理冲突] --> choose[用户确认采用的修订]
    choose --> rev
```

**验证**：B 组 [历史引用测试](../../backend/tests/api/test_citation_evidence.py)包含更新、改名、重启与原件删除。记忆图为[管理逻辑](../../backend/app/modules/memory/service.py)和[上下文编译](../../backend/app/modules/memory/compiler.py)的概念简图，未在本组测试中复验完整记忆生命周期。

## 7. 已经授权，为什么聊天里还不能选？

```mermaid
flowchart TD
    person[当前账号] --> grant{账号状态与授权满足吗}
    grant -- 否 --> block[不能作为可执行技能推荐]
    grant -- 是 --> entry{技能已登记且启用吗}
    entry -- 否 --> block
    entry -- 是 --> tools{所需工具均可读且已启用吗}
    tools -- 否 --> block
    tools -- 是 --> usable[进入可用候选，调用时再检查]
```

[能力注册表](../../backend/app/modules/capabilities/registry.py)区分 `granted` 和 `executable`。[推荐目录](../../backend/app/modules/qa/planning_context.py)用两者筛选技能。用户曾经看见技能不代表它现在还能执行。管理员也可能遇到缺失的依赖。代价是要同时维护技能和工具的启用、登记与授权状态。

**验证**：B 组 [权限测试](../../backend/tests/api/test_capabilities.py)覆盖管理入口、普通成员与停用能力。前端导航差异另见[角色对照](../product/overview.md)。

## 8. 一次运行有回复，如何找到内部失败的步骤？

```mermaid
flowchart LR
    run[一次运行] --> model[模型调用记录]
    run --> tool[工具调用记录]
    model --> detail[按顺序检查状态与耗时]
    tool --> detail
    model --> usage[按周期汇总用量]
    usage --> notice[预警或告警]
```

![测试夹具中的四条调用记录，第二条工具调用超时](../assets/screenshots/calls.png)

这张图只展示模拟调用明细。先看第二行 `tool_timeout`（工具超时），再查最终回复是否遗漏依赖这一步的结论。仅看整轮状态，无法判断结果是否有充分依据。图中的耗时和输入输出数值不是性能数据。

[运行明细](../../backend/app/modules/telemetry/service.py)和[用量告警](../../backend/app/modules/telemetry/quota.py)解决不同问题。B 组 [额度接口测试](../../backend/tests/api/test_telemetry_quota.py)覆盖保存、预警判断、权限和确认操作；没有对线上账单做对账。
