# T03 合并单元格最小复现

这是已获准外传的合成 PDF `test-data/pdf/01-table-parsing-text.pdf` 的 T03 表在
2026-10-26 保存的 MinerU Markdown 中的逐字节 HTML 摘录，不含真实业务资料。
`upstream-table.html` 的 SHA-256 与原 Markdown SHA-256 记录在 `expectations.json`。
这里只保存可提交的最小表格，没有复制私有 ZIP、服务响应或凭据。

原文件期望来自 `test-data/expected/01-table-parsing-text.json` 的 T03，以及
`test-data/tools/generate_table_pdf.py` 的纵向合并定义。实际产物仅在 EQ-002 行写有
“机房A”；EQ-001、EQ-003 是空单元格，未包含机房A的 rowspan。机房B的
`rowspan="2"` 仍存在。不能根据相邻行把空值推测补齐。

从项目根目录运行：

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
& backend/.venv/Scripts/python.exe -m pytest backend/tests/fixtures/parser_alignment/t03-merged-cells -q
```

根目录运行完整 `backend/tests` 测试集会包含这些检查。
23 项保护性检查应通过（含2026-10-27新增的六份真实结构回归），2 项 Q18 语义检查明确 `xfail(strict=True)`：
它们断言原件中机房A的两个值，当前供应商 Markdown 不满足；若未来恢复，应
移除预期失败并更新分层证据，不能直接把预期值改成空值冒充质量通过。

测试将摘录临时包成只有 `full.md` 的内存 ZIP，经实际 `process_result` 和
`chunk_document` 入口验证。该 ZIP 是测试包装，不是供应商原始 ZIP，未伪造
content_list、middle_json 或页码；缺少可靠来源映射的警告保持可见。
覆盖四种策略 × 父子开关、已有 rowspan/colspan 保留、空值不补齐、完整 HTML
表头/五行正文及普通 GFM/围栏既有行为。所有表格均小于 7,500 码点，不能由此
推断超大表或跨页重建通过。

2026-10-26 的首次排查没有取得原始 ZIP 与结构 JSON 字节，当时不能断言所有 MinerU 结构产物均无
机房A的合并信息。分层定位、历史草稿对照和限制见
历史排查记录（未迁移）。

2026-10-27取得本轮真实ZIP的六个T03结构入口，冻结在
`upstream-structures-20261027.json`；保存逐入口HTML、条目散列和输入/origin散列。
六处仍缺同样的两个机房A值；新增检查复用真实规范化入口，原语义expected和
两个strict xfail不改。原ZIP、两份PDF第2页渲染在仓库外证据目录保留。
这补齐“结构证据未取得”的调查缺口，不意味着供应商质量修复。
