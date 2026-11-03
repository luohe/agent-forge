# Agent Workspace 灾难备份 — 后端 TRD(含 infra)

> 状态: 草稿 | 日期: 2026-11-03

## 关联文档

- PRD: [agent-workspace-backup](../02-PRD/agent-workspace-backup.md)
- 选型 ADR: [agent-workspace-backup-decisions](../10-决策记录/agent-workspace-backup-decisions.md)
- 上游约束: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)(ADR-1 / ADR-2)
- 前端 TRD: [agent-workspace-backup-frontend](./agent-workspace-backup-frontend.md)
- 接口契约: 待建 `05-接口与数据契约/agent-workspace-backup-api.md`(本 TRD 只引用契约要点,不复制)
- 参照实现: [entrypoints/agent_node.py](../../../api/entrypoints/agent_node.py)、[local_file_store.py](../../../api/core/agent_sdk/node/local_file_store.py)、[jdcloud_oss_storage.py](../../../api/extensions/storage/jdcloud_oss_storage.py)

## 概述

本文档覆盖备份/恢复的全部后端与部署内容:`agent_node` 周期快照任务、归档打包/解包与截断修复、京东云 OSS 对象客户端、Node Agent 恢复 HTTP endpoint、Console 两个 API(快照列表、手动恢复)及其校验链、以及双端环境变量注入。前端面板见 `-frontend.md`。

## 模块结构

新增(api/ 下):

```text
api/core/agent_sdk/node/workspace_backup/
├── __init__.py
├── scheduler.py          # NodeWorkspaceBackupScheduler:asyncio 周期任务
├── archive.py            # tar.zst 打包/安全解包 + JSONL 截断修复(纯函数可测)
├── object_store.py       # NodeBackupObjectStore:boto3 直持 JDCLOUD_OSS_*
└── types.py              # SnapshotInfo / RestoreResult 等 dataclass

api/services/agent_workspace_backup_service.py
├── list_snapshots(app_id, role)   # Console→OSS list
└── request_restore(app_id, role, snapshot_key)  # 校验链 → Node Agent client

api/controllers/console/agent/preview_workspace_backup.py
api/controllers/console/agent/published_workspace_backup.py   # 复用同 service,role 固定
```

修改:

- `api/entrypoints/agent_node.py`:startup 挂接 scheduler;http_surface 注册恢复 endpoint
- `api/core/agent_sdk/node/http_surface.py`:新增 restore route
- `docker/docker-compose.yaml` / `docker-compose-template.yaml`:agent_node 透传 `AGENT_NODE_WORKSPACE_BACKUP_*`
- `docker/envs/core-services/shared.env.example`、`docker/.env.example`:新增示例
- `docs/action/需求开发/09-发布运维/docker-deployment.md`:补备份配置段

## 核心设计

### 1. 职责切分(与既有边界的对齐)

- **不经 `ext_storage`**:该门面是租户上传文件的主存储抽象,绑"应用数据"语义;备份是平台基础设施操作,且要求"主存储为 opendal/local 时备份依然可用"。`NodeBackupObjectStore` 与 Console 侧 list 各自从 `dify_config.JDCLOUD_OSS_*` 构造 boto3 client(复用 [jdcloud_oss_storage_config](../../../api/configs/middleware/storage/jdcloud_oss_storage_config.py) 的字段)。
- **列表不经 Node Agent**:快照列表只是 OSS 对象列举,Console 自带凭证即可列出,避免给 Node Agent 加只读 surface。
- **恢复必须经 Node Agent**:解包替换宿主机目录、停启容器只能在节点本地做。

### 2. 快照任务(Node Agent)

生命周期:与 heartbeat 同类,`_on_startup` 启动、`_on_cleanup` 取消;挂现有 asyncio loop,不引线程。

```text
启动: 对每个已存在 {role}/{app_id} 先补拍一次
每轮: interval 到点 → 遍历 {AGENT_NODE_APPS_ROOT}/{role}/{app_id}
       → per-App asyncio.Lock 互斥(重入跳过)
       → archive.pack(src) → upload_fileobj → 保留清理
per-App 超时 15 min;整轮不阻塞 shutdown
```

