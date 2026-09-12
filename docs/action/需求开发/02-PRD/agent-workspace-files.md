# Agent Workspace 文件与目录管理 — PRD

> 状态: 已确认 | 日期: 2026-09-12

## 关联文档

- 需求来源: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- 母需求: [agent-edit-publish-frontend](../01-需求池/agent-edit-publish-frontend.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 任务拆解: [agent-workspace-files](../07-任务拆解与排期/agent-workspace-files.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 1. 目标

编辑者可在 Preview 面板完整管理 Agent Workspace 的文件和文件夹，并与容器内 Agent 共享同一工作目录。操作必须遵守租户归属、节点实例 generation、路径 containment 和资源限制。

成功标准：编辑者能浏览目录树，查看和编辑文本文件，创建、删除、重命名和移动文件或目录；误操作和越界操作得到明确反馈，且不需要容器提供文件接口或保持运行。

## 2. 用户故事

- 作为编辑者，我希望浏览 Workspace 文件树并懒加载目录，以定位 Agent 的输入和产物。
- 作为编辑者，我希望查看、编辑和保存文本文件，并看到未保存和保存结果状态。
- 作为编辑者，我希望新建文件和文件夹，组织工作目录。
- 作为编辑者，我希望重命名或移动文件和目录。
- 作为编辑者，我希望删除文件、空目录，并在明确确认后递归删除目录。
- 作为平台，我必须阻止路径逃逸、跨租户访问、旧实例请求和根目录破坏。
- 作为运维人员，我希望普通文件管理在容器停止时仍可用，且敏感操作可审计。

## 3. 功能范围与验收标准

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F-1 | 目录列表 | 展示当前目录的直接子项；稳定排序；区分 file/dir/symlink/other；支持懒加载和刷新 |
| F-2 | 文件读取 | 文本文件在 Monaco 展示；返回 size/mtime/revision；二进制或超限文件降级并明确提示 |
| F-3 | 文件写入 | 支持新建和覆盖保存；保存成功返回新 revision；失败不破坏原文件 |
| F-4 | 创建目录 | 在指定父目录创建单层目录；可选 parents 行为由契约明确，默认不隐式递归 |
| F-5 | 删除 | 文件和空目录可删除；非空目录必须显式 recursive 且前端二次确认 |
| F-6 | 重命名 | 同一父目录修改 basename；默认不覆盖；目标冲突返回结构化错误 |
| F-7 | 移动 | 文件或目录移动到 Workspace 内另一目录；禁止移动到自身或后代；默认不覆盖 |
| F-8 | 安全 | 拒绝绝对路径、`..`、NUL、反斜杠、root 操作和 symlink 逃逸；tenant owner chain 与 generation fence 生效 |
| F-9 | 状态策略 | maintenance 下允许 list/read/delete，禁止 write/mkdir/rename/move；具体错误稳定可识别 |
| F-10 | 资源限制 | 单文件大小、目录分页/上限、Workspace 配额超限均返回明确错误 |
| F-11 | UI | 复用 Dify 设计系统和现有 Monaco；键盘焦点、确认弹窗、loading/empty/error 状态完整 |

## 4. 产品语义

### 4.1 路径

- API 只接受 Workspace 根下的规范化相对 POSIX 路径。
- 客户端不能指定宿主机路径、Node URL、App ID、tenant 前缀或 `.claude` scope。
- 空路径仅代表列出 Workspace 根；不得用于删除、移动或重命名根目录。

### 4.2 冲突与并发

- 默认不覆盖已存在的目标；创建冲突返回 409。
- 一期不做多人实时锁或自动合并。
- 读取和写入响应保留 opaque revision；一期客户端可不强制 If-Match，后续可升级为冲突检测。
- Agent 同时修改文件时遵循 POSIX 可见性；UI 必须能刷新并展示保存失败。

### 4.3 删除

- 删除文件与删除目录语义分离。
- 删除非空目录必须传 `recursive=true`。
- 前端递归删除必须显示目标路径并二次确认。
- symlink 仅删除链接本身，绝不递归跟随目标。

### 4.4 容器关系

- CRUD 由 Node Agent 在宿主机执行。
- Agent 容器通过 bind mount 使用同一目录，不提供管理 API。
- 普通 CRUD 不启停容器；整体恢复、快照切换、节点迁移和清空才进入 maintenance 并协调生命周期。

## 5. 非目标

- `.claude/`、Claude Session 内部目录管理。
- Publish 态文件在线编辑。
- 文件历史、协同光标、冲突自动合并。
- 在本期把 S3 直接挂载为 Runner 工作目录。
- 本期实现跨节点实时双向同步。

## 6. 非功能要求

- 默认文本读写上限由 `AGENT_WORKSPACE_FILE_MAX_BYTES` 控制，初始建议 1 MiB。
- 目录列表必须分页或设置明确条目上限，不允许无界递归返回。
- 递归操作须限制节点数/耗时并支持幂等错误处理。
- 审计记录租户、Agent、App、role、动作、源/目标相对路径、recursive 和结果，不记录文件内容。
- 不在 Workspace Store 内做长期 metadata cache，保证能看到容器直接产生的变更。

## 7. 验收方式

- 后端：Store、Node Surface、Gateway、Facade、Controller 分层测试。
- 安全：路径逃逸、symlink、generation 过期、跨租户、根目录操作、递归删除。
- 前端：树、编辑保存、创建、重命名、移动、删除确认和错误态测试。
- 真实链路：容器运行与停止两种状态下完成 CRUD；容器和 UI 双向修改可见。
