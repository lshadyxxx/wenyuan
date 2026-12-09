# 未选 Skill 时的 Skill 建议

设计稿 · 2026-12-09 · 状态：已实施，待真实模型验收

## 背景

用户没选 Skill 就问“评估 SOFA-M3 的翻单”，现在返回：

```text
t1：能力尚未交付；翻单终审需要读取业务数据。请选中「翻单终审评估」后再发送。
```

这条回复有三个问题：

1. 前缀“能力尚未交付”来自 `capability_gap` 的通用标签（`backend/app/modules/qa/task_results.py:89`、`frontend/src/components/chat/relatedQuestions.ts:69`）。能力其实已经交付，只是本轮没选，前后矛盾。
2. 系统已经认出该用哪个 Skill，却要用户自己去选，再重发一遍。
3. 这段提示是翻单专用的。它只在 `planning.py:198-202` 的 `reorder_gap` 里触发，条件是普通模式下的改数量回复（匹配 `REORDER_QUANTITY_REPLY`）。首次直接问“评估 SOFA-M3 的翻单”可能走通用分支，只得到“当前未交付该任务所需能力。”。新品利润核算、供应商比价两个 Skill 也没有对应提示。

## 目标

- 所有 Skill 统一处理：没选 Skill 时，在意图识别（规划）阶段判断任务是否该交给当前用户可用的某个 Skill。如果是，返回可点击的选项，不再报能力缺口。
- 选项至少包括“用「Skill 名」处理”和“按普通问答回答”。点击后不用重新输入。
- 不自动执行 Skill。Skill 会读取业务数据、占用任务额度，由用户点击确认后才执行。
- 新增 Skill 时只写好清单的 `display_name`、`routing_examples` 和 `SKILL.md` 的 `description`，不再改规划器提示词或代码。

## 非目标

- 能用普通问答回答的问题不附带 Skill 推荐。例如“翻单终审的规则是什么”照常检索知识库作答。
- 不改已有 Skill 任务里的关系判断和切换（`skill_runtime/routing.py` 的 `switch`、`unclear`）。
- 不改 `skill_selection='default'` 的续接逻辑。
- 不向用户透露其无权使用的 Skill。

## 适用范围

满足以下全部条件时，规划器才拿到 Skill 目录：

- 请求没有 `skill_id`，也没有 `skill_turn`、`clarification_of` 续接到 Skill 任务；
- `qa_routing_policy` 不是 `legacy`；
- 请求不是用户刚选了“按普通问答回答”后的重发（见下文“点击后的请求”）。

知识库、附件和普通模式都适用，即 `resource_mode` 取任意值。

## Skill 目录

应用为本轮构建 `RequestFacts.skill_catalog: dict[RefId, SkillOption]`：

- 来源：`capabilities.list_views(db, account)`，已按授权过滤。只保留管理员已启用且 `executable` 为真的条目，判定条件与 `require_executable_skill` 一致。这样点击时一般都能执行；状态在此期间有变化的，按显式选择的现有报错处理。
- 引用 ID 用 `skill_1`、`skill_2` 这类 `RefId`，由应用映射到能力条目 ID。不把 UUID 交给模型。
- 每项包含 `name`（清单 `display_name`）、`description`（`SKILL.md` frontmatter，截断到 300 字）、`domain` 和 `examples`（清单 `routing_examples`，见下节）。
- 最多 20 项，超过时按名称排序截断，并在规划记录中写明 `skill_catalog_truncated`。超过 20 个 Skill 后如何预筛，见“待定问题”。
- 目录属于应用事实，不是证据，不能放进 `source_refs` 或 `allowed_source_refs`。
- 目录内容计入规划输入预算（`inspect_budget`），并写入 `config_fingerprints`，方便对比目录变化前后的规划结果。

## 规划器输出

是否建议 Skill 由规划模型按语义判断，不做关键词匹配。规划模型本来就对每个未选 Skill 的请求运行一次，本设计只是在它的输入里加入 Skill 目录，不额外调用模型。唯一的规则捷径是 `planning.py:329` 的纯问候正则。它要求整句只有问候语，所以“你好，帮我评估 SOFA-M3 的翻单”仍会交给模型规划。

