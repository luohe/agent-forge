# AgentForge 测试环境部署 Runbook(平台单实例应用 / 数据层与控制面拆分)

> 状态:v8(2026-11-14,数据层拆分版 + 零自建底座:四镜像直接 FROM 平台系统镜像
> ubuntu22-python3.12-node22-nginx,废弃任务一「基础镜像构建」与 ddks-alarm-base)。
> 依赖镜像已入 Harbor ✅,构建机网络三轮探测完毕 ✅,任务二「镜像构建」待首跑。
> 2026-11-11 变更:Runner 镜像供给从「node 镜像内嵌 rootfs tar + docker import」改为
> 「任务四独立构建 agent-runner 镜像 + 运行期 docker pull」(详见 §5)。同时收录两条运行机
> 实测:hub.is.jd.com 在**运行集群**是内置 mirror(自签占位 CA、匿名可读,≠ 构建机通道,
> 见 §7.17);node 侧模型调用 SSRF fail-closed——模型配置带 api_base 时须经 SSRF 出站
> (地址由控制面 self-config push 下发,否则发消息 422 model_endpoint_unsafe,见 §7.18)。
> 2026-11-10 变更(agent-node-db-decouple 合入 main,aec64a6d):Node 与控制台 DB/存储解耦——
> 节点不再直连 MySQL、不解租户私钥、不配对象存储;注册/凭据下发/工具调用/登录转发全部改走
> console 中继(新增必填 AGENT_NODE_CONTROL_PLANE_URL,空则节点拒绝启动)。
> 2026-11-14 变更(数据层拆分):mysqld/redis/weaviate 从控制面拆出,独立成「数据层」镜像
> `docker/agent-data/`(四角色四镜像)。控制面不再内嵌数据层,连接地址/账号/密码全部由配置文件
> 注入(缺一即启动失败,不再回退 127.0.0.1);建库建号/OSS 恢复移到 agent-data 侧 data-init,
> 控制面只对「外部 MySQL」跑 flask migration。详见 §0/§3/§4/§8。
> 适用:50 人规模测试环境;控制面与数据层各一个行云实例,「部署即完成」。
> 前置决策:放弃 DongDB 直连(agent_forge_ndev 账号无 DDL 权限,短期待平台方开通后可平迁,应用层零改动)
>
> 形态说明:行云部署只有「选镜像→部署」一步,无法执行 compose 数据层步骤,故把数据层
> 单独打包成 `docker/agent-data/` 镜像(mysqld + redis + weaviate + 每日 OSS 备份,
> supervisord 拉起、首启自动初始化数据目录/建库建号/OSS 恢复);控制面 `docker/agent-forge/`
> 镜像只跑 nginx/api/web/worker/beat/plugin_daemon/squid/sshd,首启对「外部 MySQL」跑
> 139 表 flask migration + 13 表 daemon AutoMigrate。数据层与控制面分开部署、分开滚动,
> 控制面重建不再需要前置备份。
> `docker/docker-compose.platform.yaml` 保留为「自有机器 compose 部署」备选,本 runbook 不展开。

---

## 0. 一览:四步走完

```
① 平台「镜像构建」(控制面 APP_IMAGE):docker/agent-forge/Dockerfile,直接 FROM 系统镜像(每次发版)
        ↓
② 平台「镜像构建」(数据层 DATA_IMAGE):docker/agent-data/Dockerfile,直接 FROM 系统镜像(低频,先于控制面部署)
        ↓
③ 行云部署:agent-data 实例(数据层)→ agent-forge 实例(控制面,配置文件注入数据层地址/凭据)
        ↓
④ App Node 机 systemd 起 docker/agent-node/Dockerfile 镜像,按 App 拉起 docker/agent-node/agent-runner.Dockerfile 容器
```

> **镜像拆分(2026-11-14,四角色四镜像)**:数据层(agent-data)从控制面拆出,mysqld/redis/weaviate/
> 每日 OSS 备份独立成镜像;业务隔离(agent-node 每 App 一台机器)+ 减重(控制面剔除 91MB 的
> claude-agent-sdk,不装 claude-code CLI;Preview/Publish 的 Claude 进程均在 agent-node 侧,
> 控制面零 SDK import)。根目录旧 Dockerfile 已删除。

| 角色 | 位置 | 跑什么 |
|---|---|---|
| 数据层 | 行云部署实例(agent-data 分组容器数=1) | mysqld(3306)+redis(6379)+weaviate(8080/50051)+sshd+每日 MySQL→OSS 备份 |
| 控制面 | 行云部署实例(agent-forge 分组容器数=1) | nginx(80)+api+web+worker+beat+plugin_daemon+squid(SSRF 出站代理,127.0.0.1:3128),对「外部 MySQL」跑 migration |
| App Node | 独立机器 8C/16G ≥100G | systemd agent-node + 每 App 一个容器(同镜像,回连数据层实例的 6379 + 控制面实例的 5002/nginx :80 console 中继;db-decouple 后回连不再需要 3306) |

---

## 1. 前置准备(一次性)

**1.1 依赖镜像搬运 ✅ 已完成(2026-11-08)。** 应用镜像的两张外置资产已入 Harbor:

| 内网地址 | 上游(docker.io) | digest |
|---|---|---|
| `hub.is.jd.com/ddks-web-infra/weaviate:1.27.0` | `semitechnologies/weaviate:1.27.0` | `sha256:714706e3…` |
| `hub.is.jd.com/ddks-web-infra/dify-plugin-daemon:0.6.3-local` | `langgenius/dify-plugin-daemon:0.6.3-local`(本机构建产物,公共仓库拉不到) | `sha256:21b15711…` |

依赖镜像版本升级时重新搬运(agentforge-images 仓):

```bash
# crane 通道:绕开 Docker Desktop 缺 JD 企业根 CA 的 x509;凭证临时注入、用完自动清除
HUB_USER=<erp> HUB_PASSWORD=<pwd> ./manage.sh push hub.is.jd.com/ddks-web-infra
./manage.sh verify hub.is.jd.com/ddks-web-infra   # 干跑打印目标名
```

**1.2 构建机网络定论(2026-11-08 三轮平台实测,勿再猜):**

