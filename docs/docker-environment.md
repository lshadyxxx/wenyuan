# 本地运行

仓库根目录 `.env` 是本地配置入口，以 `.env.example` 为模板。首次启动前设置 12～128 字符的 `AUTH_BOOTSTRAP_PASSWORD`。默认用户为 `admin`，首次登录时需要更换密码。

| 服务 | 默认本机地址 |
| --- | --- |
| 前端 | `127.0.0.1:5175` |
| FastAPI | `127.0.0.1:8001` |
| PostgreSQL | `127.0.0.1:55434` |
| Redis | `127.0.0.1:56381` |
| MinIO API / 控制台 | `127.0.0.1:19010` / `127.0.0.1:19011` |
| Milvus | `127.0.0.1:29531` |

如端口已占用，可在 `.env` 中修改对应端口。保持 `DATA_VOLUMES_EXTERNAL=false` 可为首次运行创建独立数据卷。默认数据库和对象存储账号只用于本机开发。

## 配置模型

- 回答使用 `CHAT_MODEL_BASE_URL`、`CHAT_MODEL_NAME` 和 `CHAT_MODEL_API_KEY`。
- 索引使用 `EMBEDDING_MODEL_BASE_URL`、`EMBEDDING_MODEL_NAME` 和 `EMBEDDING_MODEL_API_KEY`。默认分词器来自 BGE-M3，索引维度为 1024。
- 可选的重排、视觉与云端解析分别由 `RERANK_MODEL_*`、`VISION_MODEL_*` 和 `MINERU_*` 配置。使用纯文本样本时可选内置解析。

运行 `docker compose -p wenyuan-oss ps` 查看容器状态。`GET /api/v1/health/live` 用于进程探活，`GET /api/v1/health/ready` 检查依赖。用 `docker compose -p wenyuan-oss stop` 停止服务并保留数据卷。
