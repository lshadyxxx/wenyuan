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

## Docker 存储目录与数据卷

[Compose 配置](../compose.yaml)使用 Docker 管理的命名卷保存运行数据。在 `DATA_VOLUMES_EXTERNAL=false`、四个 `*_DATA_VOLUME` 留空的情况下，按 README 使用 `-p wenyuan-oss` 启动时，卷名与挂载路径如下。已有同名卷时会继续使用其中的数据。

| 服务 | 默认卷名 | 容器内挂载目录 | 保存内容 |
| --- | --- | --- | --- |
| PostgreSQL | `wenyuan-oss_postgres_data` | `/var/lib/postgresql/data` | 知识库、账号、会话、文档和任务元数据 |
| Redis | `wenyuan-oss_redis_data` | `/data` | Celery 队列和 Redis 持久化数据 |
| MinIO | `wenyuan-oss_minio_data` | `/data` | 上传文档原件、附件和解析产物 |
| Milvus 与 etcd | `wenyuan-oss_milvus_data` | `/var/lib/milvus` | 检索索引和 `etcd/` 子目录下的元数据 |

Windows 上使用 Docker Desktop 的 Linux 容器时，这些卷由 Docker 引擎保存在其 Linux 数据盘中。表中的 `/data` 等路径属于容器。用以下只读命令查看卷和挂载位置。

```powershell
docker compose -p wenyuan-oss ps -a
docker volume ls --filter 'name=wenyuan-oss_'
docker volume inspect --format '{{.Mountpoint}}' wenyuan-oss_minio_data
```

`docker volume inspect` 显示的是 Docker 引擎端路径。查找所用磁盘映像时，可在 Docker Desktop 的 **Settings → Resources → Advanced** 中查看 **Disk image location**。日常开发使用 [Compose 开发覆盖配置](../compose.override.yaml)里的只读后端源码和迁移挂载。`skills/` 通过主 Compose 文件只读挂载到 API 容器。

### 从原开发目录切换到开源版

- **用空数据开始迭代**。从 `.env.example` 创建本地 `.env`，填好管理员初始密码和所需模型配置，保持 `DATA_VOLUMES_EXTERNAL=false`，四个卷名留空。选择一个全新的 Compose 项目名来创建空卷。继续使用 `wenyuan-oss` 时，先用上面的命令确认是否已有同名卷。两套环境同时启动时，给新环境分配独立宿主端口。
- **复用旧环境的数据**。先停止原编排中会读写这组卷的应用和中间件，并在本机备份四个卷。核对数据库、对象存储和向量索引的版本及对应关系。将开源目录的 `.env` 设置为 `DATA_VOLUMES_EXTERNAL=true`，填写四个已存在的卷名 `POSTGRES_DATA_VOLUME`、`REDIS_DATA_VOLUME`、`MINIO_DATA_VOLUME` 和 `MILVUS_DATA_VOLUME`，并沿用原库、桶和集合所需的本地配置。启动前运行 `docker compose -p wenyuan-oss config --quiet` 校验配置。外部卷模式会直接读写原卷，两套编排应依次使用这组卷。应用启动后再检查历史文档、会话与检索。

日常结束开发用 `docker compose -p wenyuan-oss stop` 保留数据。`docker compose down -v` 会删除当前项目管理的命名卷，应只用于明确要清空的实例。实际业务数据卷、导出的备份和本机 `.env` 保存在本机或私有存储，公开仓库保存 Compose 配置、模板和合成样本。

## 配置模型

- 回答使用 `CHAT_MODEL_BASE_URL`、`CHAT_MODEL_NAME` 和 `CHAT_MODEL_API_KEY`。
- 索引使用 `EMBEDDING_MODEL_BASE_URL`、`EMBEDDING_MODEL_NAME` 和 `EMBEDDING_MODEL_API_KEY`。默认分词器来自 BGE-M3，索引维度为 1024。
- 可选的重排、视觉与云端解析分别由 `RERANK_MODEL_*`、`VISION_MODEL_*` 和 `MINERU_*` 配置。使用纯文本样本时可选内置解析。

运行 `docker compose -p wenyuan-oss ps` 查看容器状态。`GET /api/v1/health/live` 用于进程探活，使用管理员身份访问 `GET /api/v1/health/ready` 可检查依赖。
