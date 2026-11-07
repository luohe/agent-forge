# AgentForge 测试环境部署 Runbook(平台单实例应用 / 全内嵌单容器)

> 状态:已完成(方案定稿,待实测验收)
> 适用:50 人规模测试环境;行云部署(应用管理)直接拉起平台构建的全内嵌单镜像,**部署即完成,无人工建库步骤**
> 前置决策:放弃 DongDB 直连(agent_forge_ndev 账号无 DDL 权限,短期待平台方开通后可平迁,应用层零改动)
>
> 形态说明(2026-11-07 v3):行云部署只有「选镜像→部署」一步,无法执行 compose 数据层步骤,
> 故采用**全内嵌单容器**:mysqld + redis + weaviate + plugin_daemon 与 nginx/api/web/worker/beat
> 同容器由 supervisord 拉起,首启自动初始化(mysql 数据目录、双库、138 表 flask migration、
> 13 表 daemon AutoMigrate)。重资产沉到平台「基础镜像构建」产出的自定义基础镜像
> (`docker/base.Dockerfile`),应用镜像(根 `Dockerfile`)只做薄层重建。
> `docker/docker-compose.platform.yaml` 保留为「自有机器 compose 部署」备选,本 runbook 不展开。

---

## 0. 一览:四步走完

```
① 平台构建基础镜像(docker/base.Dockerfile,低频)
        ↓
② 平台构建应用镜像(根 Dockerfile,基础镜像选①的产物,每次发版)
        ↓
③ 行云部署单实例应用(选②的镜像,配环境变量+健康检查+持久卷)
        ↓
④ App Node 机 systemd 装 agent-node(同镜像,回连控制面实例)
```

| 角色 | 位置 | 跑什么 |
|---|---|---|
| 控制面 | 行云部署实例(分组容器数=1) | 全内嵌单容器:nginx(80)+api+web+worker+beat+mysqld+redis+weaviate+plugin_daemon |
| App Node | 独立机器 8C/16G ≥100G | systemd agent-node + 每 App 一个容器(同镜像,回连控制面实例内网 IP 的 3306/6379/5002) |

---

## 1. 前置准备(一次性,约 20 分钟)

**1.1 把 plugin_daemon 镜像推入内部仓库。** `langgenius/dify-plugin-daemon:0.6.3-local` 是本机构建产物,公共仓库拉不到:

```bash
docker tag langgenius/dify-plugin-daemon:0.6.3-local <内部仓库>/dify-plugin-daemon:0.6.3-local
docker push <内部仓库>/dify-plugin-daemon:0.6.3-local
# 然后把 Dockerfile 里的 FROM langgenius/dify-plugin-daemon:0.6.3-local
# 改成 FROM <内部仓库>/dify-plugin-daemon:0.6.3-local 并提交
```

**1.2 确认构建机镜像代理可达**:`ubuntu22-python3.12-node22-nginx`(平台自带)、`semitechnologies/weaviate:1.27.0`(Docker Hub,若拉不到先推一份到内部仓库并同样改 FROM)。

