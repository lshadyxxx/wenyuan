# 问源（Wenyuan）

问源是可自托管的文档理解与知识库问答工作台。上传文档、审阅解析结果和分块后建立索引，再对选中的资料提问并查看回答引用。

## 本地启动

准备 Docker Compose v2 和 Node.js 22。首次启动请使用独立的 Compose 项目和数据卷。

```powershell
Copy-Item .env.example .env
# 在 .env 中填写 AUTH_BOOTSTRAP_PASSWORD 和所需模型配置。
docker compose -p wenyuan-oss up --build -d --wait
npm --prefix frontend ci
npm --prefix frontend run dev
```

打开 `http://127.0.0.1:5175/`，使用 `.env` 中的管理员登录并修改初始密码。API 文档位于 `http://127.0.0.1:8001/docs`。Linux 和 macOS 可用 `cp .env.example .env` 复制配置。端口、模型和运行方式见[本地环境](docs/docker-environment.md)。

## 试用知识库问答

1. 在工作台创建知识库，上传合成样本 `test-data/txt/01-equipment-record.txt`。
2. 使用内置文本解析，审阅并确认分块，然后等待索引就绪。
3. 在聊天中选中该知识库，使用文档中的设备编号和维护要求提问。打开答案引用，核对对应段落。

完整问答需要配置聊天模型及兼容的 1024 维嵌入服务。图片识别和云端解析需要另外配置对应服务。个人记忆、Skill 和 SOP 是实验功能。`examples/demo-erp-mcp/` 提供合成数据演示。

## 开发检查

- 后端环境、公开回归范围与契约检查见[后端说明](backend/README.md)。
- 前端使用 `npm --prefix frontend run build` 检查 API 契约和类型并构建。

## 许可证

问源贡献采用 [MIT](LICENSE)。基于 Tencent WeKnora 的部分及第三方资产保留各自的版权和许可证，见[第三方声明](THIRD_PARTY_NOTICES.md)。
