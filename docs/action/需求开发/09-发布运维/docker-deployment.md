# Docker 部署编排 — docker/ 目录指南

> 状态: 已完成 | 日期: 2026-08-29

## 背景

仓库根 [docker/](docker/) 是整套应用的 **Docker Compose 生产部署编排目录**——用 `docker compose` 一键起全栈的地方。它区别于 [api/Dockerfile](api/Dockerfile)(仅 api 镜像的构建定义)和 [dev/](dev/)(本地 `uv`/`pnpm` 直跑的开发脚本):`docker/` 面向容器化部署与运维。

本目录沿用 Dify 官方 Docker 结构,并在 AgentForge 迁移中新增了 `agent-node/`(App 容器运行时的独立主机部署)。

## 范围

覆盖 `docker/` 下用于部署、运维、配置的关键文件与子目录职责,以及三种典型部署形态(全栈生产、开发中间件、Agent 节点)。仅描述编排层;镜像内进程分派见 [api/docker/entrypoint.sh](api/docker/entrypoint.sh),本地开发启动见 [08-测试验收/local-dev-startup.md](docs/action/需求开发/08-测试验收/local-dev-startup.md)。

## 顶层核心文件

| 文件 | 作用 |
|------|------|
| [docker/docker-compose.yaml](docker/docker-compose.yaml) | **主编排文件**。全栈服务:api / worker / agent_worker / web / db / redis / plugin_daemon / ssrf_proxy / nginx / certbot + 20+ 可选向量库。生产部署入口 |
| [docker/docker-compose-template.yaml](docker/docker-compose-template.yaml) | compose **模板源**;`docker-compose.yaml` 由它 + `.env.example` 经 generate 脚本生成,不要直接手改生成产物 |
| [docker/docker-compose.middleware.yaml](docker/docker-compose.middleware.yaml) | **仅中间件**(db / redis / weaviate / sandbox / plugin_daemon / ssrf_proxy),给本地开发用——正是 `dev/start-docker-compose` 调用的文件 |
| [docker/docker-compose.pytest.ports.yaml](docker/docker-compose.pytest.ports.yaml) | 测试时暴露端口的 override |
| [docker/generate_docker_compose](docker/generate_docker_compose) | 由 template + envs 生成最终 `docker-compose.yaml` 的脚本;区分「仅编排用」变量(如 `COMPOSE_PROFILES`)不注入容器 |
| [docker/.env.example](docker/.env.example) | 部署的**必需启动配置**默认值;`.env` 从它拷贝后本地修改。高级/可选项不放这里,放 `envs/` |
| [docker/dify-env-sync.py](docker/dify-env-sync.py) / [.sh](docker/dify-env-sync.sh) | 把本地 `.env` 与最新 `.env.example` 对齐、保留自定义值的同步工具 |
| [docker/README.md](docker/README.md) | 官方部署说明书(全栈 / 中间件 / SSL / OTel / 迁移) |

## 子目录职责

### 配置类

| 目录 | 放什么 |
|------|-------|
| [docker/envs/](docker/envs/) | **可选高级配置**,按主题分组:`core-services/`(api/web/worker/worker-beat/plugin-daemon)、`databases/`(postgres/mysql/redis)、`infrastructure/`(nginx/minio/etcd/ssrf-proxy/certbot/milvus)、`vectorstores/`(20+ 向量库,靠 `VECTOR_STORE` 切换) |
| [docker/nginx/](docker/nginx/) | 反向代理配置模板(`nginx.conf.template` / `https.conf.template` / `proxy.conf.template`)、entrypoint、`conf.d/`、`ssl/` |
| [docker/ssrf_proxy/](docker/ssrf_proxy/) | SSRF 防护代理(squid),隔离插件/工具的出网请求 |
| [docker/certbot/](docker/certbot/) | Let's Encrypt SSL 证书自动签发/续期 |
| [docker/startupscripts/](docker/startupscripts/) | 容器初始化脚本(如 db 建库建用户) |

### 各存储引擎初始化资产

[docker/pgvector/](docker/pgvector/)、[docker/tidb/](docker/tidb/)、[docker/elasticsearch/](docker/elasticsearch/)、[docker/couchbase-server/](docker/couchbase-server/)、[docker/iris/](docker/iris/) —— 对应向量/数据库的建表脚本与配置。

### 运行时数据

[docker/volumes/](docker/volumes/) —— 各服务的**持久化数据挂载点**(db / redis / weaviate / plugin_daemon / sandbox / oceanbase / opensearch / myscale 等)。⚠️ 生产数据落盘于此,不要执行 `docker compose down -v` 或删卷操作。

## AgentForge 新增:agent-node

[docker/agent-node/](docker/agent-node/) 是 App 容器运行时(Claude Agent SDK)的**独立主机部署形态**,对应 [entrypoint.sh](api/docker/entrypoint.sh) 的 `agent_node` 分支。

| 文件 | 作用 |
|------|------|
| [docker/agent-node/agent-node.service](docker/agent-node/agent-node.service) | **systemd 服务单元**。在与控制面分离的主机上,以 `docker run -e MODE=agent_node`(dify-api 镜像,已内置 claude-code CLI)运行节点代理,挂 `docker.sock` 调度 App 容器,`Restart=always` + 退避保证韧性 |
| [docker/agent-node/agent-node.env.example](docker/agent-node/agent-node.env.example) | 节点环境变量模板:节点身份(`AGENT_NODE_ID`)、绑定(`:8100`,G-12 要求仅内网)、App 容器根目录与镜像、Runner token、Claude provider、共享 Redis/PG 连接。⚠️ 含凭证位,拷到 `/etc/agent-node/agent-node.env` 后填,勿提交真实值 |

