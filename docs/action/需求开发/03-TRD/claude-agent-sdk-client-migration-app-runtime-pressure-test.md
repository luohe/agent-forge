# Claude Agent SDK Client 迁移 — App 容器运行时设计压测

> 状态: 已完成（历史设计压测快照）| 日期: 2026-09-06
>
> **历史快照说明：** 本文完整保留 2026-08-18 的 G-1~G-16 压测问题、用户结论与当时的推荐答案，用于追溯设计决策，不大幅重写，也不等同于当前实现。当前 Session 行为以 [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md) 和代码为准。已知收敛：消息 `POST` 返回 JSON ack、事件改由独立 `GET .../events` SSE 订阅；平台 `session_id` 直接作为 SDK session/resume ID，G-7 的双 ID 回填方案已废止；5 分钟 idle sweep 尚未接线；附件上传能力不等于当前 Composer 已开放附件入口。

## 关联文档

- 当前 Session 契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- Spec: `../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`
- 前序压测（已归档）: `../99-归档/claude-agent-sdk-client-migration-session-runtime-pressure-test.md`

## 摘要

| 字段 | 内容 |
|---|---|
| 涉及端 | data, backend, infra, frontend |
| 总题数 | 16（已回答 16 / 跳过 0） |
| 总体结论 | **可实现** |

### 各端结论

| 端 | 题数 | 得分 | P0 跳过 | 结论 |
|---|---|---|---|---|
| data | 4 | 100 | 0 | 可实现 |
| backend | 5 | 100 | 0 | 可实现 |
| infra | 4 | 100 | 0 | 可实现 |
| frontend | 3 | 100 | 0 | 可实现 |

---

## B.1 压测记录

### data

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-1 | P0 | apps 与 agent_app_instances 基数关系 | 1:1，app_id 唯一 | 1:1，app_id 唯一 | 已回答 |
| G-2 | P0 | 节点身份如何建模 | 新建 nodes 注册表 | nodes 表存稳定属性 + Redis 存心跳/资源 | 已回答 |
| G-3 | P1 | generation 是否保留 | 保留，重定义为容器代次 | 保留，重定义为容器代次 | 已回答 |
| G-4 | P1 | 高频字段放主表还是分离 | 易变字段入 Redis | 易变字段入 Redis | 已回答 |

### backend

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-5 | P0 | Console API→Node Agent 的 SSE 代理模型 | gevent 协程流式代理 | gevent 协程流式代理 | 已回答 |
| G-6 | P0 [跨端→frontend] | 消息入口新建 surface 还是复用 chat-messages | 新建 preview/sessions surface | 新建 preview/sessions surface | 已回答 |
| G-7 | P0 | session_id 与 sdk_session_id 映射时机 | 首条回传后回填，失败留空 | 首条回传后回填，失败留空 | 已回答（历史结论；当前已收敛为平台 `session_id` 直接用于 SDK create/resume） |
| G-8 | P1 | Node Agent 与 Console API 进程关系 | 独立部署单元，共享代码库 | 独立服务，共享代码库；见补充 | 已回答 |
| G-9 | P1 | 宿主机目录与容器内非 root 的 UID 对齐 | 固定 UID + Node Agent chown | 固定 UID + Node Agent chown | 已回答 |

### infra

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-10 | P0 | Node Agent systemd 与现有 compose 部署共存 | App 节点与控制面节点分离 | App 节点与控制面节点分离 | 已回答 |
| G-11 | P0 | 只读 rootfs 下依赖落盘保障 | 预设依赖路径环境变量 | 取消只读 rootfs，仅挂载 workspace/claude；见补充 | 已回答（含修订） |
| G-12 | P1 | 内网无认证下限定仅控制面可访问 | 网络层限定 IP | 网络层限定 IP | 已回答 |
| G-13 | P1 | 冷启动延迟对首条消息体验 | 接受冷启动，前端启动中态 | 接受冷启动，前端启动中态 | 已回答 |

### frontend

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-14 | P0 | 新建 useAgentSession 还是复用 useChat | 新建 useAgentSession | 新建 useAgentSession | 已回答 |
| G-15 | P1 | 实例状态呈现与获取 | 进页查一次 + SSE 驱动 | 进页查一次 + SSE 驱动 | 已回答 |
| G-16 | P2 | message_accepted 前端用途 | 乐观插入 + 生成中态 | 乐观插入 + 生成中态 | 已回答 |

---

## B.1.1 关键用户结论原文与补充

### G-8（Node Agent 进程形态）

选“独立服务，共享代码”，但明确采纳同包不同 entrypoint 的机制：

