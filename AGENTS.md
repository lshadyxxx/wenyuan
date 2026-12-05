# 问源协作说明

问源（Wenyuan）是可自托管的 AI 工作台，提供带原文引用的知识库问答和基于 Skill、MCP 的 SOP 工作流。本仓库是问源开源版的开发入口。产品入口与示例见 [README](README.md)。

## 按需阅读

- 修改启动、模型配置或 Docker 存储时，先读[本地运行](docs/docker-environment.md)。根目录 `.env` 用于本机配置，可提交的配置示例放在 `.env.example`。
- 修改后端 API 或数据模型时，按[后端开发说明](backend/README.md)检查 API 契约和相关测试。接口变动时使用 `backend/scripts/export_contract.py` 更新 OpenAPI 和前端类型，再运行 `npm --prefix frontend run build`。
- 修改 SOP 或 MCP 工具接入时，读[演示 ERP 配置](examples/demo-erp-mcp/README.md)和对应 Skill 的 `SKILL.md`、`wenyuan.yaml` 及 `references/sop.md`。在合成数据上核对权限、缺参确认和结果来源。
- 修改依赖、素材或分发方式时，保留 [MIT 许可证](LICENSE)、[第三方声明](THIRD_PARTY_NOTICES.md)和随附许可。原始测试夹具及其摘要按字节保留。

公开提交使用可分发的合成样本。密钥、运行数据卷、备份和原始业务资料保存在仓库之外。汇报验证时，注明被测版本，并区分自动化测试、模拟服务演示、真实服务验证和部署状态。
