# 问源 Wenyuan

**面向跨境电商的可自托管 AI 知识与业务工作台**

[业务案例](#业务案例) · [产品导览](#产品导览) · [系统架构](#系统架构) · [工程实践](#工程实践) · [本地启动](#本地启动) · [文档中心](docs/README.md)

**一盏折叠台灯在美国站卖 19.99 美元，扣掉采购、物流和平台费用，还能赚多少？**

问源先确认商品、站点和售价，从只读业务系统取得成本与汇率，在知识库里找到适用费率，再交给内置计算器核算。报告给出金额，也标明每一笔的依据。

[![LAMP-001 单件利润 7.09 美元，毛利率 35.47%，右侧为报告原图局部](docs/assets/screenshots/profit-cover.png)](docs/showcases/profit-analysis.md)

本例单件利润 **7.09 美元**，未计入增值税、进口关税和仓储费。历史演示使用合成数据、模拟模型接口、只读演示 ERP（企业资源计划系统）和实际计算器。[逐笔复算](docs/showcases/profit-analysis.md) · [查看报告原图](docs/assets/screenshots/profit.png)

## 业务案例

| 业务问题 | 决策依据 | 可核查的结果 |
| --- | --- | --- |
| [新品利润核算](docs/showcases/profit-analysis.md) | 先补售价，再按计费重、汇率和费率核算 | 实重高于体积重，配送费取 4.10 美元一档 |
| [询报价比价](docs/showcases/supplier-comparison.md) | 比较 2,000 件台灯的价格、交期、合同和首单限制 | 最低报价 35,000 元，但框架合同已过期 |
| [翻单终审评估](docs/showcases/reorder-review.md) | 区分库存推算、物控建议与销售需求 | 计算建议 396 件，按物控建议 400 件评估 |

后两个案例基于演示数据与固定输入测试。三个技能都只做查询、核算与建议，不会写回 ERP、提交采购单或代替审批。

## 产品导览

[![对话、知识库、个人记忆、能力中心和账号管理的工作台全景](docs/assets/screenshots/overview.png)](docs/product/overview.md)

| 模块 | 可以做什么 | 页面与交互 |
| --- | --- | --- |
| 智能对话 | 选择本轮文件、知识库或业务技能，查看历史对话 | [推荐题与输入区](docs/assets/screenshots/chat.png) |
| 知识库 | 审阅分块、确认修订、检查索引和引用 | [视图切换](docs/assets/animations/cards.gif) · [分块审阅](docs/assets/screenshots/review.png) |
| 个人记忆 | 按主题查看偏好、检查历史与来源、处理冲突 | [历史抽屉](docs/assets/animations/history.gif) |
| 能力中心 | 管理技能与工具，追踪调用，查看周期用量和告警 | [调用明细](docs/assets/screenshots/calls.png) · [用量额度](docs/assets/screenshots/quota.png) |
| 账号管理 | 管理账号状态，区分管理员和普通成员入口 | [管理员](docs/assets/screenshots/accounts.png) · [普通成员](docs/assets/screenshots/member.png) |

工作台图集使用公开版本前端与隔离示例数据，不代表真实业务用量。[完整图集](docs/product/overview.md) · [手机预览](docs/assets/screenshots/mobile.png)

## 知识库问答

**最低佣金 0.30 美元，为什么这盏灯却扣了 3.00 美元？** [DemoMart 美国站规则](test-data/skill-flows/demomart-fees.md)写的是“售价的 15%，单件最低 0.30 美元”。19.99 × 15% 高于下限，所以按比例计收。

RAG（检索增强生成）在所选知识库内结合 BM25 关键词检索与向量检索。回答保留当轮采用的片段与修订标识，读者能从引用回到依据，而不只看到一个数字。

![历史演示：从最低佣金回答展开当轮费率证据，使用模拟模型](docs/assets/screenshots/citation.png)

## SOP 业务工作流

Skill（业务技能）把 SOP（标准操作流程）中的必填参数、可用工具和结果要求交给运行器。缺少售价时暂停并[请求补充](docs/assets/screenshots/parameters.png)，参数齐备后按阶段调用只读 MCP（模型上下文协议）工具和计算器。任务暂停后可以在新会话续接；必要依据不足时，报告应说明缺口。

[查看参数到报告的分步演示](docs/assets/animations/profit.gif) · [核算流程](skills/new-product-profit/references/sop.md) · [业务工具示例](examples/demo-erp-mcp/README.md)

## 系统架构

[![从 Vue 工作台进入 FastAPI，分为知识问答与业务技能两条路径](docs/assets/diagrams/system.svg)](docs/architecture/overview.md)

前端使用 Vue 3、TypeScript 与 TDesign。FastAPI 处理会话和运行，LangGraph 编排技能阶段。PostgreSQL 保存修订与任务状态，MinIO 保存原件，Milvus 提供双路检索，Celery 与 Redis 支撑异步处理。

[入库与检索流程](docs/architecture/overview.md) · [任务编排源码](backend/app/modules/skill_runtime/graph.py) · [前端入口](frontend/src/router/index.ts)

## 工程实践

| 容易出错的地方 | 设计选择 | 实现与检查 |
| --- | --- | --- |
| 新向量写入成功，却查不到 | 写后读取与检索核验通过再切换分块索引 | [执行器](backend/app/modules/indexing/runner.py) · [失败与重试](backend/tests/api/test_indexing.py) |
| 原文已更新，旧回答无法解释 | 检索结果回查可用修订，保存当轮证据 | [检索](backend/app/modules/qa/retrieval.py) · [历史引用](backend/tests/api/test_citation_evidence.py) |
| 金额正确却写错供应商 | 程序计算，按主体、字段和币种校验报告 | [核验逻辑](backend/app/modules/skill_runtime/verify.py) · [金额错配](backend/tests/skill_runtime/test_answer_integrity.py) |
| 任务暂停期间技能被停用 | 续接时重新检查授权与依赖 | [任务命令](backend/app/modules/skill_runtime/commands.py) · [暂停与恢复](backend/tests/skill_runtime/test_conversational_sop.py) |

[八个工程问题与取舍](docs/engineering/decisions.md) · [定向测试、素材来源与未覆盖项](docs/validation/repository-showcase/README.md)

## 本地启动

准备 Docker Compose v2 和 Node.js 22。要带上原项目的知识库、文档和会话，先[下载并恢复公开 Docker 数据](docs/docker-environment.md#下载并恢复公开-docker-数据)。也可以按下面的命令用独立空卷启动，或[恢复自己的备份](docs/docker-environment.md#在另一台机器恢复已有数据)。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# 在 .env 中填写 AUTH_BOOTSTRAP_PASSWORD 和所需模型配置。
docker compose up --build -d --wait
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
