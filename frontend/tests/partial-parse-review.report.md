# RV-1 部分解析审核门禁回归报告

日期：2026-10-27。范围：RV-1 票据，以及另行授权的 `indexing/service.py` backfill 审核校验。

## 实现与审计

- 以草稿自己的 ProcessingGeneration.diagnostics.segments 中的 failed 段为依据；新一代解析、图片描述、现有分块均不能消除该代失败段。
- 请求字段 `accept_missing_content` 为严格布尔值，默认为 false。单块、快捷确认、批量确认均须显式接受缺失内容，其他规则阻断与普通警告接受仍独立生效。
- 缺失段和解析代 ID 写入绑定修订的 ChunkCheck.report，并参与 evidence_fingerprint/fingerprint。ChunkConfirmation.check_id 关联该清单，accepted_warning_codes 保存 `partial_parse_missing_content`，只由通过显式接受门禁的服务端写入。无需迁移。
- backfill 重新计算相同的解析证据并校验既有确认；已接受的部分修订可补建，未接受或旧报告不匹配的修订跳过，完整成功修订行为不变。

## 浏览器回归方法

在本 worktree 的 frontend 启动 `npm run dev -- --port 5186`，于临时测试页面的控制台执行：

```js
const fixture = await import('/tests/partial-parse-review.browser.ts')
const cleanup = fixture.mountPartialParseReviewFixture()
// 完成后 cleanup()；测试页面可直接关闭。
```

脚本挂载真实 DraftPreview、ChunkReview、DocumentList、ProcessingTasks 组件；仅 API 返回值由浏览器内存模拟，确认请求显示在页面的“确认请求数”及 JSON 输出中。没有向业务 API 写入数据。

1. `partial`：缺失工作表名、行号及错误码可见。未勾选时批量、快捷、单块确认均禁用。
2. 勾选解析报告中的接受项，批量及快捷入口可用，提交体含 `accept_missing_content: true`；批量按钮显示“确认成功部分”。
3. 单块审核要求自己的接受项；单块接受不会自动勾选批量接受，单块请求显式提交 true。
4. 刷新、关闭重开均清空接受状态。初始分块列表没有 missing_segments 时，仍从该草稿解析代的 segments 显示门禁。
5. 模拟普通警告时，仅接受缺失不能确认；分别接受普通警告与缺失后可确认。模拟硬阻断时，两项均接受仍不能确认。
6. `complete`：没有缺失清单或额外接受项，保留完整成功确认行为，请求字段为 false。
7. `documents` 和 `tasks`：no_text_content 呈中性状态“已识别、无文字”，详情为“已完成识别，未发现可提取文字”，无重试按钮；普通失败仍保留失败展示与重试。
8. 1440px 桌面和 375px 窄屏运行上述门禁，检查可操作控件及可读清单。

以上场景全部通过。另外运行既有 `draftPreview.browser.ts` 的 23 项和 `documentStatus.browser.ts` 的 16 项回归，全部通过。临时截图、执行脚本和结果保留在本机 `%TEMP%/rv1-qa/`（不入库）；测试 Vite 实例在验收后关闭。

## 自动验证

使用指定的共享 Python，但从本 worktree backend 目录执行，`import app; print(app.__file__)` 指向本 worktree。未安装或升级共享依赖。

- `python -m pytest tests/api/test_partial_parse_review.py -q --tb=short`：21 passed。
- `python -m pytest tests/unit tests/api -q --tb=short`：783 passed，672.61s；收集之后补充的旧确认用例已由上面的最终 21 项专项测试覆盖。
- 在根目录执行 `python backend/scripts/export_contract.py` 生成契约，`python backend/scripts/export_contract.py --check` 校验通过。
- `cd frontend; npm run build`：通过（包括 vue-tsc）；Vite 保留现有的大包体积提示。
- `git diff --check`：通过。

新增 API 测试覆盖：完整成功、空段、PDF 页/工作表行/幻灯片/资源定位、严格布尔值、接受审计、缺失清单变化失效、图片描述不能补正文、批量逐项结果、既有阻断与警告、backfill 三种情况与旧确认跳过。非 PDF 包含真实 DOCX 上传及内置解析后在审核契约接缝注入失败段；工作表失败为规范化 segment 模拟数据。

## 验证边界

API 测试采用隔离数据库与测试对象存储；索引运行使用测试 embedding/vector store。浏览器使用真实组件及模拟 API。本次没有真实外部识别服务、实际 XLSX 引擎失败注入、Milvus 或在线模型的端到端验证；不将这些回归等同于真实生产链路验收。无新增依赖、无迁移。