打包规则:

```text
tar 内内容: claude/** 与 workspace/**(仅两顶层目录,相对路径)
排除:        其余子目录(attachments/、runtime/ 等)不进入归档;MVP 不做排除子系统
压缩:        zstd(镜像内确认 zstandard;缺失降级 gzip 并记录)
目标 key:    agent-workspace-backup/{node_id}/{app_id}/{role}/{yyyyMMdd-HHmmss}.tar.zst
上传:        boto3 upload_fileobj(流式,临时文件用 tempfile.TemporaryFile)
失败:        删临时文件、记 ERROR 含 app/size/elapsed,不向上抛
```

### 3. 保留清理

每轮快照后对该 `{app_id}/{role}` 前缀 list(分页):按 key 时间戳排序,保留最近 `RETAIN_COUNT` 份,删除早于 `now - RETENTION_DAYS` 的全部对象。清理失败记日志不阻塞。

`node_id` 在 key 前缀内——同 App 换节点后旧节点快照仍留在原前缀;清理只动本节点前缀。

### 4. 恢复链路

```text
web → Console POST restore
  ├─ Console 校验:租户/编辑权限/app/role 归属
  │               snapshot_key 前缀 = agent-workspace-backup/{app.node_id}/{app_id}/{role}/
  │               容器 stopped;无在途恢复(Per-App 锁,RedisSETNX 或 PG 行锁,见 §修改清单)
  ├─ Console → Node Agent: POST /node/apps/{app_id}/{role}/workspace-backup/restore
  │    ├─ Node 校验:data_path 存在、容器 stopped、per-App 本地锁
  │    ├─ OSS 下载 → 解到 {data_path}.restore-{ts}
  │    ├─ tar 构成校验:必须含 claude/ 与 workspace/ 两顶层,条目拒绝绝对路径/../硬链/设备文件
  │    ├─ 截断修复: claude/**/*.jsonl 逐文件找"最近完整 JSON 行",截掉残尾;记录 truncated_files
  │    ├─ 原子替换: 现 claude/ → claude/.bak-{ts}; 现 workspace/ → workspace.bak-{ts};
  │    │            mv 恢复目录到位 → 容器启动成功则删 .bak-*;启动失败回滚 rename
  │    └─ 响应 {ok, truncated_files[], restored_from}
  └─ Console → web: 透传
```

原子替换补充约定:

- 顺序固定先 rename 现目录成 `.bak-*`,再 mv 新目录到位;两步之间断电 → 启动时探测 `.restore-*`/`.bak-*` 残留并报错(MVP 不自动接续)。
- 截断修复只作用于 `claude/**/*.jsonl`;`workspace/` 不动语义。
- 截断扫描:倒读最后 64KiB 找 `\n`,从尾向前尝试 `json.loads`;首个合法行为锚点,删其后字节;全坏则原样保留并标记。

### 5. snapshot_key 前缀校验

预期前缀 `agent-workspace-backup/{app.node_id}/{app_id}/{role}/`,`app.node_id` 取自既有 App↔节点绑定(见 [agent-node-placement](../02-PRD/agent-node-placement.md) FR-1),**不读 payload**。后缀必须 `.tar.zst`。

App 换节点属未来迁移需求;当前"绑定只读"(FR-1),恢复时 node_id 校验唯一成立。

### 6. API 契约要点(详见 05 待建文档)

| Endpoint | 认证 | 行为 |
|---|---|---|
| `GET /console/api/agent/<uuid:agent_id>/<runtime_role>/workspace/backup/snapshots` | Console 登录 + App 读权限 | Console 用本地 JDCLOUD_OSS_* list;无凭证 → 200 `{enabled:false, snapshots:[]}` |
| `POST /console/api/agent/<uuid:agent_id>/<runtime_role>/workspace/backup/restore` | Console 登录 + App 写权限 | 校验后调 Node Agent;200 `{ok, truncated_files, restored_from}`;409 状态非法;422 键前缀非法 |

