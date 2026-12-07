# DeepSeek 本地 tokenizer 预算准入

> 状态：待实施。设计：Claude；实施：Codex；验收：Claude。
> 分支：在 `feat/reorder-final-review` 上继续，基线为加入本规格的提交（`ee41f54` 之后的第一个提交）。本规格的改动单独成组提交，提交信息以 `tokenizer budget:` 开头，不与翻单 SOP 的修改混在同一个提交里。翻单的遗留问题在本规格完成后再处理，实施期间不要修改 `skill_runtime` 中与翻单相关的逻辑（第 3 节要求的 `graph.py:431` 预算检查除外）。

## 背景

`QA_CHAT_BUDGET_ADMISSION=bounded` 时，`backend/app/integrations/models/chat_budget.py` 把 UTF-8 字节数当作 token 数。字节数是安全上界，但偏高很多。在本机实测，4000 个中文字符的单条 user 消息，本地 tokenizer 计为 2030 token，按字节计为 12033，相差 5.9 倍。

仓库已有可用的计数器：

- `backend/app/integrations/models/deepseek_count.py` 移植了 DeepSeek 官方 recipe（提交 `935817c6`）的 V4.1 聊天模板和 BPE 编码。
- `backend/assets/tokenizers/deepseek-v41/tokenizer.json` 是原始词表，代码会校验它的 SHA-256。
- `docs/validation/qa-routing/p2-provider-count/authority/official-binding-replay.json` 收录了 23 个回放样本。其中 19 个有云端 `usage.prompt_tokens`，与本地计数 19/19 完全相等，包括带工具定义和工具调用历史的样本。

目前它只是离线诊断（`Models.diagnose_input`），`exact=False`，而且拒绝带 `tools` 的请求。本规格把它接入预算准入，作为一种新的准入模式。

## 目标与非目标

目标：

1. 新增准入模式 `tokenizer`。`deepseek-flash` 的纯文本请求和工具请求都按本地 tokenizer 计数，并加安全余量。
2. 同一模式下，检索证据选择、历史裁剪、记忆预留和会话压缩的容量判断也改用 tokenizer 计数（设计第 5 节）。
3. 任何不支持的情况都回落到现有的字节计数，不能少算。
4. 每次调用记录本地计数和云端 `usage.prompt_tokens`，偏差超过阈值就自动停用 tokenizer 计数。

非目标（本期不做）：

- 单次 run 内的消息压缩、工具结果截断。Skill 的来源绑定和答案核对依赖完整的工具结果，截断会让计算器参数绑定失败。
- 成本计算、峰谷电价、JSONL 台账、循环护栏。已有的 `limits['tool_calls']`、`limits['model_rounds']`、`model_call_limit` 已经覆盖循环防护。
- 把本地计数标为 `provider_exact`。云端别名没有不可变的版本绑定，这条约束保持不变。

## 设计

### 1. 配置

`backend/app/core/config.py`：

- `qa_chat_budget_admission` 的取值改为 `Literal['exact', 'bounded', 'tokenizer']`，默认值仍为 `'exact'`。
- 新增 `qa_tokenizer_margin_ratio: float = Field(default=0.05, ge=0, le=0.5)`。
- 新增 `qa_tokenizer_margin_tokens: int = Field(default=256, ge=0, le=8192)`。
- 新增 `qa_tokenizer_drift_ratio: float = Field(default=0.03, ge=0.001, le=0.5)`。

根 `.env.example` 同步加上这三项和注释。根 `.env` 由用户自己修改。

计数结果 = `ceil(本地计数 × (1 + margin_ratio)) + margin_tokens`。

### 2. 计数器（`deepseek_count.py`）

1. **缓存词表。** 现在每次调用都会重读 6 MB 的 JSON 并重建 `Tokenizer`，单次约 0.35 秒。改为进程内只加载一次：首次加载时校验 SHA-256，缓存 plain tokenizer 和 special token ID 表。校验失败就缓存失败状态，返回 `tokenizer_checksum_mismatch`。`_encode` 不能再修改传入的 dict。
2. **支持工具请求。** 从同一 recipe 提交的 `src/v4/dsv41.rs` 移植工具部分：系统提示里的 `## Tools` / DSML 工具定义块、assistant 的 `tool_calls`、`tool` 角色消息、`reasoning_content`。放开 `tools`、`tool_choice` 两个键。消息字段允许 `tool_calls`、`tool_call_id`、`reasoning_content`，其余字段依然拒绝。
   - 验证依据：回放文件里带 `tools` 的样本必须满足 `rendered_prompt_sha256`、`token_ids_sha256` 和计数三者全部相等。
   - 如果移植后有任何一个工具样本对不上，就不放开工具请求，工具请求继续走字节计数，并在交付说明里写明。
