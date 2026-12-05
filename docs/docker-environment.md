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

[Compose 配置](../compose.yaml)通过 `name: wenyuan` 设置默认项目名。使用默认命名卷、`DATA_VOLUMES_EXTERNAL=false` 且四个 `*_DATA_VOLUME` 留空时，卷名与挂载路径如下。已有同名卷时会继续使用其中的数据。

| 服务 | 默认卷名 | 容器内挂载目录 | 保存内容 |
| --- | --- | --- | --- |
| PostgreSQL | `wenyuan_postgres_data` | `/var/lib/postgresql/data` | 知识库、账号、会话、文档和任务元数据 |
| Redis | `wenyuan_redis_data` | `/data` | Celery 队列和 Redis 持久化数据 |
| MinIO | `wenyuan_minio_data` | `/data` | 上传文档原件、附件和解析产物 |
| Milvus 与 etcd | `wenyuan_milvus_data` | `/var/lib/milvus` | 检索索引和 `etcd/` 子目录下的元数据 |

Windows 上使用 Docker Desktop 的 Linux 容器时，这些卷由 Docker 引擎保存在其 Linux 数据盘中。表中的 `/data` 等路径属于容器。用以下只读命令查看卷和挂载位置。

```powershell
docker compose ps -a
docker volume ls --filter 'name=wenyuan_'
docker volume inspect --format '{{.Mountpoint}}' wenyuan_minio_data
```

`docker volume inspect` 显示的是 Docker 引擎端路径。查找所用磁盘映像时，可在 Docker Desktop 的 **Settings → Resources → Advanced** 中查看 **Disk image location**。日常开发使用 [Compose 开发覆盖配置](../compose.override.yaml)里的只读后端源码和迁移挂载。`skills/` 通过主 Compose 文件只读挂载到 API 容器。

### 在项目目录中存放运行数据

[项目目录挂载配置](../compose.project-data.yaml)将中间件数据写入当前仓库的 `docker_data/runtime/`。`docker_data/` 下的四个 `.tar.gz` 和 `manifest.json` 是可用于恢复的快照。

| 项目内目录 | 使用服务 |
| --- | --- |
| `docker_data/runtime/postgres/` | PostgreSQL |
| `docker_data/runtime/redis/` | Redis |
| `docker_data/runtime/minio/` | MinIO 原件和产物 |
| `docker_data/runtime/milvus/` | Milvus 与 etcd |

对于已迁移数据的工作区，可在根目录 `.env` 添加以下配置，之后用 `docker compose up --build -d --wait` 启动。

```dotenv
COMPOSE_PATH_SEPARATOR=:
COMPOSE_FILE=compose.yaml:compose.override.yaml:compose.project-data.yaml
```

切换前先停止旧容器，使用能保留 Linux 所有者和权限的工具，把同一套数据复制到以上四个目录，并沿用对应的数据库账号、MinIO 桶及 Milvus 集合配置。挂载源目录必须存在。迁移后核对 Compose 挂载、知识库和原文。在另一台机器部署时，可用下方 Docker 归档恢复数据，或在停止容器后复制整个 `docker_data/` 并保留 Linux 权限。

### 从原开发目录切换到开源版

- **用空数据开始迭代**。从 `.env.example` 创建本地 `.env`，填好管理员初始密码和所需模型配置，保持 `DATA_VOLUMES_EXTERNAL=false`，四个卷名留空。选择一个全新的 Compose 项目名来创建空卷。继续使用 `wenyuan` 时，先用上面的命令确认是否已有同名卷。两套环境同时启动时，给新环境分配独立宿主端口。
- **复用旧环境的数据**。先停止原编排中会读写这组卷的应用和中间件，并在本机备份四个卷。核对数据库、对象存储和向量索引的版本及对应关系。将开源目录的 `.env` 设置为 `DATA_VOLUMES_EXTERNAL=true`，填写四个已存在的卷名 `POSTGRES_DATA_VOLUME`、`REDIS_DATA_VOLUME`、`MINIO_DATA_VOLUME` 和 `MILVUS_DATA_VOLUME`，并沿用原库、桶和集合所需的本地配置。启动前运行 `docker compose config --quiet` 校验配置。外部卷模式会直接读写原卷，两套编排应依次使用这组卷。应用启动后再检查历史文档、会话与检索。

### 下载并恢复公开 Docker 数据