| 通道 | 结论 |
|---|---|
| docker.io(registry-1 / auth / buildkitd 直拉) | ❌ 连接超时,无 mirror;**FROM 公网镜像必死** |
| docker-mirrors.jd.com(MAC) | ❌ `/v2/` 即 404 |
| artifactory.jd.com docker-virtual | ❌ 匿名可拿 token 但无 pull 权限(library/alpine 也 404) |
| d-mirror.jd.com | ❌ 443 连接超时 |
| **hub.is.jd.com** | ✅ 拉 metadata 0.2s;**唯一可靠镜像通道** |
| pypi.org / github.com / raw.githubusercontent.com | ⚠️ 可达但 JD 出网冷拉慢(第十轮 uv sync ~17min 才拉完一部分实锤);github raw 数据才行 |
| registry.npmjs.org | ⚠️ 可达但外网慢链路,全量 1444 包冷拉中途 meta fetch fail(第六轮实锤);已不依赖 |
| **registry.m.jd.com**(npm 内网源) | ✅ meta/detail/tgz 全 200,tarball 自指;**npm/pnpm/npm-g 已统一走它** |
| **mirrors.jd.com/pypi/simple**(pypi 内网源,**无 /web/**) | ✅ 直连 200,3.5MB metadata 2.5s,wheel 583KB/s 稳定;**`uv sync` 三个 Dockerfile 已统一走它(UV_INDEX_URL 默认值)**。⚠ `/pypi/web/simple/` 是浏览器入口,nginx 302 降 http,构建期 uv 会被 redirect 卡住(第十三轮实锤) |
| openaipublic.blob.core.windows.net(tiktoken) | ✅ 可达,真实 BPE 文件 200 |
| mirrors.jd.com/npm | ⚠️ metadata tarball 指针泄露 Nexus 内机名 backend8091(NXDOMAIN),**不可当 registry 用** |

应用镜像已按此定局:FROM 全部指向 Harbor;uv sync 走 pypi 官方源(`--build-arg UV_INDEX_URL=` 兜底);
npm/pnpm/npm-g 统一京东内网源 `registry.m.jd.com`——仓根 `.npmrc` 写死 registry(本地 dev 同源),
webbuild **绕开 corepack**(构建机 corepack=0.16.0 不认识 `COREPACK_NPM_REGISTRY`)改 `npm install -g pnpm@11.17.0`,
agent-runner 的 `npm -g claude-code` 由 `ARG NPM_CONFIG_REGISTRY` 默认值注入 CLI flag。

**1.3 准备 7 个强随机值**(步骤 4 和 5 要用,每组 40 位字母数字,避免 `'`、`\`、`$`):

```bash
for k in SECRET_KEY DB_PASSWORD REDIS_PASSWORD PLUGIN_DAEMON_KEY PLUGIN_DIFY_INNER_API_KEY WEAVIATE_API_KEY AGENT_NODE_CONTROL_TOKEN; do
  echo "$k=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40)"
done
# 输出抄到本地密码管理器;本文不保存明值
```

**1.4 申请资源**:行云部署实例 1 个(建议 8C/16G ≥100G);App Node 机 1 台(可后面再装,首次验收不需要)。

✅ 完成标准:daemon/weaviate 镜像在 Harbor 可查(已完成);7 个密钥已生成。

---

## 2. 任务一:基础镜像构建 ⛔ 已废弃(2026-11-14)

原方案:经「基础镜像构建」把系统镜像 `ubuntu22-python3.12-node22-nginx` 叠加工具链/uv/运行库/
squid/mysql 客户端等,产出自定义底座 `ddks-alarm-base`,再由任务二/三/四的应用镜像 FROM 之。

现方案(零自建底座):四个应用镜像 `docker/agent-forge`、`docker/agent-data`、`docker/agent-node`、
`docker/agent-node/agent-runner.Dockerfile` 的 Dockerfile **直接写死 FROM** 系统镜像
`hub.is.jd.com/ddks-web-infra/ubuntu22-python3.12-node22-nginx:ubuntu22-python3.12-node22-nginx`,
原底座叠加的包按阶段内联自装(apt 源先切 mirrors.jd.com)。`agentforge-images` 仓根 `Dockerfile`
与本仓 `docker/base.Dockerfile` 均已删除,任务一不再执行。

---

## 3. 任务二:应用镜像构建(每次发版都跑)

操作位置:**行云部署 → ddks-alarm 应用 → 编译构建 → 镜像构建 → 新增构建任务**

⚠️ **前置卡点:源码地址是应用级绑定**(表单注明"去应用详情-基本信息处修改")。
ddks-alarm 应用当前绑的是任务一时配的 `agentforge-images` 仓;构建本仓代码前
需把应用源码地址切到 **`git@coding.jd.com:auto-agent/agent-forge.git`**
(对报警小助手存量构建任务有影响,其 build 已停更、切回也容易;或经应用负责人确认后操作)。

| 字段 | 值 |
|---|---|
| 构建方式 | **Dockerfile 构建** |
| Git 信息 | 部署分支(如 `main`) |
| Dockerfile路径 | **`docker/agent-forge/Dockerfile`**(2026-11-09 角色目录收敛后的路径,勿填根路径) |
| 基础镜像 | **系统基础镜像 → `ubuntu22-python3.12-node22-nginx`(Intel;与 Dockerfile 写死 FROM 一致,勿再选自定义底座 ddks-alarm-base)** |

构建期外网资产已全探测(2026-11-08):pypi 官方源 200、claude-code tarball 200、
nltk 数据(raw.githubusercontent.com)200、tiktoken(Azure blob)200、
uv python install 的 github release 下载链通;**npm 链路已切内网 registry.m.jd.com**
(仓根 `.npmrc` + Dockerfile 同口径,本机 `--frozen-lockfile` 同源验证通过) → **预期无已知死点**。
首次构建较长(claude-code 全局安装、uv python install 3.12、nltk/tiktoken 预下载);
之后业务提交全部命中缓存,只重跑依赖与代码层。

✅ 完成标准:构建成功,镜像出现在制品库/应用镜像下拉。
❗ 若 FROM 报错找不到基础镜像 → 表单「基础镜像」没选 `ubuntu22-python3.12-node22-nginx`(或误选成了已废弃的 ddks-alarm-base)。

### 3.1 数据层镜像构建(agent-data,低频)

与任务二同应用、同「镜像构建」入口,仅 Dockerfile 路径与用途不同;数据层不随业务发版,
只在 mysql/redis/weaviate 版本或数据运维脚本变化时重建。**先于控制面部署**(控制面启动
要连它的 MySQL)。

| 字段 | 值 |
|---|---|
| 构建方式 | **Dockerfile 构建** |
| Git 信息 | 部署分支(如 `main`) |
| Dockerfile路径 | **`docker/agent-data/Dockerfile`** |
| 基础镜像 | **系统基础镜像 → `ubuntu22-python3.12-node22-nginx`(Intel;与 Dockerfile 写死 FROM 一致,勿再选自定义底座 ddks-alarm-base)** |

内含:mysqld(3306)+redis(6379)+weaviate(8080/50051)+sshd+每日 MySQL→OSS 备份,
以及独立 boto3 venv(`/opt/oss-tools/venv`,备份/恢复脚本用,见 §8)。产物单独命名,
与控制面 APP_IMAGE 分开选镜像部署。
数据全部落 **数据目录根 `APP_DATA_DIR`(默认 `/export/app-data`,平台工作区;行云配置文件可覆盖)**,
mysql/redis/weaviate/日志/就绪标记统一铺其下。健康检查另配:**URL 检查 `/health`(:80,
全数据服务就绪后才开始监听,转绿=数据层真正就绪;启动延迟 ≥180s,见 §7.4 坑 #4)**。

---

## 4. 行云部署控制面实例

操作位置:**行云部署 → ddks-alarm 应用 → agent-forge 分组 → 部署**

分组 `agent-forge`(预(临) agent工厂)已建好,与报警小助手在用的 `alarm-java` 分组隔离。
现状实测(2026-11-08):**零实例待部署;基本配置已填、全部符合方案;环境变量/配置文件均为空白。**

**4.1 基本配置(已填好,实测值,无需改动)**

| 项 | 实测值 | 核对 |
|---|---|---|
| 规格参数 | 8c16g(8C16384Mi) | ✅ 与建议一致 |
| CPU型号 | 不指定型号 | ✅ |
| 磁盘 | SAS / 50G | ⚠️ 容器本地盘;50G 测试环境够用,数据落持久卷(见 4.5) |
| GPU | 不使用GPU | ✅ |
| 容器数量 | **1** | ✅ 硬约束(多实例密钥+数据分裂,见 §7.5) |
| 集群 | 润惠云一区 | ✅ |
| zone | default_metal_amd | ✅ |

部署动作:实例状态页「部署」→ 选步骤 3 的镜像 → 滚动部署(或指定 IP 部署)。

**4.2 健康检查**(部署风险红条会提示,必须配)

| 项 | 值 |
|---|---|
| 检查方式 | URL 检查 |
| URL | `/health`(nginx 直通 api 健康端点) |
| 启动延迟 | **≥180s**(首启要等数据层就绪 + 对「外部 MySQL」跑 139 表 migration,约 1~3 分钟,见 §7.4) |

**4.3 配置管理 → 配置文件(主入口,2026-11-09 定稿)**

「新增配置文件」:路径 **`/etc/agentforge/env`**,内容批量贴入以下 21 行
(7 个密钥即 §1.3 生成的值,密钥只在这里出现一次;OSS 6 条的选用说明见 §4.7)。
仓内同名示例 `docker/agent-forge/.env.example` = 此块 + 收敛调优项注释附录,改动两处一并改:

```text
# --- 密钥(§1.3 生成;DB/REDIS/WEAVIATE 三把与数据层 agent-data 配置文件同值) ---
SECRET_KEY=<值1>
DB_PASSWORD=<值2>
REDIS_PASSWORD=<值3>
PLUGIN_DAEMON_KEY=<值4>
PLUGIN_DIFY_INNER_API_KEY=<值5>
WEAVIATE_API_KEY=<值6>
AGENT_NODE_CONTROL_TOKEN=<值7>
# --- 数据层连接(agent-data 独立实例;先按实例内网 IP,后改内网 LB/域名;缺一启动失败) ---
DB_HOST=<agent-data域名或IP>
DB_PORT=3306
REDIS_HOST=<agent-data域名或IP>
REDIS_PORT=6379
WEAVIATE_ENDPOINT=http://<agent-data域名或IP>:8080
WEAVIATE_GRPC_ENDPOINT=grpc://<agent-data域名或IP>:50051
# --- 对象存储(§4.7;独享桶 agent-forge,对象落桶顶层,不设前缀) ---
STORAGE_TYPE=jdcloud-oss
JDCLOUD_OSS_BUCKET_NAME=agent-forge
JDCLOUD_OSS_REGION=cn-north-1
JDCLOUD_OSS_ENDPOINT=https://s3-internal.cn-north-1.jdcloud-oss.com
JDCLOUD_OSS_ACCESS_KEY=<京东云AK>
JDCLOUD_OSS_SECRET_KEY=<京东云SK>
# --- squid 对 node 开放监听(node 的 SSRF 出站经 self-config push 下发;4.6 放行 3128,见 §7.18) ---
SSRF_HTTP_PORT=0.0.0.0:3128
# 下发给 node 的 SSRF 出站地址(可选):不填自动取本机 IP 派生 http://<本机IP>:3128;
# node 经 LB/域名访问控制面时须显式配成 http://<控制面域名或IP>:3128
#AGENT_NODE_SSRF_PROXY_URL=http://<控制面域名或IP>:3128
# --- Workspace 灾难备份(与 SSRF 同样经 push 下发;控制面统一开关,默认 OFF) ---
AGENT_NODE_WORKSPACE_BACKUP_ENABLED=true
# 间隔秒(默认 86400)/保留份数(默认 3)/保留天数(默认 7)/单个快照上限字节(默认 10GiB);default即终值一般不动
#AGENT_NODE_WORKSPACE_BACKUP_INTERVAL_SECONDS=86400
#AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT=3
#AGENT_NODE_WORKSPACE_BACKUP_RETENTION_DAYS=7
#AGENT_NODE_WORKSPACE_BACKUP_MAX_BYTES=10737418240
# --- 插件集市直连(前端浏览器直接访问官方集市 marketplace.dify.ai,见 §7.24) ---
NEXT_PUBLIC_MARKETPLACE_API_PREFIX=https://marketplace.dify.ai/api/v1
# --- JD SSO 登录(可选;四元组缺一视同未开启,登录页隐藏 JD 登录按钮回退邮箱登录;
#     AppKey/AppToken 走 JoyID 开放平台申请,APP_URL 见 §7.20) ---
#JD_SSO_ENABLED=true
#JD_SSO_KEY=<JoyID AppKey>
#JD_SSO_TOKEN=<JoyID AppToken>
#JD_SSO_APP_URL=http://ssa.jd.local
```

机制(loader `docker/agent-forge/load-env-file.sh`,控制面/数据层/node 入口与备份/恢复脚本共用):
文件只补「环境变量页未设置」的键 → 优先级 **env KV > 配置文件 > 镜像默认**。
数据层外置后(2026-11-14),DB_*/REDIS_*/WEAVIATE_* 连接项**必须**显式配置(缺一 entrypoint
直接启动失败,不再回退 127.0.0.1 内嵌);仅 SECRET_KEY/PLUGIN_DAEMON_KEY/PLUGIN_DIFY_INNER_API_KEY
仍由 entrypoint 自动生成落盘 `/app-data/.secrets`(有持久卷时跨重建保持)。
「环境变量」页留作临时覆盖通道,不要常态双写。
书写规则(loader 刻意朴素):纯 `KEY=VALUE`,不加引号、值两侧不留空格、不写行内注释
(`#` 开头的整行注释与空行已被忽略);密钥按 §1.3 约定纯字母数字,无需转义。

**数据层 agent-data 另需一份配置文件**(路径同 `/etc/agentforge/env`,内容见
`docker/agent-data/.env.example`):只含 DB_PASSWORD/REDIS_PASSWORD/WEAVIATE_API_KEY
三把密钥(与控制面同值)+ JDCLOUD_OSS_*(备份/恢复用)。数据层缺这三把密钥同样启动失败,
不会像旧版那样自动生成。

**4.4 编排配置**:supervisord / nginx 配置已打进镜像(`docker/agent-forge/*`;mysql/redis/weaviate
编排在 `docker/agent-data/*`),默认**无需**平台侧再挂;
运维钩子(`start_after.sh` 类)如有需要再加配置文件(勿占用 `/etc/agentforge/env` 这个业务配置入口)。

**4.5 存储(强烈建议)**

控制面持久卷挂载:`/app-data`(自动生成的 3 个密钥
SECRET_KEY/PLUGIN_DAEMON_KEY/PLUGIN_DIFY_INNER_API_KEY)和 `/app/api/storage`(上传文件,
api 内默认 OPENDAL_FS_ROOT=storage)。插件守护进程的包、图标和沙箱目录写在
`/export/plugin_daemon`,各程序日志写在 `/export/logs`:这是平台提供的观测目录,不是持久卷。
插件目录重建后由 plugin_runtime_reconcile 写回。
MySQL/Redis/Weaviate 数据已移到数据层 agent-data
的数据目录根 `APP_DATA_DIR`(默认 `/export/app-data`,持久卷挂这个根;不挂 = 数据层每次重建全新初始化成空系统)。
控制面不挂 `/app-data` = 换实例重建后自动生成的 3 个密钥变化(登录态/加密数据失效),
但业务数据在数据层不受影响。

**4.6 网络放行**

- 对外:仅 **80**(平台入口;再经 NP负载/负载均衡绑访问入口)。**db-decouple 后 :80 同时是 App Node 的 console 中继入口**(`/console/api/agent-nodes/*`,CONTROL_TOKEN Bearer 鉴权),node 机器必须可达
- 内部(控制面实例):**5002 / 3128** 只对 App Node 机器放行(步骤 5 回连用;安全组/防火墙白名单收口;**3128 = squid**,配合 §4.3 `SSRF_HTTP_PORT=0.0.0.0:3128` 与 `AGENT_NODE_SSRF_PROXY_URL`(self-config push 下发),node 侧模型调 api_base 端点的出网全经它,见 §7.18)
- 内部(数据层 agent-data 实例):**3306 / 8080 / 50051** 只对控制面实例放行;**6379** 对控制面实例 + App Node 机器放行(node 心跳连的是数据层 redis,见 §5.1)
- 出网:`s3-internal.<region>.jdcloud-oss.com` 内网接入点(选京东云 OSS 存储时,见 4.7;**console 组 + 数据层组都需要**:api 文件存储走 console,备份/恢复走数据层)
- 出网:`marketplace.dify.ai:443`(插件集市,见 §7.24;api 侧拉 manifest/pkg 直连它,**不经 squid**;**仅 console 组需要**;前端集市浏览是用户浏览器直连 marketplace.dify.ai,属用户终端网络,不在本放行清单)

**4.7 对象存储(京东云 OSS,2026-11-09 定稿,取代 `/app/api/storage` 持久卷)**

文件态(上传文件/知识库源文档/`privkeys/<tenant>/` RSA 私钥)不落本地卷,
走 `jdcloud-oss` 驱动(代码原生支持,boto3 S3 兼容协议);**仅 console 组配置**——
db-decouple 后 node 不再解密租户凭据(凭据由 console 解密后经 CONTROL_TOKEN 通道下发),
privkeys 跨实例同步问题一并消失。桶用独享桶 **agent-forge**,对象直接落桶顶层
(`privkeys/`、`mysql-backup/` 等按目录自组织,不设 `JDCLOUD_OSS_PATH`);桶侧已授
`s3:DeleteObject`(2026-11-14 收口,见 §7.14),删除/轮替直接生效。所需的 6 条 KV 已并入
console 配置文件(§4.3 的内容块里已列出)与数据层配置文件(备份/恢复用),此处不再单独维护;
node 侧 db-decouple 后不配存储。

OSS 接不了的运行态(继续本地卷):MySQL/Weaviate 数据、node `/data/agent-apps`
(App 工作区与 Claude transcript,runner 容器 bind-mount 需 POSIX)、`/var/lib/docker`。

✅ 完成标准:先部署数据层 agent-data(日志出现 `[data-init] done`,其 `/health` 转绿 =
建库建号+OSS 恢复+redis/weaviate 全就绪),再部署控制面;
2~3 分钟后控制面健康检查转绿;控制面实例「终端」里 `ps aux` 能看到
api/web/worker/beat/plugin_daemon/nginx/supervisord(不含 mysqld/redis/weaviate,那些在
数据层实例);日志出现 `[bootstrap] done`。
实例排障通道:实例行操作 = 目录 / 日志 / 终端。

---

## 5. App Node 分组(行云 DinD 形态,2026-11-09 定稿)

行云独立申请的 `agent-node` 分组,无宿主 docker.sock → 镜像内自带 Docker(DinD)。
Runner 镜像供给(2026-11-11 pull 化,取代「rootfs 内嵌 + docker import」):
- **任务四(镜像构建)**:`docker/agent-node/agent-runner.Dockerfile` 独立构建 runner 镜像,
  产物 tag(`hub.is.jd.com/ddks-web-infra/ddks-alarm:<tag>`)从构建记录抄进 node 配置文件
  的 `AGENT_RUNNER_PULL_IMAGE`(§5.1)。**部署任务三(node)时下拉选镜像别选错:**
  node 用任务三产物,runner tag 只进配置文件,不进部署下拉
- **任务三(node 镜像)**:`docker/agent-node/Dockerfile`,路径同前;
  镜像内不再打包 runner rootfs,减重数 GB
- 容器启动:`supervisord → dockerd(--insecure-registry=hub.is.jd.com)
  → runner-import(docker pull + retag)→ agent-node` 依次拉起;
  运行集群的 hub.is.jd.com 是内置 mirror(自签占位 CA、匿名可读,见 §7.17),
  TLS 豁免由 `--insecure-registry` 定向放开,不影响其他 registry 校验

### 5.1 配置文件(2026-11-09 定稿:配置文件单一入口,与 console 同机制)

「新增配置文件」:路径 **`/etc/agentforge/env`**(与 §4.3 共用同一个 loader
`docker/agent-forge/load-env-file.sh`;优先级同样 env KV > 配置文件 > 兜底派生),
内容贴入以下 6 个 KV。仓内同名示例 `docker/agent-node/.env.example` = 此块 + 收敛调优项注释附录,改动两处一并改:

```text
# --- 节点身份(必须显式固定,不吃 hostname 兜底,理由见下) ---
AGENT_NODE_PHYSICAL_ID=node-1
# --- 回连(数据层 redis;建议绑内网 LB,迁址只改 LB 后端) ---
# plugin_daemon / SSRF 出站地址已改控制面 env + self-config push 下发,不再进 node 配置
REDIS_HOST=<agent-data域名或IP>
REDIS_PASSWORD=<值3>
# --- console 中继(必填,空则节点拒绝启动;注册/凭据绑定拉取/工具调用/登录转发全走它) ---
# 经 nginx :80 直通 /console/api,无需单独对 node 放 api :5001;末尾不带路径
AGENT_NODE_CONTROL_PLANE_URL=http://<控制面域名或IP>
# --- 控制通道(必填,空则节点拒绝启动;与 §4.3 同一个值7) ---
AGENT_NODE_CONTROL_TOKEN=<值7>
# --- Runner 镜像供给(2026-11-11 pull 化;runner 内容变更时重建任务四并更新此行) ---
AGENT_RUNNER_PULL_IMAGE=hub.is.jd.com/ddks-web-infra/ddks-alarm:<任务四产物tag>
```

**Workspace 灾难备份不用在本文件配**:现在走控制面 self-config push 下发
(storage_type/oss_*/workspace_backup_* 一并下),只需把 §4.3 的
`AGENT_NODE_WORKSPACE_BACKUP_ENABLED=true` 打开即可;node 端 env 里的
`AGENT_NODE_WORKSPACE_BACKUP_*` 和 `JDCLOUD_OSS_*` 已成 fallback-only,
cloud 线上不用配置。

(REDIS_PORT 默认即 6379 不写。**db-decouple(2026-11-10,v5)起 DB_*/STORAGE 类键
整组移除**:节点不再直连控制面 MySQL(注册/凭据/工具调用/登录转发走 CONTROL_PLANE_URL
中继)、不再解密租户私钥(不配对象存储、不挂 privkeys),环境里的残留旧值应清理,
尤其含 DB 密码的)书写规则同 §4.3。**自愈保留**:`AGENT_NODE_INTERNAL_URL`
**不进文件**,由 entrypoint 取容器自身 IP 实时计算 —— 行云重建换 IP 后注册 upsert
自动刷 nodes 表,零人工;若分组绑了内网 LB(:8100),才把
`AGENT_NODE_INTERNAL_URL=http://<node域名>:8100` 写进文件覆盖派生。
**`AGENT_NODE_PHYSICAL_ID` 必须显式固定**(entrypoint 的 hostname 兜底只作本地便利):
它是未绑定前心跳/资源池的物理身份、绑定后逻辑节点↔物理机的绑定锚点(`nodes.physical_node_id`),
hostname 兜底在行云实例序号变化(00002→00003)时会凭空换新物理身份 —— 旧物理节点
僵尸 ONLINE、原逻辑节点绑定仍指向死地址,名下 App 实例不会被失效清理,发消息照调旧地址打空气。

### 5.2 部署与健康

- 镜像:任务三(`docker/agent-node/Dockerfile`)制品 `hub.is.jd.com/ddks-web-infra/ddks-alarm:<tag>`;
  **runner tag(任务四产物)不进部署下拉**,它只走 §5.1 的 `AGENT_RUNNER_PULL_IMAGE`
- 健康检查:`http://127.0.0.1:80/health`(supervisord 独立 health-server,就绪语义:
  等 `runner-ok` marker + agent_node `:8100/health` 都就绪后才监听,**转绿=节点可承接 App**;
  冷启动 import 窗口内 :80 无人监听,须配足启动延迟 + 失败阈值,见 §7 坑 #4 同款)
- 平台终端:sshd 已在镜像内(EXPOSE 22)

✅ 完成标准:行云「日志」页出现 `[import-runner] pull … → agentforge-runner:local`
(挂了 `/var/lib/docker` 卷的重启则显示「已存在,跳过」,秒过);
`:8100/health` 200;控制面 redis(`redis-cli -a <值3> --scan`)可见节点心跳 key。

❗ 遗留(部署走通后再做):本地持久卷 `/var/lib/docker`、`/data/agent-apps`(node;挂了卷的分组容器数必须=1)。
privkeys/上传文件只存在于控制面侧 OSS(见 §4.7);db-decouple 后 node 无存储同步诉求。

**发布顺序(db-decouple 后的硬约束)**:console 实例先升级(提供 `/console/api/agent-nodes/*`
注册/绑定/中继端点),确认 `/health` 绿、且新栈能注册成功后再滚动 node——node 启动即向
CONTROL_PLANE_URL 注册,旧版 console 无此端点会导致节点起不来。反方向(node 先升)
更不成立:新 node 无 DB_* 兜底,连注册都过不去。

---

## 6. 端到端验收

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | 实例健康 | 健康检查 `/health` 转绿 |
| 2 | 表总数 | `mysql -h<agent-data实例IP> -udify -p<值2>` 查 `dify` 139 张 + `dify_plugin` 13 张 |
| 3 | `http://<实例>/install` | 可注册管理员并登录 |
| 4 | 建 App 发消息 | 实例日志无 ERROR |
| 5 | 知识库检索 | 上传文档后检索返回 chunk 引用 |
| 6 | node 心跳(若装了步骤 5) | redis 扫描可见节点 |
| 7 | 实例重建(挂了持久卷) | 数据层数据/控制面登录态保留(三把自动生成密钥在控制面持久卷,/app-data/.secrets 未重生成) |

---

## 7. 已知坑

1. **构建任务有先后,触发频率不同**:任务二(控制面)/任务三(node)/任务四(runner)/数据层(§3.1)各按需重跑;系统依赖(apt 包)变化直接改对应 Dockerfile 的内联 install 并重跑该任务;claude-code/weaviate/plugin_daemon 升级重跑任务二;日常业务发版只重跑任务二+重新部署。
2. **FROM 与平台表单一致性**:四个应用 Dockerfile 已把 FROM **写死**为系统镜像 `ubuntu22-python3.12-node22-nginx`(不再用 ARG BASE_IMAGE 占位)。若「镜像构建」表单仍有「基础镜像」字段且会覆盖 FROM,选「系统基础镜像 → ubuntu22-python3.12-node22-nginx」;若表单只认写死 FROM,该字段可忽略。切勿再选已废弃的自定义底座 ddks-alarm-base。uv/git/g++ 等已由各 Dockerfile 阶段内联自装(apt 源先切 mirrors.jd.com),不依赖任何自定义底座。
3. **构建机网络定论(2026-11-08 实测,取代旧版猜测)**:docker.io 系全死(buildkitd 直拉也超时),依赖镜像必须 Harbor 化;pypi/github/Azure blob 官方源直连全通,默认走官方源;**npm 已统一切换内网源 `registry.m.jd.com`**(仓根 `.npmrc` + Dockerfile `NPM_CONFIG_REGISTRY` 同口径),不再依赖 npmjs 外网慢链路;**构建机 base 镜像 corepack=0.16.0 老版本不认识 `COREPACK_NPM_REGISTRY`(0.20+ 才支持)→ 已彻底绕开 corepack,webbuild 直接 `npm install -g pnpm@11.17.0` 与 package.json packageManager 同版**(第八轮实锤);**pnpm 11 供应链 policy(pnpm-workspace.yaml 的 `minimumReleaseAge`/`trustPolicy`/`resolutionMode=time-based`)cold install 时要读 npm metadata 逐版本 `time` 字段,京东内网源把该字段裁掉报 `TRUST_DOWNGRADE` → freeze 装时已加 `--trust-lockfile` 直接信任仓内已提交的 lockfile**(第九轮实锤);`mirrors.jd.com/npm` 因 Nexus 后端机名泄露不可当 registry;`uv install.sh` 内部走 github 曾 504,基础镜像里 uv 一律 pip3 安装;本机 Docker Desktop 缺 JD 企业根 CA,推 Harbor 用 crane 通道。**devEngines.runtime 触发 pnpm 拉 node 二进制时默认走 nodejs.org,构建机连通性抽奖(2026-11-09 两度 ETIMEDOUT)→ 已在 webbuild 阶段容器内 `.npmrc` 写入 `node-mirror:release=https://npm.m.jd.com/mirrors/node/`(目录结构与 nodejs.org/download/release 同构,tarball+SHASUMS 实测 200),engines 门禁语义保留**。
4. **首启耗时不可压缩**:数据层 mysql `--initialize-insecure`(agent-data 实例)+ 控制面 migration 各约 1~3 分钟;健康检查启动延迟小于它会误判失败循环重启。数据层健康端点与之配套:`/app/bin/health-server.py` 等 `.data-init-ok` 落地 + redis/weaviate 可连后**才** bind :80/health(supervisord [program:health] 托管,就绪判据是静态的,语义=「启动完成」而非持续 liveness,与控制面 nginx :80/health 同路径但语义不同)。
5. **密钥不回看**:DB_PASSWORD/REDIS_PASSWORD/WEAVIATE_API_KEY 三把现已**必须**显式配置(数据层外置后不再自动生成,缺一启动失败);仅 SECRET_KEY/PLUGIN_DAEMON_KEY/PLUGIN_DIFY_INNER_API_KEY 仍由 `/app-data/.secrets` 自动生成(有持久卷时跨重建保持,无卷则换实例变化,登录态/加密数据失效)。数据层 agent-data 容器数=1 是硬约束(单 MySQL/Redis/Weaviate);控制面也先按 1 跑。
6. **App Node 回连端口裸奔依赖安全组**:6379(数据层 redis)必须放行**控制面实例**(api/worker/bootstrap 全走它)和 App Node 机器(node 心跳);5002(控制面 plugin_daemon)只放行 App Node 机器;3306/8080/50051 只放行控制面实例;node 另经 :80 调 console `/console/api/agent-nodes/*`(CONTROL_TOKEN 鉴权),该面与 web 同源不宜只对 node 缩白名单,靠 token 强度兜底。生产不可接受此形态。⚠ 本坑早期版本误写"6379 必须**只放行 App Node 机器**"(与 §4.6 矛盾);2026-11-14 排查 console 卡 bootstrap redis 门时一并修正——当日失败的**真因是 redis-cli 连写参数语法**(见坑 #25),与安全组无关,但且本节放行口径仍以此修正版为准。
7. **plugin_daemon 装插件 PyPI 包需外网/内网 pypi 镜像**:构建期已 `uv python install 3.12` 预置解释器,个别插件额外依赖失败时按其日志处理。
8. **共享失败域(已拆分,2026-11-14)**:数据层(agent-data)已从控制面拆出,两容器独立滚动、控制面重建不再连带数据层(数据层无需前置备份);但数据层单实例仍是单点,测试环境接受。
9. **将来回迁 DongDB**:拿 DDL 权限后把 `DB_HOST/DB_PORT/DB_USERNAME/DB_PASSWORD`(+ `DB_PLUGIN_DATABASE` 并库,两链表名零冲突实测过)改写成 DongDB 连接即可,应用零改动(数据层外置后本就靠配置文件注入,改一行地址的事)。
10. **squid 已内嵌(SSRF 出站代理)**:容器内 supervisord 拉起 squid,监听 `127.0.0.1:3128`,api/worker/beat 出站统一经此;入口已兜底 `SSRF_PROXY_HTTP_URL/HTTPS_URL=http://127.0.0.1:3128`,无需平台侧配置(除非要指向外部代理或让 App Node 跨机复用,此时设 `SSRF_HTTP_PORT=0.0.0.0:3128` 并放行 3128)。squid 为「默认放行」语义,不做二次 SSRF 拦截。
11. **分组隔离**:`alarm-java` 分组跑着报警小助手存量容器(2026-04 老镜像),AgentForge 用独立的 `agent-forge` 分组(已建);别往 alarm-java 里部署,会顶掉别人的服务。
12. **源码地址应用级绑定**:改 ddks-alarm 基本信息里的源码地址会切换该应用**全部**构建任务的拉码仓,动之前确认存量任务情况。
13. **京东云 OSS × boto3 校验和(2026-11-09 实测)**:boto3≥1.36 默认启用弹性校验和,PutObject 会带 `x-amz-trailer` 头,京东云 OSS 回 `NotImplemented`(仓内 boto3 起步 1.43,必踩);仓内三处 client 已全部回退为 `when_required` 口径(备份/恢复脚本 env 项 + `jdcloud_oss_storage.py` 的 Config)。配套两坑:AK/SK 无效时报 `InvalidAccessKeyId`(loader 哨兵只判非空,占位符 `<...>` 也会放行);首启恢复失败 → data-init 非零且 `autorestart=false` 不再拉起、marker 不落、控制面连不上库起不来 —— 修好 env 后**必须重启/重建实例**,不会自愈。mysqldump 另有 PROCESS 权限噪声,已用 `--no-tablespaces` 消掉。
14. **agent-forge 独享桶与删权限(2026-11-14 已收口)**:桶为独享桶 **agent-forge**,对象直接落桶顶层(`privkeys/`、`mysql-backup/` 等按目录自组织,不设 `JDCLOUD_OSS_PATH`)。桶侧原只授读/写、DeleteObject 一律 403,曾做两处降级兜底(备份轮替只增不减、`jdcloud_oss_storage.py` 的 `delete()` 对 403 记 warning 视为成功);**2026-11-14 桶侧已补授 `s3:DeleteObject`,两个降级分支已回滚为直删**(备份轮替 `s3.delete_object` 直删、存储驱动 `delete()` 失败即抛)。遗留动作:按目录批量清孤儿对象、顺手清调试残留 `.ak-probe*`。
15. **weaviate memberlist 无私网 IP(2026-11-09 实测)**:行云容器 IP 若在 11.x 段(非 RFC1918 私网段),weaviate 自动探测 advertise 地址报 `No private IP address found`,三次重试后 FATAL、向量库整个起不来(但 `/health` 不会因此变红,知识库写入/检索才暴雷)。`start-weaviate.sh` 已改为默认取容器自身 IP(`hostname -i`)显式作 `CLUSTER_HOSTNAME`,取不到退 `127.0.0.1`;仍可经 `WEAVIATE_CLUSTER_HOSTNAME` env 覆盖。是否发作取决于重建后 pod 分到的网段,属部署运气,勿以一次启动成功论安危。
16. **mysql 客户端调脚本别带 `--no-defaults`(2026-11-10 实测)**:该 flag 必须严格放 argv[1](连 `ping` 一类 command 之前),放任何其他位置都会被 CLI 解析层报 `unknown option` 直接退出(实测把它放在 `ping` 后、其他参数前同样被拒)。备份脚本曾因此**每日静默失败**(就绪循环 ping 被拒→空等 240s→放弃,全程无指向性报错),桶里一份备份都没有。镜像内 mysql 配置文件只有 `[mysqld]` 组、客户端本就不读,flag 纯多余,**最终修法是从 mysql-backup-oss.sh 全部删除**。教训:防御性参数也要拿真二进制跑一遍再上线。配套观察:`supervisorctl status` 在本镜像**永远不可用**(conf 刻意不开 unix_http_server socket,全部输出去 pid1 stdout → 行云「日志」页),别拿它当编排健康探针,用 `ps aux` + 日志页。
17. **运行集群的 hub.is.jd.com ≠ 构建机通道(2026-11-11 实测,forge 容器内 curl 验证)**:运行集群 pod 解析 hub.is.jd.com 到集群内置 mirror(nginx 前置),证书是**自签占位 CA**(subject CN=www.jd.com / issuer CN=example.ca.com)、**匿名可读**(GET `/v2/` 200、manifest 无凭证 200,含 OCI media type)、`:80` 关闭。判 docker 可用性以匿名 manifest pull 为准,别因 `curl -sI` 静默空输出误判。DinD dockerd 已加 `--insecure-registry=hub.is.jd.com` 定向豁免(runner pull 走它);**构建机**的 Hub 是另一条链路(§1.2 通道表),两边结论互不迁移。
18. **node 侧模型调用 SSRF fail-closed——发消息 422 `model_endpoint_unsafe`(2026-11-11 实测)**:模型配置只要带自定义 `api_base`,node 模型代理(`:8110` → litellm 适配)就要求 SSRF 代理已配置(`is_ssrf_proxy_configured()`),否则直接 422 拒发(非网络问题)。修法:console 侧 `SSRF_HTTP_PORT=0.0.0.0:3128`(squid 对 node 开放)+ 控制面经 self-config push 下发 node 出站地址(默认自动取本机 IP 派生 `http://<本机IP>:3128`;node 经 LB/域名访问控制面时显式配 `AGENT_NODE_SSRF_PROXY_URL=http://<控制面>:3128`;节点 env 不再配 `SSRF_PROXY_*`,见 §5.1)+ 安全组放行 3128(§4.3/§4.6)。纯主机名裸公网域名 api_base 在 console 绑定拉取校验时也会经 `validate_outbound_url` 拦非全局 IP 字面量,属控制台绑定阶段,两边语义一致。
19. **runner pull 供给链的 tag 同步(2026-11-11 pull 化新增)**:任务四产物 tag 变更后必须两处同步——① 行云 node 配置文件 `AGENT_RUNNER_PULL_IMAGE` 换 tag;② 任务三(node 镜像)重建部署(没挂 `/var/lib/docker` 卷时每次重建都重 pull,挂卷则仅新建/重置实例时生效;本地 dev 不受影响,先 `docker build -f docker/agent-node/agent-runner.Dockerfile -t agentforge-runner:local .`)。任务四没构建或 env 未配时 node 启动卡在 runner-import,agent-node 不起——先看行云「日志」页 `[import-runner]` 行。
20. **JD SSO 登录「本地有、行云无」= 四元组缺一(2026-11-11 实踩)**:登录页 JD 按钮由后端 system_features 按四元组判定(`JD_SSO_ENABLED`+`JD_SSO_KEY`+`JD_SSO_TOKEN`+`JD_SSO_APP_URL` 缺一不可,缺一视同未开启并回退邮箱登录,**服务照常启动无报错**)。行云实例只读 `/etc/agentforge/env`,模板漏配这 4 行即表现为你看到的现象;改完必须重启实例(loader 只在入口跑一次)。另:ssa 无标准 OIDC/OAuth2 三端点——访问域名在 .jd.com 下走 cookie+verifyTicket(方案一),非 .jd.com 域走 `sso_service_ticket` 回跳(方案二),AppKey/AppToken 在 JoyID 开放平台申请;APP_URL 环境:生产 `http://ssa.jd.local`、预发 `https://beta-ssa.jd.com/`、测试 `https://ssa.jdtest.net/`。
21. **runner 镜像缺 WORKDIR 秒死 + 短路逻辑要求「重建」而非「重启」(2026-11-11 实踩)**:agent-runner.Dockerfile 的 `WORKDIR /app/api` 原本只写在 pydeps stage,production stage 缺失——旧 `docker import` 链由 `-c WORKDIR` 兜底故未暴露;pull 化后容器 cwd=/,`python -m entrypoints.agent_runner` 报 `No module named 'entrypoints'`,表现为 ensure 200 但 runner 容器 shim disconnected 循环 + messages 409(a274a2f5 已修, production stage 显式 WORKDIR)。排查法:行云终端进不去时,本地 `crane pull --insecure <tag> --platform linux/amd64` + `docker load`,直接 `docker run -e MODE=agent_runner <tag>` 看退出输出(容器内 stdout 落 dind json-file,日志页看不到)。修复 runner 镜像后必须**重建**实例:import-runner 见本地已有 `agentforge-runner:local` 即跳过,重启不会重 pull,重建才清容器层。
22. **行云构建往镜像注入 JDOS 启动链,runner create 必须显式覆盖 entrypoint(2026-11-11 实踩)**:行云「镜像构建」产物的 Config.Entrypoint 会被平台改写为 `chmod +x /home/admin/clean_export.sh && sh /home/admin/clean_export.sh && <原 entrypoint>`(报警小助手系平台惯例,crane config 可查);该文件在镜像里不存在,容器以 uid 1001 跑时 chmod 即 Permission denied,`&&` 链短路秒退。旧 docker import 链的镜像 config 由 import 自写、无此注入,pull 化后暴露(症状:ensure 200 + shim disconnected 每 ~2s 循环 + messages 409,容器内 stdout 落 dind json-file 日志页不可见)。修法:node 侧 `containers.create` spec 显式 `entrypoint=["/bin/bash","/app/api/docker/entrypoint.sh"]`(ed414991)。**console/node 镜像同理被注入**——它们能跑是因为行云部署的「启动命令」覆盖了它;排查平台侧启动异常时先用 `crane config --insecure <tag>` 看真实 Entrypoint,别信 Dockerfile 里写的。
23. **日志双写布局(2026-11-11 起)与 dockerd --iptables=false(待行云验证的假设)**:supervisord 每程序经 `logwrap.sh` 双写——stdout(行云日志页照常)+ 文件(console 落 `/export/logs/<程序>.log` 平台观测目录,node 落 `/var/log/agentforge/<程序>.log` 容器盘);runner 容器日志本就在 dind json-file(`/var/lib/docker/containers/<id>/`,node create 的 log_config 10m×3),`docker logs <runner容器>` 读。注意文件**无轮转**(容器内无 logrotate),别当审计用。另:dockerd 加了 `--iptables=false`,假设是 dockerd 刷的 NAT/filter 规则与行云经 ssh 进容器的终端/目录通道冲突(console 无 dockerd 故终端正常);**此假设待行云重建 node 验证**——若终端仍进不去,或 runner 出现出网异常(容器内访问集群外地址被断,因无 NAT),回滚该 flag 并另查终端原因。
24. **插件集市直连 marketplace.dify.ai(2026-11-11)**:前端集市浏览(插件 collections/icon/template)默认 `MARKETPLACE_API_PREFIX` fallback 是 `http://localhost:5002/api`(指向 plugin daemon,非集市服务,线上浏览器也连不到)→ 行云必挂。修法(代码已落地):配置文件加 `NEXT_PUBLIC_MARKETPLACE_API_PREFIX=https://marketplace.dify.ai/api/v1`,前端直连官方集市(web-entrypoint 已支持该显式值优先,不再只由 `MARKETPLACE_API_URL` 派生)。api 侧拉 manifest/pkg(`core/helper/marketplace.py`)本就直连 `MARKETPLACE_API_URL`(默认 marketplace.dify.ai,httpx 不走 squid),无需额外配置。依赖:① 用户浏览器能直连 `marketplace.dify.ai:443`(办公网/内网终端需能出公网);② 控制面容器能直连 `marketplace.dify.ai:443`(api 侧拉 pkg)。若浏览器侧出不了公网,改反代方案(控制面 nginx 内置 `/marketplace/` 同源反代,代码见历史 commit 41f0f76f,可回取)。
25. **redis-cli 的 `-h/-p/-a` 与值必须空格分开(2026-11-14 行云彩排实踩)**:redis-cli 手工解析 argv,连写 `-h6.84.185.203` 直接报 `Unrecognized option or bad number of args for: '-h6.84.185.203'`(退出码非零、错误走 stderr);mysql 客户端是 getopt,连写能过,**勿从 mysql 类推**。症状链极误导:bootstrap 探测行还带 `2>/dev/null | grep -q PONG`,真实报错被吞 → 表面是"redis 一直不通",而 MySQL/Weaviate 门顺利过 → 极易误判为 6379 防火墙/密码问题(徒手 `redis-cli -h <host>` 带空格又成功,更坐实假象)。已修(bootstrap.sh 空格化 + includes 失败时打最后一次原始输出),容器内 bash 写的探测脚本一律 `-h "$X"` 带空格。同类教训:探测脚本别把 stderr 全吞,grep 语义判断前先让错误可见。

## 8. 数据备份

备份/恢复已随数据层移到 **agent-data** 容器(2026-11-14,脚本在 `docker/agent-data/`)。

**MySQL → 京东云 OSS(每日自动)**:`docker/agent-data/mysql-backup-oss.sh` mysqldump 全量
(dify + dify_plugin)→ gzip → 独享桶 agent-forge 的 `mysql-backup/\<UTC时间戳\>.sql.gz`
(不设 `JDCLOUD_OSS_PATH`,直接落桶顶层),默认保留最近 7 份自动轮替
(`MYSQL_BACKUP_KEEP_COUNT` 可 env 覆盖;桶侧已授 DeleteObject,轮替删除直接生效)。
凭据与连接吃 loader 已注入的 DB_*/JDCLOUD_OSS_* 环境变量(**OSS 未配置时脚本空转跳过**)。
supervisord 等 data-init 完成后先睡满一个 `MYSQL_BACKUP_INTERVAL_SECONDS`(默认 86400)
再进入「备份→睡」循环(空库基线教训见 §7 坑 #16)。
手动触发(重建/重启前想先保一份;数据层实例「终端」直接执行即可):`/app/bin/mysql-backup-oss.sh`。

**备份状态核查**:数据层实例 `cat ${APP_DATA_DIR:-/export/app-data}/.last-backup-status` → `OK <UTC>` = 最近一次成功;
`FAIL <UTC> rc=N` = 失败(原因看 `${APP_DATA_DIR:-/export/app-data}/logs/mysql-backup.log`)。当前为「可查不可告」,
主动告警(IM/邮件)待接入平台告警通道后补。

**首启自动恢复**:数据层 data-init 首启分支在建完库/号之后调 `mysql-restore-oss.sh` ——
OSS 桶 `mysql-backup/` 里有备份就拉最新一份灌入(dump 携 `alembic_version`,控制面随后的
upgrade-db 负责升到当前 schema),没有就当全新初始化。触发条件 = 首启 marker 不存在,即
**仅全新实例/未挂卷重建**时执行;挂了 `/export/app-data` 持久卷的重启与重建不会触发,
**不会把库回滚到上一备份**。失败时 data-init 非零、marker 不落 → 下次启动自动重灌
(dump 表条自带 DROP TABLE,重复灌幂等)。
⚠ 配套约束:备份里供应商凭据等加密字段用**产出备份那次部署的密钥**加密,恢复时必须沿用
同一批 `SECRET_KEY` 等值,否则数据在、凭据全失效。
手动强制恢复现库:数据层实例终端 `/app/bin/mysql-restore-oss.sh`(全库覆盖,慎用)。

**不备份的**:weaviate 向量(源文档在 OSS,丢了按文档全量 re-embed 重建)、
redis(仅队列/缓存/心跳,丢了最多损失在途 Celery 任务)、node `/data/agent-apps`
(挂持久卷解决,不走备份链路)。

## 附:本方案涉及的仓库资产

| 资产 | 说明 |
|---|---|
| `agentforge-images` 仓(coding: auto-agent) | `manage.sh`(crane 搬运 weaviate/plugin-daemon)+ `README.md`(网络定论/产物 digest 归档);根 `Dockerfile`(基础镜像构建源)已随任务一废弃 |
| 本仓 `docker/agent-forge/Dockerfile` | 控制面「镜像构建」入口;app 层(数据层已外置);剔除 claude-agent-sdk、不装 claude-code CLI |
| 本仓 `docker/agent-data/Dockerfile` | 数据层「镜像构建」入口;mysqld+redis+weaviate+每日 OSS 备份;boto3 venv;不打包任何应用代码 |
| 本仓 `docker/agent-node/Dockerfile` | 任务三:App Node 镜像(DinD);瘦镜像,无 web/数据层/SDK;运行期 pull runner(见 §5) |
| 本仓 `docker/agent-node/agent-runner.Dockerfile` | 任务四(镜像构建):App 容器镜像(每 App 一个);venv 全量含 SDK + claude-code CLI |
| `docker/agent-forge/` | console 编排资产:entrypoint(含配置文件 loader)/supervisord/各 start 脚本/bootstrap/nginx 模板 |
| `docker/agent-data/` | 数据层编排资产:entrypoint/mysql-init/data-init/start-redis/start-weaviate/mysql-backup-oss/mysql-restore-oss/mysql.cnf |
| `docker/agent-node/` | node 编排资产:entrypoint.dind.sh(同款 loader)/dind-supervisord.conf/import-runner.sh(运行期 pull runner)/wait-runner.sh/health-server.py + systemd 形态参考文件 |
| `docker/docker-compose.platform.yaml` | 备选:自有机器 compose 部署(数据层外置;镜像 env 默认值被 compose env 覆盖,内嵌数据层空转不干扰) |
| Harbor `ddks-web-infra` | weaviate、dify-plugin-daemon(依赖资产) + 任务二/三/四 ddks-alarm 产物 |
