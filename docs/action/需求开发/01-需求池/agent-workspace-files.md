# Agent Workspace 文件与目录管理

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 第一阶段已验收 | 用途: 需求入口

## 关联文档

- 母需求: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)
- 路线图: [roadmap](../00-总体规划/roadmap.md)
- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 任务拆解: [agent-workspace-files](../07-任务拆解与排期/agent-workspace-files.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 一句话需求

在 Agent v2 Preview 与 Published 中提供共用的 VS Code 风格常驻双栏 Workspace Shell：浏览、读取、新建、编辑保存、删除、显式递归删除、重命名和移动；同一 surface 内，文件操作由绑定节点的 Node Agent 直接处理宿主机 Workspace，Runner 通过 bind mount 共享同一目录；Preview 与 Published 的物理 Workspace 永久隔离。

**优先级**：中（第二期可用性，edit 态核心能力）。

## 背景

当前前端留有未启用的工作目录面板，但旧 sandbox console 路由已删除；Node Agent 仅有部分文件入口，现有 `LocalFileStore` 也只提供基础 list/read/write/delete。需求不是在完整链路上补 UI，而是重新建立 Web → Console → Node Agent → Workspace 的完整能力。

Workspace 同时由编辑者和容器内 Agent/Bash/Git 修改。管理 API 不进入容器、不通过 `docker exec`：Node Agent 操作宿主机目录，双方通过同一 bind mount 立即看到变化。这样普通文件管理不依赖容器存活，容器停止、重建或 maintenance 期间仍能按策略读取和清理文件。

## 已确认范围

### 在范围

- 文件：列表、读取、新建、覆盖保存、删除、重命名、移动。
- 文件夹：列表、新建、删除空目录、显式递归删除、重命名、移动。
- Preview/Published 共用 VS Code 风格常驻双栏 Shell：左侧模块/文件树，右侧内容区；目录树基于 `@langgenius/dify-ui/file-tree` 的 `AgentFileTree` 封装；图片/二进制只读或降级提示。
- Published 面向所有已认证且可访问该 App 的终端用户提供完整 CRUD，不仅限编辑者。
- 搜索入口本期保持可见但禁用，并通过 tooltip 标注“暂不支持”；不提供搜索 API、快捷键或客户端递归模拟。
- Workspace 相对路径校验、根目录保护、symlink 策略。
- tenant → agent → app 的完整 owner chain，并按 Preview/Published surface 与访问身份授权。
- Node 内部请求的 `instance_id + generation` fencing。
- maintenance、大小限制、目录规模限制、结构化错误和审计。

### 不在范围

- `.claude/` 配置目录编辑。
- Preview 与 Published 之间复制、覆盖、合并或回流文件；发布/重发只更新配置。
- 多人实时协同、文件历史版本和冲突合并。
- 搜索 API、搜索快捷键或通过递归目录列表模拟搜索。
- 让 Runner 容器提供文件 HTTP API或通过 `docker exec` 执行 CRUD。
- 把 S3/FUSE 直接当作 Runner 的 POSIX 工作目录。

## 核心决策

1. Console 不接触宿主机路径；请求必须路由到 App 当前绑定的 Node Agent。
2. 文件管理是 App/Role 资源，不属于 Session/HITL 命令，不走 Session takeover 或 HITL SSE。
3. 普通 CRUD 不依赖容器存活；Workspace 整体恢复、快照切换、迁移和清空才协调容器生命周期。
4. 本地 active Workspace 使用安全 POSIX Adapter，替代并最终移除现有 `LocalFileStore`，不保留两套本地 CRUD。
5. Preview 与 Published 使用永久隔离的物理 Workspace；同一 surface 内 Node 与 Runner 共享 mount，不同 surface 永不共享 mount。
6. 发布/重发仅更新 Published 配置，绝不复制、覆盖、合并或回流任一 surface 的文件。
7. 后续通过 OpenDAL 接入 S3 snapshot/hydrate/checkpoint；Runner 始终使用本地物化目录。
8. 所有递归删除必须显式声明并二次确认；Workspace 根永远不可删除、移动或重命名。

## 当前现状

| 层 | 当前状态 | 本需求动作 |
|---|---|---|
| Web | 工作目录面板存在但未启用，调用已删除 sandbox 契约 | 切新 Workspace API，补完整交互 |
| Console | legacy 上传旁路存在，完整 CRUD 路由缺失 | 新建独立 Workspace Controller/Facade |
| Node Client | 缺完整文件方法与 PUT/DELETE transport | 新增 Workspace Gateway 与方法 |
| Node Surface | list/upload/delete 部分存在，已要求 instance/generation | 补完整 CRUD并保留 fencing |
| Store | 基础 CRUD、realpath containment，目录与竞态安全不足 | 收敛为安全 POSIX Store |
| S3 | 通用 OpenDAL 存储已存在，未用于 Workspace | 后续实现不可变快照与物化协议 |

## 关键风险

- Agent 可并发修改 bind-mounted 目录，单次 `realpath` 后再按字符串操作存在 symlink TOCTOU 风险。
- 递归删除与目录移动的误操作和竞态影响大，必须显式、可审计并限制根路径。
- 编辑者和 Agent 同时保存同一文件可能后写覆盖；一期保留简单语义，但响应预留 opaque revision。
- S3 没有 POSIX 目录和原子 rename；未来不能把切换 OpenDAL scheme 当成运行时迁移完成。
