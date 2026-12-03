# 手工解析测试数据

本目录按文件扩展名存放可手动上传的合成样本，所有业务数据均为虚构。

## 目录

- `pdf/`：PDF；已有一份带文本层的表格样本。
- `docx/`、`xlsx/`、`pptx/`：文档、电子表格和演示文稿样本。
- `txt/`、`md/`、`html/`、`csv/`、`json/`：文本与结构化文件样本。
- `png/`、`jpg/`：图片样本，`.jpeg` 也归入 `jpg/`。
- `expected/`：核对基准，不是待上传文件或系统解析结果。
- `tools/`：重新生成样本的辅助脚本。

样本存在不表示新系统已经支持或通过了相应格式的解析测试。`.gitkeep` 用于保留空目录，不是测试文件。业务支持范围以项目设计基线和实际验证为准。

## 各格式基础样本

现有 11 种文件类型目录均有一份测试文件。PDF 保留原有 5 页表格样本，其他类型使用设备维护与采购的虚构数据。`expected/` 和 `tools/` 是辅助目录。

| 类型 | 文件 | 主要核对点 |
| --- | --- | --- |
| PDF | `pdf/01-table-parsing-text.pdf` | 5 页，6 个逻辑表格，合并表头、特殊字符、跨页长表 |
| DOCX | `docx/01-equipment-record.docx` | 2 页，原生标题、6 列表格、嵌入巡检图片 |
| XLSX | `xlsx/01-procurement-items.xlsx` | 2 个工作表，乘法与合计公式，日期、布尔值、空白、0、N/A、前导零 |
| PPTX | `pptx/01-equipment-briefing.pptx` | 3 页，原生文字、原生采购表格、嵌入图片 |
| TXT | `txt/01-equipment-record.txt` | UTF-8 中文正文、英文编号、单位和特殊字符 |
| Markdown | `md/01-equipment-record.md` | 标题、表格、列表、代码块、相对路径图片 |
| HTML | `html/01-equipment-record.html` | UTF-8 网页、语义化表格、内嵌 data URI 图片 |
| CSV | `csv/01-procurement-items.csv` | UTF-8 BOM，5 条记录，空值、0、带逗号和引号的备注 |
| JSON | `json/01-equipment-record.json` | 嵌套对象、数组、数字、布尔值、null、中文 |
| PNG | `png/01-equipment-inspection.png` | 1600 × 1050，中文巡检文字、设备编号和区域关系图 |
| JPG | `jpg/01-equipment-inspection.jpg` | 与 PNG 内容相同，便于比较图片格式影响 |

除原有 PDF 外，共享采购数据为：5 条物料记录，数量合计 **51**，金额合计 **2514.00 元**，温度验收误差上限 **0.50 °C**。精确源数据见 `expected/01-basic-formats.json`，文件清单与 SHA-256 见 `expected/fixtures-manifest.json`。这些基准均不是解析器输出。

Markdown 的图片采用 `../png/01-equipment-inspection.png` 相对路径，单独上传 Markdown 时是否能读取图片取决于解析器及附件传递方式；HTML、DOCX、PPTX 的图片已内嵌。

本地已检查文件结构、图片解码、CSV/JSON 内容和 Excel 公式缓存；DOCX 用本机 Word 导出预览并检查，XLSX/PPTX 用随附工具生成预览并检查。本机 Excel 另行确认设备型号显示为 `00123`、金额合计为 `2514.00` 元。随附预览工具可能把该文本显示成 `123`，以文件底层文本及 Excel 实际显示为准。PPTX 通过包结构、字体与重新导入检查，未在原生 PowerPoint 中验证。本次未上传系统或调用 MinerU、OCR、视觉模型、向量模型，不能据此判断系统解析效果。

## 首份样本

上传 `pdf/01-table-parsing-text.pdf`：5 页、6 个逻辑表格，正文与表格均为可选择文字，没有整页扫描图片。PDF 有表格线与视觉排版，不携带专门的语义化表格标签。

| 页码 | 编号 | 测试点 | 核对要点 |
| --- | --- | --- | --- |
| 1 | T01 | 普通网格、数字、单位、合计行横向合并 | 5 条物料，含税总额 26,296.00 元 |
| 2 | T02 | 多级表头、横向与纵向合并 | 季度与月份归属正确；半年度总额 2,037,500 元 |
| 2 | T03 | 首列跨行合并 | EQ-001～EQ-003 属于机房A；EQ-004～EQ-005 属于机房B |
| 3 | T04 | 单元格换行、负数、乘号、比较符、空值 | 保留 -20、125 × 80 × 35、≤ 0.50；区分空白、0、N/A |
| 3 | T05 | 无竖线、依靠对齐的稀疏表格 | 4 条指标；表外日期说明不并入指标行 |
| 4～5 | T06 | 跨页长表、重复表头、连续记录 | 44 行，编号 IN-2026-001～IN-2026-044；数量合计 569，金额合计 13,129.75 元 |

精确行数据见 `expected/01-table-parsing-text.json`。该 JSON 来自生成源数据，**不是 MinerU 或新系统的解析结果，也不是质量通过证明**。

## 使用方法

1. 手动上传上述 PDF，记录知识库、解析引擎、开关及耗时。
2. 先检查解析的原始 Markdown、HTML 表格或等价结构，再检查分块草稿。合并表使用 HTML 表达是合理结果。
3. 对照表头、行列关系、数字、单位和总额，检查截断、串行、漏行及重复表头。
4. 如需比较“按扫描件解析 PDF”，使用同一原文件分别记录配置与结果。本目录当前只生成了文字版，没有另行生成扫描版。

本次仅生成并本地检查样本，没有自动上传或调用 MinerU、OCR、向量模型；系统解析效果需要另行实测。

## 重新生成

使用已有 ReportLab 的 Python 环境运行：

```powershell
python test-data/tools/generate_table_pdf.py
```

默认使用 Windows 字体 `C:/Windows/Fonts/simhei.ttf`，可通过 `--font` 指定其他支持中文的 TrueType 字体。本次使用本机 Codex 随附 Python 环境生成，没有安装新包或修改项目依赖。

脚本默认覆盖同名 PDF 与核对 JSON，原件如经人工修改请先另存。
## 重新生成其他格式

```powershell
python test-data/tools/generate_basic_fixtures.py
node test-data/tools/generate_office_fixtures.mjs
```

Python 脚本需要 Pillow 和 python-docx；JavaScript 脚本使用本机 Codex 随附的 `@oai/artifact-tool`。本次使用随附运行时，没有修改项目依赖。两个脚本默认跳过已存在的同名样本；确需重新生成时加 `--overwrite`。跨机器运行可用 `CODEX_RUNTIME_NODE_MODULES` 指定随附 Node 包目录、用 `FIXTURE_PYTHON` 指定 Python。核对清单里的哈希只对应当前文件，重新生成后应同步核对。