`Task` 新增可选字段 `skill_refs: list[RefId]`，默认为空，最多 3 项。

提示词规则（替换 `planning.py:353-354` 两句翻单专用规则）：

> skill_catalog 列出当前用户可用的业务 Skill。任务需要执行某个 Skill 描述的业务流程（读取业务数据、按 SOP 评估、核算或比价）时，在 skill_refs 填入对应引用，按匹配程度排序；只问规则、概念、字段含义或流程说明时不填。每个 Skill 的 examples.use 和 examples.skip 分别示范应填和不应填的说法，按语义类比，不要求字面相同。skill_refs 只能来自 skill_catalog。用户给出的单号、SKU、数量等参数照常写入 conditions，并保留在 standalone_question 中。

## 路由示例

目前规划器提示词（`planning.py:335-362`）只有文字规则，没有少量样本示例。`docs/specs/cross-border-qa-proposed-plan.examples.json` 只被测试夹具使用。示例分两处放。

### Skill 自带示例

每个 Skill 在 `wenyuan.yaml` 中声明 `routing_examples`：

```yaml
routing_examples:
  use:     # 应推荐本 Skill 的说法
    - RO-3108 这张翻单帮我过一下终审
  skip:    # 相关但只问规则或概念，不应推荐
    - 翻单终审一般看哪几个指标？
```

- `use` 和 `skip` 各 1 到 3 条，每条 1 到 60 字，同一 Skill 内不重复。`skip` 帮模型划清“问概念”和“要执行”的边界，必须写。
- `backend/app/modules/skill_runtime/loader.py` 在字段存在时校验，不合规的 Skill 标为无效（`invalid_routing_examples`），与其他清单错误一致。
- 没有 `routing_examples` 的 Skill 仍可手动选中执行，但不进入 Skill 目录，能力中心提示补齐。
- 示例随 Skill 包计入 `content_sha256`，修改后能在规划记录中看出来。
- 示例里的单号、SKU 不用演示数据中的真实标识（`RO-2601`、`SOFA-M3` 等），避免模型把示例当成事实。

当前三个 Skill 的示例已写入各自的 `wenyuan.yaml`。加载器支持之前，这个字段会被忽略。

| Skill | use | skip |
|---|---|---|
| 翻单终审评估 | 帮某张翻单过终审、按数量问能不能批、问该通过还是驳回 | 终审看哪些指标、周转和补货时效怎么算、驳回后的流程 |
| 新品利润核算 | 给站点和售价问利润、按目标毛利反推售价、核算指定售价的毛利 | 定价要考虑哪些成本、毛利率和加价率的区别、平台佣金比例 |
| 询报价比价 | 给品项和数量问哪家最合适、比某个 SKU 的报价、报价和框架合同价对比 | 比价 SOP 要几家报价、合同类型区别、报价单包含哪些字段 |

### 通用示例

与具体 Skill 无关的几类判断放在 `backend/app/modules/qa/prompts/skill_routing_examples.v1.json`，加载后拼入规划器系统提示词：

| 类型 | 问法 | 期望 |
|---|---|---|
| 闲聊 | 早上好呀，今天有点忙 | 一个 `converse` 任务，不带 `skill_refs` |
| 能力询问 | 你都能帮我做什么？ | `converse`，不带 `skill_refs` |
| 问概念 | 退款审核要看哪些条件？ | 普通任务，不带 `skill_refs` |
| 要执行 | A-1 这单退款能不能批？ | 带 `退款审核` |
| 问候加业务 | 你好，先查下退货 SOP，再审核订单 A-1 的退款 | t1 不带；t2 带 `退款审核` |
| 引用历史 | （上一轮在聊订单 A-1）按 50 元重新审一下 | 带 `退款审核`，金额写入条件 |