3. **新增生产入口。** `count_request(payload, endpoint)` 复用 `diagnose_request` 的校验和编码逻辑，返回 `status`、`count`、`method='deepseek_v41_local_tokenizer'`、`exact=False`。`diagnose_request` 的行为和现有测试保持不变。

### 3. 准入（`chat_budget.py`）

- `inspect_budget` 在 `tokenizer` 模式下，用 `chat._get_request_payload(messages, **实际调用参数)` 生成真实请求体，交给 `count_request`。实际调用参数要与真实调用一致：结构化调用带 `thinking: disabled`，流式回答保持默认 thinking。
  - `status == 'supported'` 且漂移闸门未触发：用加余量后的计数做准入，`admission='tokenizer_margin'`。
  - 其他情况：走现有 `bounded` 逻辑，`admission='bounded_safe'`，并记录回落原因 `tokenizer_fallback_reason`。
- `require_tool_budget` 同样处理：允许 `bounded` 和 `tokenizer` 两种模式；`tokenizer` 模式用工具请求体计数，不支持时回落到现有的「wire JSON 字节 + 1024 + 256×消息数」。
- `exact` 模式的行为不变。
- `Models.count_input` 不改，它的语义仍是「未核验计数」。

**调用方要同步修改：** `skill_runtime/graph.py:431` 现在把工具消息和工具 schema 塞进一条 HumanMessage 做 `inspect_budget`。在 `tokenizer` 模式下，这个检查用的是包装后的请求，结果与真实请求不一致。请改为在 `tokenizer` 模式下跳过这个检查，以 `invoke_tools` 内的 `require_tool_budget` 为准；`bounded` 模式保持原样。

**契约要同步修改：** `qa/planning.py:371` 把 `budget['method']` 写入 `PlanningCall.count_method`，而 `planning_contracts.py:180` 的 Literal 只有三个值。必须加上 `'deepseek_v41_local_tokenizer'`，否则规划调用会在 pydantic 校验时失败。全仓搜索其他读取 `method` 或 `admission` 的位置，一并处理。

### 4. 漂移闸门

- 每次模型调用完成后，从 `response.response_metadata['token_usage']['prompt_tokens']` 读取云端计数（缺失时读 `usage_metadata['input_tokens']`），与这次准入时的**未加余量**本地计数比较。流式回答需要 `stream_options={'include_usage': True}`，`diagnose_input` 里已有现成写法。
- 偏差 = `|云端 − 本地| / 云端`。超过 `qa_tokenizer_drift_ratio`，或者云端计数大于本地计数加余量后的值，就触发闸门：记录一条 warning 日志（只记模型名、两个计数和请求哈希，不记消息内容），并在进程内停用 tokenizer 计数，之后全部回落到字节计数，直到进程重启。
- 云端没有返回 usage 时不触发闸门，只计一次「缺 usage」。
- 闸门状态和最近 N 次偏差通过现有的诊断或 health 输出暴露。如果没有合适的位置，先只写日志，并在交付说明里写明。

### 5. 检索与上下文组装的计数

以下位置现在都按 UTF-8 字节计数，再与 `qa_model_context_tokens`、`qa_evidence_max_tokens` 比较：

| 位置 | 用途 |
|---|---|
| `qa/retrieval.py:251` `conservative_tokens` | 单段文本的计数 |
| `qa/retrieval.py:183` `budget` | 检索 agent 的历史裁剪和证据选择（`retrieval_agent/graph.py:209` 调用） |
| `qa/retrieval.py:408` `prompt_budget_bytes` | 整个提示的计数 |
| `qa/retrieval.py:419` `joint_budget` | 回答前的历史裁剪、证据选择和证据上限（`executor.py:1151`、`:1321`） |
| `qa/executor.py:1331-1345` | 回答前对最终提示的复核 |
| `qa/executor.py:177` `memory_reserve_bytes` | 个人记忆消息的预留 |
| `qa/executor.py:488` `_pressure` | 会话压缩的容量比例 |

改法：

1. 在 `chat_budget.py` 新增两个函数，由所有上述位置调用：
   - `text_cost(settings, text)`：单段文本。`tokenizer` 模式下用本地 tokenizer 编码文本本身（不套聊天模板），加余量；其他模式返回 UTF-8 字节数。
   - `prompt_cost(settings, messages)`：整个提示。`tokenizer` 模式下按回答调用的形态（流式、thinking 为默认值）构造请求体交给 `count_request`，加余量；不支持时回落到现有 `prompt_budget_bytes` 的结果。
   两个函数在漂移闸门触发后也回落到字节计数。