- 实现形态：代码放 `api/`，新增独立 entrypoint `entrypoints/agent_node.py`，共享 contracts 与领域代码 —— 与现有 `agent_worker` 完全同构的加法。
- 部署边界：不作为与 Console API 同栈的普通 compose 服务，而是部署在专用 App 节点上的宿主机 systemd 服务，该节点不跑 Console API。
- 与 agent_worker 的差异：agent_worker 是容器内 compose 服务，Node Agent 是宿主机 systemd（因需 Docker socket + 宿主机目录），生命周期与节点绑定、独立扩缩容。
- 否决“与 Console API 同机共存”：Node Agent 持有 Docker socket ≈ 宿主机 root，与对外的 Console API 同机将使控制面被攻破即等于宿主机沦陷，击穿多租户边界。

附带的历史 load-bearing 构建风险（非计分项）：当时 Dockerfile 引用缺失的 `dify-agent/`，可能无法构建。当前已由独立 `agent-runner` target 取代，不再是现状阻塞；保留此条仅用于追溯压测背景。

### G-11（依赖落盘 / 挂载与 rootfs）

用户否决了原推荐（预设依赖路径 + 只读 rootfs），修订为：

- 不用只读 rootfs。
- 挂载：`claude/` + `workspace/` 用 `-v` 挂宿主持久盘；其余（含 runtime/、pip/npm 依赖）全在容器默认可写层，坏了重建。
- 依赖装在容器默认层，容器删除重建后丢失，接受“坏了重建”。
- 前提补两件事：
  1. **Probe #1 必做**：确认 Claude 核心数据确实只写在 `CLAUDE_CONFIG_DIR`（claude/）里 —— 这是“claude/ 不丢”承诺能否兑现的唯一验证点，与是否只读无关也得做。
  2. **磁盘写爆兜底**：给容器默认层限容。

该修订推翻了 spec 第 5 节“整目录挂载 /app-data + 只读 rootfs”与第 9 节“只读 rootfs”，需在实现前同步更新架构文档。

---

## B.2 实现假设与前提（有条件项与追踪）

以下为需在实现中通过 Probe 或补齐验证的前提，标注 `⚠️ 压测假设，实现中需验证`：

- **G-11-a**：Claude 核心/Session 数据只写 `CLAUDE_CONFIG_DIR`（claude/），不写容器默认层其他位置（否则重建丢数据）。对应架构 Probe #1，为“claude/ 不丢”承诺的唯一验证点。
- **G-11-b**：容器默认可写层已配置写满上限（storage-opt/quota 等），Bash/依赖写爆不影响宿主机与其他 App。
- **G-8-a（历史结论，已解除）**：当时 `dify-agent/` 目录缺失导致镜像可能构建不出；当前独立 `agent-runner` target 已取代该构建依赖。
- **G-7-a（历史假设，已关闭）**：当时假设 SDK 首条消息或 ResultMessage 回传另一个 session_id 供回填。当前实现由平台 `session_id` 首次创建 SDK Session，并在本地记录存在时用同值 resume，不再依赖第二 ID 回填。
- **G-2-a**：Redis 保存节点心跳/资源、易变实例状态；控制面重启后可从 nodes 表 + Redis 恢复调度视图，Redis 丢失时以“节点待重新心跳”降级。
- **G-9-a**：固定容器 UID 与 Node Agent chown 在目标文件系统（含 NAS 卷预留）上属主对齐有效。

---

## B.3 对架构文档的必要修订（实现前）

1. 第 5 节挂载：由“整目录 /app-data (rw) + 只读 rootfs”改为“仅 workspace/、claude/ 用 -v 持久挂载；runtime/ 与依赖在容器默认可写层”。
2. 第 9 节容器：删除“只读 rootfs”，新增“容器默认层限容（写满兜底）”。
3. 第 12 节数据模型：新增 nodes 注册表；易变字段（heartbeat_at、storage_bytes、last_active_at 等）移出主表入 Redis；generation 保留并注明“容器代次”语义。
4. 第 13 节部署：明确 Node Agent 为独立部署单元，App 节点与控制面节点物理分离，App 节点不跑 Console API。
5. 第 4/6 节：明确 preview/sessions 为独立 surface（非复用 chat-messages）。
6. 第 18.1 Probe：将“claude/ 唯一写入点”提为 Probe #1 阻塞项。

---

## B.4 建议下一步

1. 按 B.3 修订架构文档，再进入 writing-plans。
2. writing-plans 将 G-1~G-16 决策写入 Global Constraints，B.2 假设写入 Open Questions/Global Constraints 并标注验证要求。
3. 实施前优先跑 Probe #1（claude/ 唯一写入点）与镜像构建链路（dify-agent 缺失）。
4. 重写 `07-任务拆解与排期/claude-agent-sdk-client-migration.md`，替换旧的 SessionStore/Redis Streams/跨 Worker fencing 任务链，改为 nodes/AppInstance、Node Agent、Docker AppRuntime、容器内 Runner、preview/sessions、useAgentSession 任务链。

---

## 变更记录

| 版本 | 日期 | 摘要 |
|---|---|---|
| v1.0 | 2026-08-18 | 对 App 容器运行时架构压测；data/backend/infra/frontend 四端；16/16 已回答；结论 可实现；G-8、G-11 含用户修订与补充 |