[GitHub Release](https://github.com/lshadyxxx/wenyuan/releases/tag/docker-data-v1) 提供原项目的整套虚构运行数据，包含知识库、原文、会话、索引和 Redis 持久化数据。克隆仓库后，在项目根目录用 PowerShell 7 将四个卷归档下载到 `docker_data/`，再恢复为 Docker 命名卷。

```powershell
$release = 'https://github.com/lshadyxxx/wenyuan/releases/download/docker-data-v1'
$snapshot = Join-Path $PWD 'docker_data'
New-Item -ItemType Directory -Path $snapshot -Force | Out-Null
foreach ($file in 'manifest.json', 'postgres.tar.gz', 'redis.tar.gz', 'minio.tar.gz', 'milvus.tar.gz') {
    curl -fL --retry 3 -o (Join-Path $snapshot $file) "$release/$file"
    if ($LASTEXITCODE -ne 0) { throw "下载失败 $file" }
}
./scripts/restore-docker-volumes.ps1 -BackupDirectory $snapshot -VolumePrefix wenyuan-snapshot
```

首次配置时将 `.env.example` 复制为 `.env`。把以下值写入 `.env`，替换同名配置。PostgreSQL 密码与公开快照中的本地开发账号匹配，服务端口默认绑定 `127.0.0.1`。

```dotenv
POSTGRES_USER=weknora
POSTGRES_DB=weknora
POSTGRES_PASSWORD=wenyuan_snapshot_local_only
MINIO_BUCKET=weknora-documents
MILVUS_COLLECTION=weknora_chunks_v1
DATA_VOLUMES_EXTERNAL=true
POSTGRES_DATA_VOLUME=wenyuan-snapshot_postgres_data
REDIS_DATA_VOLUME=wenyuan-snapshot_redis_data
MINIO_DATA_VOLUME=wenyuan-snapshot_minio_data
MILVUS_DATA_VOLUME=wenyuan-snapshot_milvus_data
```

```powershell
docker compose up --build -d --wait
docker compose exec api python -m app.modules.accounts.cli reset-admin
```

第二条命令为快照里的 `admin` 设置本机密码。前端启动后，使用该账号登录并完成改密。查看已有数据无需模型凭据，执行新的问答时需配置自己的模型服务。

### 在另一台机器恢复已有数据

1. 从私有存储取回同一套备份的 `postgres.tar.gz`、`redis.tar.gz`、`minio.tar.gz`、`milvus.tar.gz` 和 `manifest.json`。备份应在停写后打包，归档根目录为卷内容。保留与备份匹配的 PostgreSQL、Redis、MinIO、Milvus 和 etcd 镜像版本，以及原部署的私有配置。
2. 在目标机器的开源仓库根目录运行下方命令。脚本用 PowerShell 和本地 Docker，校验四个归档的大小及 SHA-256，并用 PostgreSQL 17 镜像内的 `tar` 解包到新的 Docker 卷。脚本读取可信来源的归档，已有目标卷时退出。
3. 把脚本输出的五项配置写入根目录 `.env`，沿用旧库名、存储凭据、MinIO 桶和 Milvus 集合。聊天与嵌入服务凭据通过目标机器的私有配置提供，嵌入模型应与现有索引匹配。若同台机器仍在运行旧环境，为新环境分配独立宿主端口。
4. 运行 `docker compose -p wenyuan-restored config --quiet`，再运行 `docker compose -p wenyuan-restored up --build -d --wait`。用已有账号登录，核对知识库和会话，打开一份原文并执行一次检索。

```powershell
pwsh -File ./scripts/restore-docker-volumes.ps1 -BackupDirectory /path/to/private-backup -VolumePrefix wenyuan-restored
```

`manifest.json` 的 `format` 为 `1`，`volumes` 包含四项。每项的 `service` 分别为 `postgres`、`redis`、`minio`、`milvus`，`file` 对应该服务的归档，`bytes` 和 `sha256` 记录归档大小与哈希。

日常结束开发用 `docker compose stop` 保留数据。`docker compose down -v` 会删除当前项目管理的命名卷，应只用于明确要清空的实例。自己的业务数据和 `.env` 保存在本机或私有存储。

## 配置模型

- 回答使用 `CHAT_MODEL_BASE_URL`、`CHAT_MODEL_NAME` 和 `CHAT_MODEL_API_KEY`。
- 索引使用 `EMBEDDING_MODEL_BASE_URL`、`EMBEDDING_MODEL_NAME` 和 `EMBEDDING_MODEL_API_KEY`。默认分词器来自 BGE-M3，索引维度为 1024。
- 可选的重排、视觉与云端解析分别由 `RERANK_MODEL_*`、`VISION_MODEL_*` 和 `MINERU_*` 配置。使用纯文本样本时可选内置解析。

运行 `docker compose ps` 查看容器状态。`GET /api/v1/health/live` 用于进程探活，使用管理员身份访问 `GET /api/v1/health/ready` 可检查依赖。
