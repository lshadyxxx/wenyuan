# 问源 Wenyuan

**面向跨境电商的可自托管 AI 工作台**

查询平台规则、采购资料和操作手册时，可以使用带原文引用的 RAG 问答。核算新品利润或比较供应商报价时，可以通过 Skill 和只读 MCP 按 SOP 执行任务。

[知识库问答](#知识库问答) · [SOP 业务工作流](#sop-业务工作流) · [本地启动](#本地启动) · [许可证](#许可证)

## 知识库问答

上传文档后，可以审阅和修订解析出的分块。索引核验通过后，新版本才进入检索。系统在选定的知识库内结合 BM25 关键词检索和向量检索，回答附上实际采用的资料片段，点击引用即可核对原文。

以 DemoMart 美国站为例，提问「单件最低佣金是多少？」，可以从回答回到费率规则，核对每件 0.30 USD 的原文依据。[查看演示费率规则](test-data/skill-flows/demomart-fees.md)

![知识库问答与展开的 DemoMart 费率原文](docs/screenshots/knowledge-qa.png)

## SOP 业务工作流

Skill 定义必填参数、执行步骤和结果要求。系统在聊天里收集参数，通过只读 MCP 工具从 ERP 取数，结合知识库里的规则和内置计算工具生成报告。任务可以暂停，也可以在新会话继续，沿用已确认的参数。

以新品利润核算为例，提供 SKU `LAMP-001` 和 DemoMart 美国站后，系统会询问尚未填写的售价。补上 `19.99 USD` 后，任务按 SOP 获取采购成本、运费和汇率，检索站点费率。确认规则适用范围后，内置计算器给出本例的单件利润 `7.09 USD`。报告列出成本明细，并分别标注知识库规则、ERP 记录和计算结果的来源。[查看利润核算 SOP](skills/new-product-profit/references/sop.md) · [查看询报价比价 Skill](skills/supplier-quote-compare/SKILL.md) · [查看只读 ERP 示例](examples/demo-erp-mcp/README.md)

![新品利润核算报告，列出成本及知识库、ERP 和计算来源](docs/screenshots/sop-profit-report.png)

<details>
<summary>查看对话中的售价补充表单</summary>

![新品利润核算保留商品和站点参数，等待补充售价](docs/screenshots/sop-parameters.png)

</details>

两组截图均来自本机运行的问源，使用合成业务数据和模拟模型接口。利润核算调用只读演示 ERP 的 MCP 工具和问源内置计算器。SOP 工作流可按需启用。

## 工程设计

| 关注点 | 实现 |
| --- | --- |
| 文档修订与索引 | 将文档原件、解析结果和分块修订分开管理。新索引通过写后读取和检索核验才切换为当前版本。 |
| 回答与原文引用 | 融合两路检索结果，为回答保留采用的片段和修订标识，便于回看当时的依据。 |
| SOP 阶段与工具调用 | Skill 为各阶段声明可用工具。只读 MCP 提供业务数据，费用和利润由内置计算工具计算。 |
| 任务状态与结果检查 | 记录已确认输入和任务状态，支持暂停与跨会话续接。缺少必要数据时，报告列出缺口，并区分完整结果、部分结果和未完成。 |

前端使用 Vue 3 和 TypeScript。后端使用 FastAPI、Celery、PostgreSQL 和 Redis，SOP 任务由 LangGraph 编排。MinIO 保存文档原件，Milvus 提供向量和关键词检索。

## 本地启动

准备 Docker Compose v2 和 Node.js 22。要带上原项目的知识库、文档和会话，先[下载并恢复公开 Docker 数据](docs/docker-environment.md#下载并恢复公开-docker-数据)。也可以按下面的命令用独立空卷启动，或[恢复自己的备份](docs/docker-environment.md#在另一台机器恢复已有数据)。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# 在 .env 中填写 AUTH_BOOTSTRAP_PASSWORD 和所需模型配置。
docker compose -p wenyuan-oss up --build -d --wait
npm --prefix frontend ci
npm --prefix frontend run dev
```

打开 `http://127.0.0.1:5175/`。首次启动使用 `.env` 中的管理员登录并修改初始密码，恢复数据后使用已有账号登录。API 文档位于 `http://127.0.0.1:8001/docs`。Linux 和 macOS 可在 `.env` 缺失时运行 `cp .env.example .env`。[查看端口与模型配置](docs/docker-environment.md) · [查看 Docker 存储目录与数据卷](docs/docker-environment.md#docker-存储目录与数据卷)

- **试用知识库问答**。配置聊天模型和兼容的 1024 维嵌入服务，上传 DemoMart 费率规则或设备维护样本，确认分块并等待索引就绪。在聊天中选中该知识库，提问后打开引用核对原文。[费率规则](test-data/skill-flows/demomart-fees.md) · [设备维护样本](test-data/txt/01-equipment-record.txt)
- **试用 SOP 工作流**。使用支持工具调用的聊天模型，启动只读 ERP 演示服务，将示例规则导入知识库并绑定到相应的 Skill，再从聊天输入区选择 Skill 发起任务。[演示环境配置](examples/demo-erp-mcp/README.md)

## 开发检查

- 开发入口和按需阅读的文档见[协作说明](AGENTS.md)。
- 后端支持接口契约检查和定向测试。[后端说明](backend/README.md)
- 前端使用 `npm --prefix frontend run build` 检查 API 契约和类型并构建。

## 许可证

问源贡献采用 MIT 许可证。第三方组件和资产的版权及许可见第三方声明。[MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
