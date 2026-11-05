# AgentForge 测试环境部署方案(自建 MySQL / 双机)

> 状态:已完成(方案定稿,待实测验收)
> 适用:50 人规模测试环境;数据库采用控制面机上 Docker 自建 MySQL(web 保持容器化,不做静态拆分)
> 前置决策:放弃 DongDB 直连(agent_forge_ndev 账号无 DDL 权限,短期待平台方开通后可平迁,应用层零改动)

## 1. 机器与分工

| 机器 | 规格 | 跑什么 | 为什么必须独立 |
|---|---|---|---|
| 控制面 | 8C/16G,≥100G SSD | docker compose 全家桶 + 数据层 | — |
| App Node | 8C/16G,≥100G | systemd `agent-node.service` + 每 App 一个容器 | App 容器挂宿主机 `docker.sock` ≈ 宿主机 root,不可与控制面同机(G-8/G-10) |

扩容路径:活跃 App >3 个时加 App Node(同 Redis 心跳自动分流);数据量大后把 MySQL 拆到第三台。

## 2. 架构

```
┌────────── 控制面机(COMPOSE_PROFILES=weaviate,mysql,collaboration)┐
│ 数据层:                                                          │
│  ├─ db_mysql    mysql:8.0   双库 dify(138 表) / dify_plugin(13 表)│
│  │              卷 ./volumes/mysql/data;3306 经 override 对内网开放│
│  ├─ redis       redis:6-alpine  缓存 + Celery broker + node 心跳  │
│  └─ weaviate    1.27.0        知识库向量,本地卷,不随库迁移        │
│ 应用层:nginx(:80) → api / worker / worker_beat / web(Next.js 容器)│
│         init_permissions(一次性) / plugin_daemon / ssrf_proxy     │
└──────────────────────────────────────────────────────────────────┘
                    ▲
        (内网)3306 / 6379 / 8100
                    │
┌── App Node 机 ────────────────────────────────────────────────────┐
│ systemd agent-node + 每 App 一容器                                │
│ 回连:控制面 MySQL(:3306,经 EXPOSE_DB_*)+ Redis(:6379)         │
└───────────────────────────────────────────────────────────────────┘
```

## 3. 本方案涉及的仓库资产

| 资产 | 说明 |
|---|---|
| `docker/docker-compose.test-env.yaml` | override:给 db_mysql 加 `EXPOSE_DB_HOST:EXPOSE_DB_PORT:3306` 端口发布,不动基础 compose |
| `docker/bin/mysql-backup.sh` | 每日 mysqldump 备份(dify + dify_plugin,gzip,保留 14 份) |
| `docker/.env.example` | 新增 `EXPOSE_DB_HOST` / `EXPOSE_DB_PORT`(默认 127.0.0.1,收紧形态) |

## 4. 部署步骤

### 4.1 控制面机

```bash
git clone <repo> deploy && cd deploy/docker
# 1) 配置 docker/.env(仅改以下键,其余维持模板)
DEPLOY_ENV=DEVELOPMENT
DB_TYPE=mysql
DB_HOST=db_mysql          # compose 内部服务名,不是 IP
DB_PORT=3306
DB_USERNAME=root
DB_PASSWORD=<强密码>
DB_DATABASE=dify
DB_PLUGIN_DATABASE=dify_plugin
EXPOSE_DB_HOST=<本机内网IP>     # App Node 回连用;防火墙只放行 App Node IP
EXPOSE_DB_PORT=3306

# 2) 起数据层,建第二个库
docker compose -f docker-compose.yaml -f docker-compose.test-env.yaml up -d db_mysql redis weaviate
docker compose exec db_mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" \
  -e "CREATE DATABASE IF NOT EXISTS dify_plugin CHARACTER SET utf8mb4;"'

# 3) 初始化主库(138 张表)
docker compose -f docker-compose.yaml -f docker-compose.test-env.yaml run --rm api flask db upgrade

# 4) 起全栈
docker compose -f docker-compose.yaml -f docker-compose.test-env.yaml up -d
# plugin_daemon 启动时 GORM AutoMigrate 自建 13 张表到 dify_plugin

# 5) 备份 cron
crontab -e
# 23 3 * * * cd /path/to/deploy && bash docker/bin/mysql-backup.sh
```

### 4.2 App Node 机

```bash
sudo cp docker/agent-node/agent-node.service /etc/systemd/system/
sudo mkdir -p /etc/agent-node /data/agent-apps /data/dify-storage
# /etc/agent-node/agent-node.env 关键键(与控制面 .env 手工对齐):
DB_TYPE=mysql
DB_HOST=<控制面内网IP>      # 注意:跨机走 IP,不用服务名
DB_PORT=3306
DB_USERNAME/DB_PASSWORD/DB_DATABASE  同控制面
REDIS_HOST=<控制面内网IP>
PLUGIN_DAEMON_URL=http://<控制面内网IP>:5002
PLUGIN_DAEMON_KEY= 同控制面

sudo systemctl daemon-reload && sudo systemctl enable --now agent-node
```

## 5. 验收清单

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | `docker compose ps` | 11 个必需服务全 Up/healthy |
| 2 | 表总数 | `dify` 138 张 + `dify_plugin` 13 张 |
| 3 | `http://<控制面IP>/install` | 可注册管理员并登录 |
| 4 | 建 App 发消息 | api/worker/plugin_daemon 日志无 ERROR |
| 5 | 知识库检索 | weaviate 有向量写入,返回 chunk 引用 |
| 6 | node 心跳 | 控制面 redis 扫描可见 App Node 节点 |
| 7 | 备份脚本 | 跑一次产出 `volumes/mysql-backup/mysql-*.sql.gz` |

## 6. 已知坑

1. **`docker compose config` 需要 `AGENT_NODE_CONTROL_TOKEN`**:模板对 agent_node 有强制插值,只做只读校验时用占位值临时赋值即可。
2. **`CELERY_BROKER_URL` 是独立变量**:Redis 如果不在本机必须同步改,否则任务静默丢失。
3. **exposure 收敛`:` override 里 `${EXPOSE_DB_HOST:-127.0.0.1}` 默认不暴露;改成本机内网 IP 后才生效,务必配防火墙白名单。
4. **plugin_daemon 有独立 migration 链**:主库建表失败不影响它建 13 张表;排查插件问题时单独看 `docker compose logs plugin_daemon`。
5. **将来回迁 DongDB**:拿到 DDL 权限后只需改 `.env` 的 `DB_HOST/DB_PORT/DB_DATABASE`(+`DB_PLUGIN_DATABASE` 并到同库),应用零改动;DongDB 单库形态下两链表名零冲突已实测(命名空间互不重叠, daemon 无版本表)。
