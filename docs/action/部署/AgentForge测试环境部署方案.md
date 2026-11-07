# AgentForge 测试环境部署方案(平台单实例应用 / 全内嵌单容器)

> 状态:已完成(方案定稿,待实测验收)
> 适用:50 人规模测试环境;行云部署(应用管理)直接拉起平台构建的全内嵌单镜像,**部署即完成,无人工建库步骤**
> 前置决策:放弃 DongDB 直连(agent_forge_ndev 账号无 DDL 权限,短期待平台方开通后可平迁,应用层零改动)
>
> 修订(2026-11-07 v2):行云部署只有「选镜像→部署」一步,无法执行 compose 数据层步骤,
> 改为**全内嵌单容器**:mysqld + redis + weaviate + plugin_daemon 与 nginx/api/web/worker/beat
> 同容器由 supervisord 拉起,首启自动初始化(mysql 数据目录、双库、138 表 flask migration、
> 13 表 daemon AutoMigrate)。重资产沉到平台「基础镜像构建」产出的自定义基础镜像
> (`docker/base.Dockerfile`),应用镜像(根 `Dockerfile`)只做薄层重建。
> 旧方案 `docker/docker-compose.platform.yaml` 保留为「自有机器 compose 部署」备选。

## 1. 机器与分工

| 角色 | 位置 | 跑什么 | 说明 |
|---|---|---|---|
| 控制面 | **行云部署实例**(单实例,分组容器数=1) | 全内嵌单容器:nginx(80) + api + web + worker + beat + mysqld + redis + weaviate + plugin_daemon | 平台拉镜像即可,无其他步骤 |
| App Node | 独立机器(8C/16G,≥100G) | systemd `agent-node.service` + 每 App 一个容器 | App 容器挂宿主 docker.sock ≈ root,必须独立(G-8/G-10);回连控制面实例内网 IP 的 3306/6379/5002 |

同一枚应用镜像三处复用:控制面实例(无 MODE,全家桶)/ App Node 节点进程
(MODE=agent_node)/ App 容器运行时(MODE=agent_runner),见根 `Dockerfile` 头注释。

## 2. 架构

```
┌──────────────── 行云部署实例(agent-forge,单容器)────────────────┐
│ nginx :80(平台对外入口;/health → api 健康检查)                 │
│ api(gunicorn 127.0.0.1:5001)│ web(next 127.0.0.1:3000)         │
│ worker │ worker_beat(celery)                                   │
│ ── 内嵌数据层(supervisord 同容器拉起,bootstrap 一次性初始化)─── │
│ mysqld :3306  双库 dify(138 表) / dify_plugin(13 表)           │
│ redis  :6379  缓存 + Celery broker + node 心跳(requirepass)    │
│ weaviate :8080/50051  知识库向量                                │
│ plugin_daemon :5002(:5003 调试)                               │
└──────────────────────────────────────────────────────────────────┘
                    ▲
        (内网,平台放行)3306 / 6379 / 5002
                    │
┌── App Node 机 ─────────────────────────────────────────────┐
│ systemd agent-node(MODE=agent_node,同镜像)              │
│ 每 App 一容器(MODE=agent_runner,同镜像)                │
└─────────────────────────────────────────────────────────────┘
```

### 2.1 容器内进程(supervisord 管理)

| 进程 | 启动方式 | 监听 |
|---|---|---|
| mysql-init | 一次性:数据目录为空则 `mysqld --initialize-insecure` | — |
| mysqld | user=mysql,`bind-address=0.0.0.0`(内嵌调优 mysql.cnf) | :3306 |
| redis | user=dify,requirepass(密钥自动生成或平台注入) | :6379 |
| weaviate | user=dify,API key 鉴权 | :8080/:50051 |
| **bootstrap** | **一次性**:等 mysqld → 建 dify/dify_plugin 双库 → `flask upgrade-db`(138 表)→ 落 `/app-data/.bootstrap-ok` | — |
| web | user=dify | 127.0.0.1:3000 |
| api / worker / beat | user=dify,**等 .bootstrap-ok 标记后拉起** | api 127.0.0.1:5001 |
| plugin_daemon | 等标记后 `commandline migrate`(13 表) → `main` | :5002/:5003 |
| nginx | 最后拉起(其余就绪后 80 才对外) | :80 |

**ssrf_proxy 取消**:本仓库 squid 已是「默认放行」语义(摘除内网 deny),内嵌无意义;
如需出站代理,通过平台环境变量 `SSRF_PROXY_HTTP_URL/HTTPS_URL` 指向外部代理。

## 3. 本方案涉及的仓库资产

