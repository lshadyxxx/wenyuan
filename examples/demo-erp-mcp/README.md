# 只读业务演示服务

DemoMart 是虚构平台。商品、供应商、合同和费率均为合成数据，仅用于验证工具与业务流程。

## 本机运行

在项目根目录使用已安装本项目依赖的 Python 运行以下命令。服务默认监听 8765，协议路径为 `/mcp`。

```powershell
backend/.venv/Scripts/python.exe examples/demo-erp-mcp/server.py
```

日期以启动当天为基准。`DEMO_ERP_BASE_DATE` 可固定为 ISO 日期。相对报价有效期和合同期限保证跨日期运行的业务结论一致。`DEMO_ERP_TOKEN` 非空时要求 Bearer 令牌。

## 接入问源

根 `.env` 是配置入口。容器部署前备份数据库并运行迁移至 `0021_skill_capabilities`，再更新含 MCP SDK 的 API 和 Worker 镜像。启动扫描依赖新增表和字段。

```dotenv
QA_ROUTING_POLICY=foundation_v1
SKILLS_DIR=/app/skills
MCP_SERVERS=[{"id":"demo-erp","url":"http://demo-erp:8765/mcp","auth_env":"DEMO_ERP_TOKEN","timeout_seconds":15}]
RETRIEVAL_AGENT_ENABLED=false
WENYUAN_MCP_ENABLED=false
```

Compose 的 `demo` profile 包含示例服务。管理员在能力中心扫描后，将 `test-data/skill-flows/` 的业务规则导入知识库，绑定到 Skill，并向销售账号授权 `new-product-profit`，向采购账号授权 `supplier-quote-compare`。管理员隐含拥有所有 Skill。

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

检索开关默认关闭。开关对照已暴露调用次数和部分旧规划场景的验收差距，详见 `docs/validation/skill-flows/README.md`。启用对外 MCP 需另外配置令牌和启用账号，默认并发为 2。