**1.3 准备 7 个强随机值**(步骤 3 和 4 要用,每组 40 位字母数字,避免 `'`、`\`、`$`):

```bash
for k in SECRET_KEY DB_PASSWORD REDIS_PASSWORD PLUGIN_DAEMON_KEY PLUGIN_DIFY_INNER_API_KEY WEAVIATE_API_KEY AGENT_NODE_CONTROL_TOKEN; do
  echo "$k=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40)"
done
# 输出抄到本地密码管理器;本文不保存明值
```

**1.4 申请资源**:行云部署实例 1 个(建议 8C/16G ≥100G);App Node 机 1 台(可后面再装,首次验收不需要)。

✅ 完成标准:daemon 镜像在内部仓库可查;7 个密钥已生成。

---

## 2. 任务一:基础镜像构建(低频:仅 mysql/redis/系统依赖变更时重跑)

操作位置:**coding.jd.com → 编译构建 → 基础镜像构建**

| 字段 | 值 |
|---|---|
| 源码地址 | `git@coding.jd.com:dong-dify/auto-dify.git` |
| Git 信息 | 部署分支(如 `main`) |
| Dockerfile路径 | **`docker/base.Dockerfile`** |
| 基础镜像 | Intel / `ubuntu22-python3.12-node22-nginx` |

产出:一枚自定义基础镜像(含 mysql-server/redis-server/supervisor/Python 构建工具链,**不含业务资产**),出现在后续任务「自定义基础镜像」下拉列表中。

✅ 完成标准:构建成功,镜像在自定义基础镜像列表可见。
❗ 若在 `apt-get update` 或 `pip install uv` 处失败 → 内网源不通,先找平台方开 apt/pip 代理(见 §7.3)。

---

## 3. 任务二:应用镜像构建(每次发版都跑)

操作位置:**coding.jd.com → 编译构建 → 镜像构建**

| 字段 | 值 |
|---|---|
| 构建方式 | **Dockerfile 构建** |
| 源码地址 | `git@coding.jd.com:dong-dify/auto-dify.git` |
| Git 信息 | 部署分支 |
| Dockerfile路径 | **`Dockerfile`**(仓库根,默认即可) |
| 基础镜像 | **自定义基础镜像 → 步骤 2 的产物** |

tag 建议 `agentforge-app:<branch>-<sha8>`。首次构建较长(claude-code npm 安装、uv python install、nltk/tiktoken 预下载);之后业务提交全部命中缓存,只重跑依赖与代码层。

✅ 完成标准:构建成功,镜像出现在制品库/应用镜像下拉。
❗ 若 FROM 报错找不到基础镜像 → 步骤 2 未完成或下拉没选对(见 §7.3)。

---

## 4. 行云部署控制面实例

操作位置:**行云部署 → 应用管理 → agent工厂(agent-forge) → 部署**

**4.1 部署设置**

| 项 | 值 |
|---|---|
| 镜像/制品包 | 步骤 3 的镜像 |
| 分组容器数 | **1**(硬约束:多实例会各自生成密钥+数据分裂,见 §7.5) |

**4.2 健康检查**(部署风险红条会提示,必须配)

| 项 | 值 |
|---|---|
| 检查方式 | URL 检查 |
| URL | `/health`(nginx 直通 api 健康端点) |
| 启动延迟 | **≥180s**(首启要跑 mysql 初始化+138 表 migration,约 1~3 分钟,见 §7.4) |

**4.3 配置管理 → 环境变量**(7 个,即步骤 1.3 生成的值;密钥只在这里出现一次)

```text
SECRET_KEY=<值1>
DB_PASSWORD=<值2>
REDIS_PASSWORD=<值3>
PLUGIN_DAEMON_KEY=<值4>
PLUGIN_DIFY_INNER_API_KEY=<值5>
WEAVIATE_API_KEY=<值6>
AGENT_NODE_CONTROL_TOKEN=<值7>
```

其余变量(DB_HOST/REDIS_HOST/PLUGIN_DAEMON_URL 等指向 127.0.0.1 的地址)由镜像入口自动兜底,**不要**在平台侧覆盖。不配这 7 个也能起(自动生成落盘 `/app-data/.secrets`),但换实例重建后登录态与加密数据会失效(见 §7.5)。

**4.4 存储(强烈建议)**

持久卷挂载两个目录:`/app-data`(MySQL/Redis/Weaviate 数据 + 自动生成的密钥)和 `/app/api/storage`(上传文件,api 内默认 OPENDAL_FS_ROOT=storage)。不挂载 = 每次部署全新初始化成空系统。

**4.5 网络放行**

- 对外:仅 **80**(平台入口)
- 内部:**3306 / 6379 / 5002** 只对 App Node 机器放行(步骤 5 回连用;安全组/防火墙白名单收口)

✅ 完成标准:部署 2~3 分钟后健康检查转绿;实例终端 `ps aux | grep -c supervisord` 能看到 mysqld/redis/weaviate/api/web/worker/beat/plugin_daemon/nginx 全在;日志出现 `[bootstrap] done`。

---

## 5. App Node 机(可延后,要用 agent runtime 时装)

```bash
sudo cp docker/agent-node/agent-node.service /etc/systemd/system/
sudo mkdir -p /etc/agent-node /data/agent-apps /data/dify-storage
sudo chown -R 1001:1001 /data/agent-apps /data/dify-storage
docker pull <内部仓库>/agentforge-app:<tag>   # 与步骤 3 同产物

# /etc/agent-node/agent-node.env:
AGENT_NODE_ID=node-1
AGENT_NODE_CONTROL_TOKEN=<值7,同步骤 4.3>   # 必填,空则节点拒绝启动
AGENT_NODE_INTERNAL_URL=http://<本机内网IP>:8100
AGENT_APP_IMAGE=<内部仓库>/agentforge-app:<tag>
DB_TYPE=mysql
DB_HOST=<控制面实例内网IP>      # 实例内嵌 mysqld,已 0.0.0.0 监听
DB_PORT=3306
DB_USERNAME=dify
DB_PASSWORD=<值2>
DB_DATABASE=dify
REDIS_HOST=<控制面实例内网IP>
REDIS_PORT=6379
REDIS_PASSWORD=<值3>
PLUGIN_DAEMON_URL=http://<控制面实例内网IP>:5002
PLUGIN_DAEMON_KEY=<值4>

sudo systemctl daemon-reload && sudo systemctl enable --now agent-node
```

✅ 完成标准:`systemctl status agent-node` active;控制面 redis(`redis-cli -a <值3> --scan`)可见节点心跳 key。

---

## 6. 端到端验收

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | 实例健康 | 健康检查 `/health` 转绿 |
| 2 | 表总数 | `mysql -h<实例IP> -udify -p<值2>` 查 `dify` 138 张 + `dify_plugin` 13 张 |
| 3 | `http://<实例>/install` | 可注册管理员并登录 |
| 4 | 建 App 发消息 | 实例日志无 ERROR |
| 5 | 知识库检索 | 上传文档后检索返回 chunk 引用 |
| 6 | node 心跳(若装了步骤 5) | redis 扫描可见节点 |
| 7 | 实例重建(挂了持久卷) | 数据/密钥保留,登录态不丢(/app-data/.secrets 未重生成) |

---

## 7. 已知坑

1. **构建任务有先后,触发频率不同**:任务一只在升级 mysql/redis/系统依赖时重跑;claude-code/weaviate/plugin_daemon 升级只重跑任务二;日常业务发版只重跑任务二+重新部署。
2. **FROM 与平台表单一致性**:根 `Dockerfile` 的 `ARG BASE_IMAGE` 是占位,平台按表单所选基础镜像执行;若基础镜像实际不含 uv/git/g++(没走任务一产物),pydeps 阶段率先炸,先对齐基础镜像再排查业务错误。
3. **构建机外源可达性**:首建最先可能炸在 `apt/pip/npm registry`、`docker.io` 上的 weaviate 镜像、daemon 内部仓库镜像三处,按失败点逐个找平台方开代理/推内部仓库。
4. **首启耗时不可压缩**:mysql `--initialize-insecure` + migration 约 1~3 分钟;健康检查启动延迟小于它会误判失败循环重启。
5. **密钥不回看**:`/app-data/.secrets` 自动生成不入平台;正式使用务必把 7 个键固定到环境变量。分组容器数=1 是硬约束,多副本=数据直接分裂。
6. **App Node 回连端口裸奔依赖安全组**:3306/6379/5002 必须只放行 App Node 机器;生产不可接受此形态。
7. **plugin_daemon 装插件 PyPI 包需外网/内网 pypi 镜像**:构建期已 `uv python install 3.12` 预置解释器,个别插件额外依赖失败时按其日志处理。
8. **共享失败域**:全部进程同容器,容器崩溃=全站不可用;数据层升级只能随镜像整体滚动。测试环境接受,生产需拆分。
9. **将来回迁 DongDB**:拿 DDL 权限后平台环境变量覆盖 `DB_HOST/DB_PORT/DB_USERNAME/DB_PASSWORD`(+ `DB_PLUGIN_DATABASE` 并库,两链表名零冲突实测过),内嵌 mysqld 空转可忽略,应用零改动。
10. **ssrf_proxy 未内嵌**:本仓库 squid 已是「默认放行」语义,内嵌无意义;要出站代理就平台环境变量配 `SSRF_PROXY_HTTP_URL/HTTPS_URL` 指外部代理。

## 8. 数据备份

镜像内 `docker/bin/mysql-backup.sh` 可复用,但平台实例无宿主 cron:短期在实例终端手动跑
(产出 `volumes/mysql-backup/`,需挂持久卷才能保留);正式化时并到平台定时任务/实例快照。

## 附:本方案涉及的仓库资产

| 资产 | 说明 |
|---|---|
| `docker/base.Dockerfile` | 平台「基础镜像构建」入口;只含公共能力 |
| `Dockerfile`(仓库根) | 平台「镜像构建」入口;业务资产+代码薄层 |
| `docker/allinone/` | 入口/supervisord/各 start 脚本/bootstrap/nginx 模板/mysql.cnf |
| `docker/docker-compose.platform.yaml` | 备选:自有机器 compose 部署(数据层外置;镜像 env 默认值被 compose env 覆盖,内嵌数据层空转不干扰) |
