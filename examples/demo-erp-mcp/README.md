# 只读业务演示服务

DemoMart 是虚构平台。商品、供应商、合同和费率均为合成数据，仅用于验证工具与业务流程。

## 本机运行

在项目根目录使用已安装本项目依赖的 Python 运行以下命令。服务默认监听 8765，协议路径为 `/mcp`。

```powershell
backend/.venv/Scripts/python.exe examples/demo-erp-mcp/server.py
```

日期以启动当天为基准。`DEMO_ERP_BASE_DATE` 可固定为 ISO 日期。相对报价有效期和合同期限保证跨日期运行的业务结论一致。`DEMO_ERP_TOKEN` 非空时要求 Bearer 令牌。

## 接入问源

翻单终审评估使用另一套只读演示数据，接入步骤见[演示中台说明](../demo-hub-mcp/README.md)。

根目录 `.env` 是配置入口。先配置支持原生工具调用的聊天模型和嵌入模型，然后补充以下配置。使用当前仓库的 Compose 迁移服务初始化数据库。

```dotenv
QA_ROUTING_POLICY=foundation_v1
QA_CHAT_BUDGET_ADMISSION=bounded
SKILLS_DIR=/app/skills
MCP_SERVERS=[{"id":"demo-erp","url":"http://demo-erp:8765/mcp","auth_env":"DEMO_ERP_TOKEN","timeout_seconds":15}]
RETRIEVAL_AGENT_ENABLED=false
WENYUAN_MCP_ENABLED=false
```

在 `.env` 中为 `DEMO_ERP_TOKEN` 设置演示专用令牌。`QA_MODEL_CONTEXT_TOKENS` 按模型实际窗口设置，工具调用的有界预算按 UTF-8 字节保守预留空间。使用默认的 ERP 端口 `8765` 启动示例服务和应用。

```powershell
docker compose --profile demo up --build -d --wait
```

在工作台中上传 `test-data/skill-flows/` 的示例规则，审阅并确认分块，等待索引就绪。在能力中心点击「重新扫描来源」，打开所需的 Skill，将示例知识库绑定为默认知识库。管理员可以直接使用 Skill，也可以分别给销售和采购账号授权。

聊天显式选择 Skill 后输入业务问题。利润示例为 `帮我算一下 LAMP-001 在 DemoMart 美国站卖 19.99 美元的利润`。比价示例为 `折叠台灯采购 2000 件，帮我比价`。

## 验证入口

```powershell
$env:PYTHONPATH=(Join-Path (Get-Location) 'backend')
backend/.venv/Scripts/python.exe backend/scripts/probe_skill_model.py --help
backend/.venv/Scripts/python.exe -m pytest backend/tests/skill_runtime -q
backend/.venv/Scripts/python.exe backend/scripts/validate_skill_flows.py --output docs/validation/skill-flows/new-batch --cases P-01 Q-01
```

真实验收使用根配置的模型、Embedding、重排与 Milvus，在临时 SQLite、独立集合和独立示例服务中运行并清理。输出目录必须不存在。记录中区分受控测试、真实服务和界面观察。

## 实施边界

答案先缓冲，再做确定性数字与引用核对，核对后通过 `answer_delta` 发布。重写至多一次，仍不通过的句子删除并提示限制。工具消息预算采用有界保守估算，未证明供应商精确计数。

上述配置用于把只读演示 ERP 接入问源。`WENYUAN_MCP_ENABLED` 控制问源检索服务的对外 MCP 接口。