2. 上表各位置改为调用这两个函数。函数名里带 `bytes` 的（`prompt_budget_bytes`、`memory_reserve_bytes`、`joint_budget` 的 `reserved_bytes` 参数）改为中性名称，例如 `prompt_cost`、`memory_reserve_cost`、`reserved_cost`。保留原有的固定开销（每条消息 `+64`、每个片段 `+128`）。
3. `executor.py:551` 用 `'x' * (qa_compaction_output_max_tokens * 4)` 模拟摘要长度，在 tokenizer 下这个字符串的 token 数很少，会低估。改为直接按 `qa_compaction_output_max_tokens` 个 token 计入，不再经过文本计数。
4. **性能。** `joint_budget` 每加入一个候选片段都会重算整个提示。tokenizer 模式下这些重复计数会很慢。请按以下方式处理：
   - 对同一段文本的编码结果做进程内 LRU 缓存，键为文本的 SHA-256。
   - 实测一次 1M 窗口、30 个候选片段的 `joint_budget` 耗时，写进交付说明。超过 1 秒就把整提示重算改为「固定部分计一次 + 每个片段增量累加」，最后再用 `prompt_cost` 复核一次。
5. 最终准入仍以第 3 节的 `inspect_budget` 为准。本节计数与真实请求有少量差异（例如检索侧按回答形态构造请求），差异会在准入时被兜住，不能因此跳过准入。

**行为变化。** `tokenizer` 模式下 `QA_EVIDENCE_MAX_TOKENS=8192` 的含义从「约 8192 字节」变成「约 8192 token」，同一配置下能放进的证据量大约是原来的 3 到 6 倍，回答会引用更多片段。`bounded` 和 `exact` 模式的行为完全不变。在 `.env.example` 的注释里写明这一点。

### 6. 测试

在 `backend/tests/qa_routing/` 下补充：

1. 回放文件里所有有 `official_binding_count` 的样本，`count_request` 的计数、`rendered_prompt_sha256`、`token_ids_sha256` 全部相等。工具样本是否纳入，取决于设计第 2 节第 2 点的结果。
2. 词表只加载一次（调用两次，monkeypatch 计数文件读取次数）；SHA 不符时返回 `tokenizer_checksum_mismatch`，并回落到字节计数。
3. `tokenizer` 模式下：支持的请求用 `tokenizer_margin` 准入；端点不是 DeepSeek、模型不是 `deepseek-flash`、消息里有不支持的字段时，回落到 `bounded_safe`。
4. 边界：构造一个请求，本地计数加余量刚好超过 `context_limit`，按字节也会超；再构造一个本地计数通过但按字节会被拒的请求，确认 `tokenizer` 模式放行、`bounded` 模式拒绝。
5. 漂移闸门：模拟 `usage.prompt_tokens` 比本地计数高 5%，闸门触发，下一次准入回落到 `bounded_safe`；缺 usage 时不触发。
6. `PlanningCall` 接受新的 `count_method`。
7. 检索计数：`tokenizer` 模式下，同一组中文候选片段与 `qa_evidence_max_tokens`，`joint_budget` 选入的片段数多于 `bounded` 模式；漂移闸门触发后两者相同。`budget`、`_pressure`、记忆预留各有一个按模式切换的用例。
8. 现有测试不变且全部通过：`tests/qa_routing`、`tests/api/chat_context`、`tests/skill_runtime`、`tests/api/test_capabilities.py`。`contracts/openapi.json` 无变化。

### 7. 真实验证（由验收人执行）

根 `.env` 设置 `QA_CHAT_BUDGET_ADMISSION=tokenizer` 并重建 `api`、`worker`，然后：

- 跑一轮普通知识库问答（对比切换前后选入的证据片段数），以及 `reorder-final-review` 的 SOFA-M3 选单场景。记录每次调用的本地计数、云端 `prompt_tokens` 和偏差，要求全部在 3% 以内，闸门不触发。
- 验证记录写在 `docs/validation/tokenizer-budget/README.md`，注明提交和模型。

## 交付说明要求

- 工具请求是否已支持：说明回放样本的比对结果；没有支持就说明原因。
- `graph.py:431` 的处理方式。
- `joint_budget` 的实测耗时，以及是否改成了增量计数。
- 第三方许可：新移植的 recipe 代码沿用 `backend/assets/tokenizers/deepseek-v41/LICENSE.recipe`，并更新同目录 README 中关于移植范围的描述。