| 资产 | 说明 |
|---|---|
| `docker/base.Dockerfile` | 平台「基础镜像构建」入口;**只含公共能力**(mysql-server/redis-server/supervisor/Py 工具链),不掺业务资产 |
| `Dockerfile`(仓库根) | 平台「镜像构建」入口;业务重资产(claude-code/weaviate/plugin_daemon/uv Python)置代码 COPY 前吃缓存 + 依赖 + web 构建 + 代码 + 编排 |
| `docker/allinone/entrypoint.sh` | 统一入口:env 默认值兜底 + 密钥生成落盘(/app-data/.secrets)+ nginx 渲染 |
| `docker/allinone/supervisord.conf` + 各 start/init/bootstrap 脚本 | 容器内全部进程编排与一次性初始化 |
| `docker/allinone/nginx.conf.template` + `proxy.inc` + `mysql.cnf` | 单容器路由(含 /health)、mysqld 调优 |
| `docker/docker-compose.platform.yaml` | 备选:自有机器 compose 部署(数据层外置;镜像 env 默认值被 compose env 覆盖,内嵌数据层空转不干扰) |

## 4. 部署步骤

### 4.1 平台构建任务(coding.jd.com)— 两个任务,按依赖顺序

**任务一:基础镜像构建**(低频,仅在升级 mysql/redis/weaviate/plugin_daemon/claude-code/系统依赖时重建)

| 字段 | 值 |
|---|---|
| 构建方式 | **基础镜像构建** |
| 源码地址 | `git@coding.jd.com:dong-dify/auto-dify.git` |
| Git 信息 | 部署分支(如 `main`) |
| Dockerfile路径 | **`docker/base.Dockerfile`** |
| 基础镜像 | Intel / `ubuntu22-python3.12-node22-nginx` |

**任务二:镜像构建**(每次发版)

| 字段 | 值 |
|---|---|
| 构建方式 | **镜像构建(Dockerfile 构建)** |
| 源码地址 | 同上 |
| Dockerfile路径 | **`Dockerfile`**(仓库根,默认即可) |
| 基础镜像 | **自定义基础镜像 → 任务一产物** |

### 4.2 行云部署(应用管理 → agent-forge → 部署)

1. **部署设置**:镜像/制品包 = 任务二产物;**分组容器数 = 1**(多实例会各自生成密钥 + 数据分裂,不允许)。
2. **健康检查**:URL 建议 `/health`(nginx 直通 api),**启动延迟 ≥ 180s**——首启要跑 mysql 数据目录初始化 + 双库 + flask migration(约 1~3 分钟);后续重启秒级。
3. **配置管理 → 环境变量**:以下键必须显式配置(不与 `DEPLOY_ENV` 已配置项冲突;不配则首启自动生成随机值并落盘 `/app-data/.secrets`,换实例重建后密钥会变、登录态与加密数据失效):

   | 键 | 值 | 说明 |
   |---|---|---|
   | `SECRET_KEY` | 强随机 | flask session + 凭证加密体系 |
   | `DB_PASSWORD` | 强随机 | 内嵌 mysqld root + dify 应用账号;**避免 `'` 和 `\`** |
   | `REDIS_PASSWORD` | 强随机 | — |
   | `PLUGIN_DAEMON_KEY` | 强随机 | 调用方 → daemon(SERVER_KEY) |
   | `PLUGIN_DIFY_INNER_API_KEY` | 强随机 | daemon → api 回调(inner_api 接口) |
   | `WEAVIATE_API_KEY` | 强随机 | api 与内置 weaviate 双方共用 |
   | `AGENT_NODE_CONTROL_TOKEN` | 强随机 | App Node 侧 agent-node.env 必同一值 |
   | (可选)`SSRF_PROXY_HTTP_URL/HTTPS_URL` | 外部代理地址 | 不配=直连 |

   其余(DB_HOST/REDIS_HOST/PLUGIN_DAEMON_URL 等指向 127.0.0.1 的地址)由镜像入口自动兜底,**不要**在平台侧再覆盖。
4. **(强烈建议)持久卷**:挂载 `/app-data`(数据+密钥)与 `/app/api/storage`(上传文件);不挂则每次部署全新初始化成空系统。
5. **端口放行**:实例对外仅 80;App Node 跨机回连需平台/安全组放行 `3306/6379/5002`(仅对 App Node 机器)。

### 4.3 App Node 机

```bash
sudo cp docker/agent-node/agent-node.service /etc/systemd/system/
sudo mkdir -p /etc/agent-node /data/agent-apps /data/dify-storage
sudo chown -R 1001:1001 /data/agent-apps /data/dify-storage
docker pull <内部仓库>/agentforge-app:<tag>
# /etc/agent-node/agent-node.env 关键键(与 §4.2 平台环境变量手工对齐):
AGENT_NODE_ID=node-1
AGENT_NODE_CONTROL_TOKEN=<同平台配置>   # 必填,空则节点拒绝启动
AGENT_NODE_INTERNAL_URL=http://<本机内网IP>:8100
AGENT_APP_IMAGE=<内部仓库>/agentforge-app:<tag>
DB_TYPE=mysql
DB_HOST=<控制面实例内网IP>     # 实例内嵌 mysqld,已 0.0.0.0 监听
DB_PORT=3306
DB_USERNAME=dify
DB_PASSWORD=<同平台配置>
DB_DATABASE=dify
REDIS_HOST=<控制面实例内网IP>
REDIS_PORT=6379
REDIS_PASSWORD=<同平台配置>
PLUGIN_DAEMON_URL=http://<控制面实例内网IP>:5002
PLUGIN_DAEMON_KEY=<同平台配置>
# 凭证解密需与平台同一 SECRET_KEY 体系

