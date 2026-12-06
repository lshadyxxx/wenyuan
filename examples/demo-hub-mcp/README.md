# 只读演示中台

`demo-hub` 提供虚构的翻单、库存、计划、报价、核算、汇率与合同批次数据。翻单终审评估使用这些数据给出终审建议。

## 本机运行

从项目根目录使用已安装后端依赖的 Python 启动服务。协议端点为 `http://127.0.0.1:8766/mcp`。

```powershell
backend/.venv/Scripts/python.exe examples/demo-hub-mcp/server.py
```

直接运行时可用 `DEMO_HUB_PORT` 改监听端口。`DEMO_HUB_BASE_DATE` 可将数据截至日期固定为 ISO 日期，默认取启动时的北京时间日期。`DEMO_HUB_TOKEN` 非空时要求 Bearer 令牌。

## 接入问源

按演示 ERP 的接入说明配置支持原生工具调用的聊天模型、嵌入模型及 Skill 运行设置。根 `.env` 中的 `MCP_SERVERS` 同时保留两套服务的登记及其他已有条目。分别为 `DEMO_ERP_TOKEN` 和 `DEMO_HUB_TOKEN` 设置演示专用令牌。[演示 ERP 接入说明](../demo-erp-mcp/README.md)

```dotenv
MCP_SERVERS=[{"id":"demo-erp","url":"http://demo-erp:8765/mcp","auth_env":"DEMO_ERP_TOKEN","timeout_seconds":15},{"id":"demo-hub","url":"http://demo-hub:8766/mcp","auth_env":"DEMO_HUB_TOKEN","timeout_seconds":15}]
```

```powershell
docker compose --profile demo up --build -d --wait
```

在工作台上传 `test-data/skill-flows/reorder-review-sop.md`。可为该文档关闭父子分块，使用 Legacy 策略、分块大小 2048、重叠 0，将两条阈值规则保留在同一分块。审阅并确认分块，等待索引就绪。管理员在能力中心点击「重新扫描来源」，启用「翻单终审评估」并绑定该知识库。普通账号需要获得 Skill 授权并能访问该知识库。

在聊天中显式选择「翻单终审评估」，可输入 `评估 SOFA-M3 的翻单` 后选择 `RO-2601`，也可直接输入 `评估 STOOL-F2 的翻单` 或 `评估 DESK-L1 的翻单`。