Node Agent 侧 endpoint:`POST /node/apps/{app_id}/{runtime_role}/workspace-backup/restore`,沿用现有内网防护与 control token 模式(G-12),不新增认证体系。

### 7. 错误处理

| 场景 | 行为 |
|---|---|
| 快照打包失败(IO/磁盘满) | ERROR + 下轮重试,不打断 heartbeat/其他职责 |
| 上传失败 | 清临时文件,ERROR |
| 恢复请求时容器 running | 409 |
| 恢复在途又触发 | 409 |
| OSS 下载失败 | 502(Console 翻译到错误协议) |
| tar 含非法条目 | 422,不动现目录 |
| tar 顶层缺 claude/ 或 workspace/ | 422,不动现目录 |
| 截断修复全坏 | 保留原文件,列 truncated_files 并日志 |

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `api/core/agent_sdk/node/workspace_backup/*` | 新增 | 快照/恢复核心 |
| `api/services/agent_workspace_backup_service.py` | 新增 | Console 校验链 + Node client |
| `api/controllers/console/agent/{preview,published}_workspace_backup.py` | 新增 | 两个 role 的 surface |
| `api/entrypoints/agent_node.py` | 修改 | 挂 scheduler 与 endpoint 注册 |
| `api/core/agent_sdk/node/http_surface.py` | 修改 | 恢复 route |
| `api/configs/middleware/storage/jdcloud_oss_storage_config.py` | 不改 | 只复用字段 |
| `api/tests/unit_tests/.../workspace_backup/*` | 新增 | 打包/截断/保留单元 |
| `docker/docker-compose*.yaml` | 修改 | agent_node 透传新 env |
| `docker/envs/core-services/shared.env.example`、`docker/.env.example` | 修改 | 示例新增 |
| `docker/agent-node/agent-node.env.example` | 修改 | 生产 systemd 部署示例 |
| `docs/action/需求开发/09-发布运维/docker-deployment.md` | 修改 | 备份配置段补充 |

## 配置变更

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `AGENT_NODE_WORKSPACE_BACKUP_ENABLED` | `false` | 备份总开关 |
| `AGENT_NODE_WORKSPACE_BACKUP_INTERVAL_SECONDS` | `3600` | 快照间隔 |
| `AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT` | `24` | 每 App 每 role 保留份数 |
| `AGENT_NODE_WORKSPACE_BACKUP_RETENTION_DAYS` | `7` | 过期天数 |

凭证:复用既有 `JDCLOUD_OSS_*` 系列(见 [docker-deployment §对象存储](../09-发布运维/docker-deployment.md)),分别注入 agent_node(compose ${} 信道)与 Console(shared.env 信道)。

## 验证方式

- 单元: `archive.py` 打包/解包(JSONL 截断好/坏矩阵)、保留清理排序逻辑、前缀校验(跨 app/role 负数用例)。
- 集成: Node Agent in-loop 测试可对单 App 打 tar 且 OSS 收到指定前缀对象(possible 用 mock boto3 client)。
- 演练: 按 PRD 验收 1-6 在沙盒走一次完整损毁→恢复流程。
- 兼容: 无 JDCLOUD_OSS_* 时 Console 列表返回 `enabled:false`,Node Agent 开关开启情况下只告警不快照。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| 同步恢复窗口 10 min,大 workspace 超时 | 前端表现为请求失败 | 文档明示限制;后续可升级为异步任务 + 状态查询 |
| 快照包含 secret(env/token) | 落 OSS | bucket 服务端加密 + bucket policy 收敛写前缀(部署手册条款) |
| App 迁移节点后恢复语义 | node_id 校验失败 | MVP 绑定只读,已知限制,迁移需求一并处理 |
| 备份与 runtime IO 挤压 | 节点抖动 | per-App 超时 + interval 默认 1h 保守;nanosleep 间隙打散 |
| agent_node 镜像缺 zstandard | 打包失败 | TRD 落实前先确认;降级 gzip 并记录决策 |