**两种运行方式:**
- **生产**:独立主机 + systemd(上面的 `.service`),控制面 compose 栈**不含** App 节点。
- **单机/开发**:compose 里的 `agent_node` service,被 `profiles: [agent-node]` 门控,默认不启动;需 `COMPOSE_PROFILES=agent-node` 显式开启(要挂 docker.sock,仅可信主机)。

## 三种典型部署形态

**1. 全栈生产部署**
```bash
cd docker
cp .env.example .env          # 按需修改必需配置;高级项从 envs/ 拷贝
docker compose up -d          # VECTOR_STORE 变量选向量库
```

**2. 本地开发中间件**(供 `dev/start-api` 等连接)
```bash
cd docker
cp envs/middleware.env.example middleware.env
docker compose --env-file middleware.env -f docker-compose.middleware.yaml -p dify up -d
# 等价于 dev/start-docker-compose
```

**3. Agent 节点**(生产,独立主机)
```bash
# 1. 主机上拉 dify-api 镜像(已内置 claude-code CLI)
# 2. cp docker/agent-node/agent-node.env.example /etc/agent-node/agent-node.env 并填值
# 3. cp docker/agent-node/agent-node.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now agent-node
```

## Compose 服务角色对照

| 服务 | MODE | 默认启用 | 说明 |
|------|------|---------|------|
| `api` | (默认) | 是 | gunicorn 起 API,:5001 |
| `worker` | worker | 是 | Celery 通用异步队列(含 `agent_app`) |
| `agent_worker` | agent_worker | 是 | Agent 专用 worker |
| `agent_node` | agent_node | **否**(`profiles: agent-node`) | 仅单机/开发;生产用 systemd |
| `worker_beat` | beat | 是 | 定时调度 |
| `web` / `db_*` / `redis` / `plugin_daemon` / `nginx` / `ssrf_proxy` / `certbot` | — | 是 | 基础设施 |
| 向量库(pgvector/weaviate/milvus…) | — | 按 `VECTOR_STORE` | profile 门控,按需启一个 |

## 对象存储配置(含京东云 OSS)

默认 `STORAGE_TYPE=opendal`(本地 fs)。切换到云对象存储时的环境变量注入信道:

- `api` / `worker` / `worker_beat`:经 `env_file: docker/envs/core-services/shared.env` 注入。
- `agent_node` 单机部署:经 compose `${...}` 从 `docker/.env` 透传同名变量。

京东云 OSS 专属后端 `jdcloud-oss`(S3 兼容协议,复用 boto3 依赖,不引入京东云 SDK):

```bash
# docker/envs/core-services/shared.env(agent_node 则填 docker/.env)
STORAGE_TYPE=jdcloud-oss
JDCLOUD_OSS_ACCESS_KEY=<京东云 AccessKey>      # secrets 段已有占位
JDCLOUD_OSS_SECRET_KEY=<京东云 SecretKey>
JDCLOUD_OSS_BUCKET_NAME=<bucket>
JDCLOUD_OSS_REGION=cn-north-1                  # 默认 cn-north-1
JDCLOUD_OSS_ENDPOINT=                          # 留空自动推导 https://s3.<region>.jdcloud-oss.com;内网改 s3-internal.<region>.jdcloud-oss.com
JDCLOUD_OSS_ADDRESS_STYLE=auto                 # 官方推荐 BucketName.Endpoint(virtual)风格,boto3 auto 即按此寻址
JDCLOUD_OSS_PATH=                              # 可选:桶内统一前缀
```

注意:bucket 建议在京东云控制台预建;启动时 `head_bucket` 返回 404 才会尝试自动建(403 静默放行)。插件存储(`PLUGIN_STORAGE_TYPE`)独立,不随 `STORAGE_TYPE` 切换。

## 风险与注意

- **改 compose/nginx/env/healthcheck/启动命令**时,说明兼容性与部署风险;变更后先用 `docker compose config` 只读验证,不直接上生产。
- **不执行** `docker compose down -v`、删 volume、清库等破坏性操作(遵守根 `docker-release.md` 规则)。
- **migration 必须向后兼容**,不要把应用启动与破坏性迁移强绑定。
- `.env*` 与 `agent-node.env` 含密钥,不无必要读取/输出具体值。
- `agent_node` 需挂 `docker.sock`,仅可信主机开启;绑定端口 8100 必须限内网(G-12)。
- `docker-compose.yaml` 是生成产物,改配置应改 template 或 envs 后重新 generate。
- 每个外部依赖应有 timeout / health-readiness / 失败降级(遵守 `release-it.md`)。

## 关联参考

- 镜像构建: [api/Dockerfile](api/Dockerfile)
- 镜像内进程分派(按 MODE): [api/docker/entrypoint.sh](api/docker/entrypoint.sh)
- 本地开发启动: [08-测试验收/local-dev-startup.md](docs/action/需求开发/08-测试验收/local-dev-startup.md)
- Agent App 容器运行时验收(部署形态、G-12 等门禁): [claude-agent-sdk-client-migration](docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md)
- 官方部署说明: [docker/README.md](docker/README.md)