sudo systemctl daemon-reload && sudo systemctl enable --now agent-node
```

### 4.4 (备选)自有机器 compose 部署

仍可用:`docker compose -f docker/docker-compose.platform.yaml up -d`(步骤见文件头注释
与 `.env.example`)。compose env 会覆盖镜像内嵌默认值,数据层走外置 db_mysql/redis/weaviate;
镜像内嵌的数据层进程空转(额外占 ~600MB 内存),不影响功能。

## 5. 验收清单

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | 实例状态 | 部署约 2~3 分钟后健康检查转绿 |
| 2 | `ps aux \| grep supervisord` 进程树 | mysqld/redis/weaviate/api/web/worker/beat/plugin_daemon/nginx 均在 |
| 3 | 表总数 | `dify` 138 张 + `dify_plugin` 13 张 |
| 4 | `http://<实例>/install` | 可注册管理员并登录 |
| 5 | 建 App 发消息 | 日志无 ERROR(plugin_daemon 已 migrate 出 13 表) |
| 6 | 知识库检索 | weaviate 有向量写入,返回 chunk 引用 |
| 7 | node 心跳 | 控制面 redis 扫描可见 App Node 节点 |
| 8 | 实例重建(retain 持久卷) | 数据与密钥保持(/app-data/.secrets 未重生成) |

## 6. 已知坑

1. **两个构建任务有先后,但触发频率不同**:任务一(基础镜像)只在升级 mysql/redis/系统依赖时重建;claude-code/weaviate/plugin_daemon 升级只需重跑任务二(应用镜像)。任务二首次构建较长,后续业务提交全部吃任务一的层缓存。
2. **构建机需能拉到外源镜像**:`semitechnologies/weaviate:1.27.0` 与 `langgenius/dify-plugin-daemon:0.6.3-local`(前者走内网镜像代理,后者先手动 push 到内部仓库并把 FROM 改为内部地址——0.6.3-local 是本机构建产物)。
3. **FROM 与平台表单一致性**:根 `Dockerfile` 的 `ARG BASE_IMAGE` 是占位;平台按表单值执行。若基础镜像未含 uv/git/g++(即没走 docker/base.Dockerfile 产物),pydeps 阶段会率先炸,先对齐基础镜像再排查业务错误。
4. **首启耗时不可压缩**:mysql `--initialize-insecure` + 138 表 migration 约 1~3 分钟;健康检查启动延迟必须大于此,否则实例被判失败循环重启。
5. **密钥不回看**:`/app-data/.secrets` 自动生成后不入平台配置;正式使用前把 §4.2 的 6 个键固定到环境变量,否则换实例=全量加密数据不可解密。
6. **分组容器数=1 是硬约束**:多副本下每个实例会自建独立 MySQL/Redis/密钥,数据直接分裂。扩容路径与 compose 时代相同:活跃 App 多了只加 App Node。
7. **App Node 回连端口**:3306/6379/5002 监听 0.0.0.0,必须靠平台安全组只放行 App Node 机器;测试环境接受,生产不可。
8. **plugin_daemon 运行时插件环境**:构建期已 `uv python install 3.12` 预置;个别插件装 PyPI 第三方包时仍需外网/内网 pypi 镜像,遇到时按失败日志处理。
9. **共享失败域**:全部进程同容器,容器崩溃=全站不可用,测试环境可接受;且数据层升级只能跟随镜像整体滚动。
10. **将来回迁 DongDB**:拿到 DDL 权限后,平台环境变量覆盖 `DB_HOST/DB_PORT/DB_USERNAME/DB_PASSWORD`(+`DB_PLUGIN_DATABASE` 并库),内嵌 mysqld 空转可忽略,应用零改动(两链表名零冲突实测过)。

## 7. 数据备份

镜像内 `docker/bin/mysql-backup.sh` 可复用,但平台实例无宿主 cron:
- 短期:手动在实例终端执行 `bash docker/bin/mysql-backup.sh`(产出 `volumes/mysql-backup/`,与持久卷同位置);
- 或依赖平台实例快照;正式化时并到平台定时任务能力。
