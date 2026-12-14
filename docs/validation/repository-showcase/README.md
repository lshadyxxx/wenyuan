# 仓库展示材料的版本与验证范围

[项目首页](../../../README.md) · [文档中心](../../README.md) · [工程实践](../../engineering/decisions.md)

2026-12-14 · 代码基线 [af9d39b](https://github.com/lshadyxxx/wenyuan/commit/af9d39b64ec4f0b329b980c4345c6256ed214cf3)。基线指用于核对功能与运行测试的公开代码，不是本文的提交号。

## 哪些结果是这次跑出来的？

| 证据 | 环境和范围 | 能说明什么 |
| --- | --- | --- |
| A 组，131 项通过 | 公开代码导出副本，Python 3.14，演示种子、程序计算与离线回放 | 样例金额与数量、报告数值归属、翻单核对、分词计数与保护分支 |
| B 组，48 项通过，1 条弃用警告 | 同一副本，测试数据库、存储替身与受控任务模型 | 索引切换、历史引用、检索融合、能力权限、用量额度和两项任务续接行为 |
| 工作台截图 | Ego 浏览器，公开前端源码，模拟接口，1440 × 900 和 375 × 812 | 页面布局、可见入口、卡片切换和历史抽屉等真实组件交互 |
| 利润与引用演示 | 基线中已有的[三张截图](../../screenshots/)，合成数据、模拟模型、只读 ERP 与实际计算器 | 历史交互示例。本次只独立复验计算器，没有重跑完整在线任务 |

**总计 179 个定向用例通过，非全量回归。** 未在本次验证真实模型效果、生产服务性能、实际费用、外部 ERP 或真实数据库集群。文档里的示例结论不能用作线上准确率、吞吐量或业务收益。历史测试的其他结果见[各自版本记录](../)。

## 复现测试

按[后端开发说明](../../../backend/README.md)准备测试依赖。以下命令从仓库根目录进入 `backend` 后执行。验证时使用同一台机器已安装依赖的虚拟环境解释器，工作目录为公开提交的导出副本，不读取现有开发部署的数据。

```powershell
Set-Location backend
$env:PYTHONPATH = (Get-Location).Path
$python = '.venv/Scripts/python.exe'
```

### A 组：金额、业务约束和上下文计数

```powershell
& $python -m pytest -q `
  tests/skill_runtime/test_foundation.py::test_profit_fixed_values_and_target `
  tests/skill_runtime/test_foundation.py::test_profit_minimum_fee_and_weight_boundary `
  tests/skill_runtime/test_foundation.py::test_quote_fixed_seed_values_and_moq `
  tests/skill_runtime/test_answer_integrity.py `
  tests/skill_runtime/test_reorder_review_calc.py `
  tests/skill_runtime/test_reorder_review_bindings.py `
  tests/qa_routing/test_tokenizer_budget.py --tb=short
```

```text
131 passed in 34.71s
```

比价测试直接从演示服务模块取得固定种子报价。翻单计算测试把中台种子载入内存数据库，基准日固定为 2026-12-07。它们都不证明网络工具已经在线。

### B 组：状态、证据与权限

```powershell
& $python -m pytest -q `
  tests/api/test_indexing.py `
  tests/api/test_citation_evidence.py `
  tests/api/test_qa.py::test_rrf_and_whole_body_budget `
  tests/api/test_capabilities.py `
  tests/api/test_telemetry_quota.py `
  tests/skill_runtime/test_conversational_sop.py::test_pause_resume_transfer_preserves_identity_expiry_and_old_history `
  tests/skill_runtime/test_conversational_sop.py::test_disabled_skill_blocks_paused_resume_and_transfer --tb=short
```

```text
48 passed, 1 warning in 319.59s (0:05:19)
```

依赖警告：FastAPI 引用了已弃用的 `opentelemetry._logs` 模块。这里保留警告，不为文档修改运行依赖。

## 图片来源

| 素材 | 可核对的来源 | 处理方式 |
| --- | --- | --- |
| 品牌图、组合图、对话 | [工作台测试入口](../../../frontend/tests/workbench.html) · [隔离响应](../../../frontend/tests/memoryWorkbench.browser.ts) | 对话额外提供三个技能的合成可执行响应，未向实际模型发送问题 |
| 知识库、记忆、能力、账号与手机图 | 同一工作台入口，普通成员使用 `?member` | 两种角色分别采集，工作台技能页为两项技能。裁切页面并遮盖账号标识 |
| 分块审阅 | [审阅测试组件](../../../frontend/tests/review-ui.browser.ts) | 设备维护虚构样本，裁掉测试控制栏 |
| 工具超时、用量告警 | [观测页面夹具](../../../frontend/tests/telemetry.browser.ts) | 仅截调用明细或用量区域。调用状态、用量与耗时均为示例 |
| 利润主图、补参和引用 | [报告](../../screenshots/sop-profit-report.png) · [补参](../../screenshots/sop-parameters.png) · [引用](../../screenshots/knowledge-qa.png) | 裁切与排版，重排不改动结果。利润动图为两张静态图轮播 |
| 比价与终审条形图 | [演示 ERP 种子](../../../examples/demo-erp-mcp/seed.sql) · [中台种子](../../../examples/demo-hub-mcp/seed.sql) · A 组断言 | 数据解释图，不仿制聊天结果 |
| 两段工作台动图 | 公开前端组件点击前后的关键帧 | 调整显示时长供阅读，不可据此推断交互性能 |

真实账号验收、外部服务联调、部署复现和公开发布后的 GitHub 页面检查，均需作为独立步骤记录。