- 示例里的“退款审核”是虚构 Skill。提示词写明：示例只演示判断方式，`skill_refs` 只能引用本轮 `skill_catalog`。
- 示例用“问题 → 哪个任务带 `skill_refs`”的简短格式，不放完整计划 JSON，以节省规划输入。
- 文件带版本号，版本写入 `config_fingerprints`。这也补上了 `docs/plans/agent-foundation-gaps.md:24` 记录的规划提示词无版本问题。

### 与验收题集隔离

示例不能出现在验收题集里，否则验收测的只是模型会不会照抄。新增测试 `backend/tests/qa_routing/test_routing_examples.py`：去掉空白和标点后，任何 Skill 示例或通用示例都不能出现在 `cases.v1.json`、`docs/specs/cross-border-qa-routing-cases.md` 和本文的验收用例表中。

### 预算

20 个 Skill 各 6 条示例约 6,000 字，加通用示例约 400 字。规划输入仍由 `facts.limits.max_input_bytes`（64KB）和 `inspect_budget` 检查；超限时按目录截断规则减少 Skill 数量，不单独删减示例，并写入规划记录。

## 应用校验（`validate_plan`）

1. `skill_refs` 中出现目录外的引用时，视为结构错误，走现有的规划修复流程。这与库、附件引用的处理一致。
2. 任务带 `skill_refs` 时：
   - `next_step='suggest_skill'`；
   - 不绑定证据，不检查 `message_is_not_fresh_evidence`，也不生成能力缺口阻断。任务不在普通问答里执行，所以对话消息里的数量等参数只作为 Skill 的输入，不当作证据；
   - 依赖该任务的后续任务改为 `request_source`，阻断原因为“需先用建议的 Skill 完成前一项请求，本项暂未执行”。它不复制前置任务的 `suggest_skill`，因为点击只发送前置任务的问题。
3. 任务不带 `skill_refs` 时，行为与现在一致。真正未交付的能力仍报能力缺口。
4. 删除 `reorder_gap` 及其专用文案（`planning.py:198-212`、`236`、`254-255`）。普通模式下的改数量回复由规划器通过目录匹配到翻单 Skill。

契约改动：`ValidatedTask.next_step` 增加 `suggest_skill`；`Route` 增加 `skill_suggestion`；`Outcome` 增加 `needs_skill_selection`；`TaskResult` 增加 `skill_options` 和 `suggested_question`。同步更新 `contracts/openapi.json`、`docs/specs/cross-border-qa-proposed-plan.schema.json` 和前端 `api/generated.ts`。

## 结果与文案

带建议的任务在 `task_results` 中为：

```json
{
  "task_id": "t1",
  "outcome": "needs_skill_selection",
  "actual_route": "skill_suggestion",
  "skill_options": [{"entry_id": "<uuid>", "name": "翻单终审评估"}],
  "suggested_question": "评估 SOFA-M3 的翻单"
}
```

- `suggested_question`：计划只有一个任务时取用户原问，否则取该任务经应用校验的 `standalone_question`。真实模型验收中，模型会把 Skill 描述写进改写（如“按翻单终审 SOP 查询……”），所以单任务不用改写。
- 回答正文用固定模板，不调用模型生成。建议行不带“t1：”状态标签；同一轮的其他任务仍按原格式列出：

```text
这个问题可以交给「翻单终审评估」处理：查询待终审翻单的库存周转、工厂报价与分平台核算，按翻单终审 SOP 给出通过、驳回或人工判断建议。
```

  多个候选时写“这个问题可以交给以下 Skill 处理”，并逐项列出名称和描述。
- 结果标签：后端 `task_results.py` 和前端 `relatedQuestions.ts` 增加 `needs_skill_selection: '可用 Skill 处理'`。`capability_gap` 的“能力尚未交付”只保留给真正未交付的能力。
- 同一轮的其他独立任务照常作答，各段按现有方式分别呈现。

## 界面

在该条回答下渲染选项卡片，样式复用 Skill 交互选项（`interaction.options`）：

- 每个候选 Skill 一个按钮：“用「翻单终审评估」处理”；
- 一个次要按钮：“按普通问答回答”；
- 卡片上显示将要发送的 `suggested_question`，让用户知道会发送什么。

有运行中的请求时按钮不可用。历史消息上的卡片仍可点击，因为点击只是发起一次新请求，服务端会重新校验。

## 点击后的请求

两种选择都直接发送，不回填输入框。

请求新增字段 `skill_suggestion_of: {run_id, task_id, choice}`，`choice` 取 `skill` 或 `plain`。它与 `skill_turn`、`clarification_of`、`suggestion_of` 互斥。

**选 Skill**：`question=suggested_question`、`skill_id=<entry_id>`、`skill_selection='explicit'`，知识库和附件沿用原消息的选择。效果与用户手动选中该 Skill 后发送同一问题完全相同，授权、启用和可执行检查都走现有显式选择路径。例如“评估 SOFA-M3 的翻单”会进入候选选择，再选 `RO-2601`。

**选普通问答**：`question=suggested_question`，不带 `skill_id`。本轮不构建 Skill 目录，按现在的规划执行。需要业务数据的任务如实报告能力缺口。

服务端校验 `skill_suggestion_of`：

- `run_id` 属于同一会话和同一用户；
- 该运行的结果里有对应 `task_id` 的 `needs_skill_selection`，并且 `choice=skill` 时 `skill_id` 在 `skill_options` 中；
- `question` 等于存档的 `suggested_question`。

校验不通过返回 409 `skill_suggestion_mismatch`。通过后把来源写入 `request_state` 和运行记录，用于统计建议的采纳率和误判率。

## 验收用例

加入 `backend/tests/qa_routing/cases.v1.json` 和 Skill 流程测试，三个 Skill 都要覆盖：

| 场景 | 期望 |
|---|---|
| 未选 Skill，“评估 SOFA-M3 的翻单” | `needs_skill_selection`，候选为翻单终审评估；点击后进入 `RO-2601` 候选选择 |
| 未选 Skill，“算一下新品在美国站的利润”（带商品和售价） | 候选为新品利润核算 |
| 未选 Skill，“比较某品项的供应商报价，采购 500 件” | 候选为供应商比价 |
| 闲聊开场：“你好”“你是谁”“最近好累” | 普通回答，没有建议 |
| “你好，帮我评估 SOFA-M3 的翻单” | t1 回应问候；t2 给出翻单 Skill 建议 |
| 没有关键词的说法：“SOFA-M3 那单能不能过？” | 给出翻单 Skill 建议 |
| 带关键词但不需要执行：“翻单是什么意思？” | 普通回答，没有建议 |
| “翻单终审的规则是什么”，已选 SOP 知识库 | 普通证据问答，没有建议 |
| “查退货 SOP，再评估 SOFA-M3 翻单” | t1 正常作答；t2 给出建议，`suggested_question` 只含翻单部分 |
| 普通模式改数量回复“按 300 件重新评估”，无进行中任务 | 给出翻单 Skill 建议，数量保留在 `suggested_question` |
| 用户没有该 Skill 授权 | 目录里没有它，按普通规划处理，回复不出现该 Skill 名称 |
| Skill 已停用或来源不可用 | 不进入目录 |
| 选“按普通问答回答” | 不构建目录，需要业务数据时如实报告能力缺口 |
| 篡改 `question` 或 `skill_id` 后提交 | 409 `skill_suggestion_mismatch` |
| 规划器返回目录外引用 | 走规划修复；仍失败时按现有 `plan_invalid` 处理 |

现有断言 `test_reorder_review_flow.py:365`（“请选中「翻单终审评估」后再发送”）改为断言 `needs_skill_selection`。`:406`、`:502`、`:540` 是任务额度和续接提示，与本设计无关，不改。

真实模型验收：在本机 Docker 中用实际规划模型跑上表前六条，分别记录建议是否正确、有没有误判。结论写入 `docs/validation/`，与受控测试分开记录。

## 待定问题

- Skill 超过 20 个后的预筛方式：按 `domain` 过滤，或对描述做检索。到时再定，本期只截断并记录。
- 能用普通问答作答、但用户可能更需要 Skill 的问题，是否附带一个弱提示。本期不做。
