# Agent Workspace 文件与目录管理 — 任务拆解

> 状态: 进行中（阶段 1-4 代码完成并通过定向测试，阶段 5 真实链路验收待做） | 日期: 2026-09-13

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 后端 TRD: [agent-workspace-files-backend](../03-TRD/agent-workspace-files-backend.md)
- 前端 TRD: [agent-workspace-files-frontend](../03-TRD/agent-workspace-files-frontend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)

## 阶段 1：领域模型与安全本地 Store

- [x] 新建 Workspace contracts、errors、ports。
- [x] 编写路径规范化和根目录保护测试。
- [x] 实现 `SecurePosixWorkspaceStore` 的 list/stat/read/write/mkdir/delete/rename/move。
- [x] 原子写与不跟随 symlink 测试。
- [x] 递归删除、目标冲突、目录移动到自身后代测试。
- [x] maintenance、大小和配额策略接口。
- [x] 迁移现有 `LocalFileStore` 调用；不保留第二套本地 CRUD。

退出标准：Store 契约测试全部通过，路径逃逸和 symlink 安全用例通过。✅ `test_secure_posix_store.py` 通过。

## 阶段 2：Node Agent Surface 与 Transport

- [x] Node 文件路由补齐完整 CRUD。
- [x] 所有请求接入 instance ID + generation fencing。
- [x] `NodeAgentClient` 和 `NodeHttpTransport` 补 PUT/DELETE 或统一 request。
- [x] 新增 `NodeWorkspaceGateway`。
- [x] 完成稳定错误码映射和大小限制。
- [x] 覆盖 container-gone、stale generation、query 编码测试。

退出标准：在 Node 层不启动 Runner 容器也能完成 CRUD；过期 generation 被拒绝。✅ `test_node_workspace_gateway.py` / `test_node_http_surface.py` 通过。

## 阶段 3：Facade、Preview Console 与 Published Web API

- [x] 新增 WorkspaceFacade 和 composition。
- [x] 保留独立 Preview Console Workspace Controller，并新增 Published Web Workspace Controller；共享领域 Facade 与 wire schema，认证适配保持分离。
- [x] 接入 tenant → agent → app owner chain，并区分 Preview 编辑权限与 Published 已认证 App 访问权限。
- [x] Published 对所有已认证且可访问 App 的终端用户开放完整 CRUD。
- [x] 将 surface/identity 纳入路由、实例解析、缓存上下文与安全审计。
- [x] 保证 Preview/Published 使用永久隔离物理根；同 surface Node/Runner 共享 mount，不同 surface 不共享。
- [x] 增加发布/重发无 Workspace 文件 I/O 的回归测试。
- [x] 实现 maintenance 动作矩阵与审计。
- [ ] 将 legacy 上传旁路迁入或标记后续迁移。（待确认是否本轮处理）
- [x] 更新 OpenAPI 并生成前端 contract。

退出标准：跨租户访问隐藏为 404；Console 到 Node 全链路单测通过。✅ `test_facade.py` / `test_agent_workspace.py` / `test_agent_workspace_audit.py` / `test_agent_preview_workspace.py` 通过（后端 workspace 定向测试合计 105 passed）。

## 阶段 4：前端

- [x] 从当前 Workspace Dialog 半成品迁移数据 hooks、Monaco、dirty guard 和 mutation 行为，废弃 Header/Dialog 主入口。
- [x] 拆分 Session runtime/controller owner、Session 左栏与 Conversation 右侧 surface，确保只有一个 Session/SSE/HITL 状态源。
- [x] 替换残留 sandbox API/type。（workspace-files 内无 sandbox 引用）
- [x] 将 Workspace 接入 Preview/Published 共用的 VS Code 风格常驻双栏 Shell。
- [x] 实现文件树懒加载、cursor 分页、请求取消、`truncated` 提示和刷新。
- [x] query keys 加入 surface/identity，mutation 仅刷新对应上下文缓存。
- [x] 保留可见但禁用的搜索入口和 tooltip；确认无 API、快捷键或递归模拟。
- [x] 实现文本查看、编辑、保存、revision 更新和 dirty guard。
- [x] 实现新建文件/文件夹。
- [x] 以 Headless Tree 实现 F2/右键行内 rename、pointer/keyboard DnD reparent；服务端无 position，禁用同级 reorder。
- [x] 实现树内文件/空目录确认，以及非空目录二阶段递归删除确认；不使用 Dialog。
- [x] 实现正式 Preview/Published authenticated Workspace upload，并支持顶部按钮及外部桌面多文件拖入。
- [x] 映射结构化错误并完善 pending/loading/empty/error/readOnly 状态与 a11y。（Headless Tree 提供键盘/焦点/ARIA，dify-ui 提供 FileTree 视觉与 ContextMenu）
- [x] 启用 Preview 与 Published 入口。
- [x] raw Blob 通道：metadata/content 分离，文本解码给 Monaco，安全图片 object URL 预览，其他二进制下载。
- [x] metadata revision 在窗口聚焦时刷新；外部更新保留 dirty draft、显示提示并允许主动 reload。

退出标准：前端组件测试通过；操作不进入 Session/HITL transport。✅ workspace-files 前端定向测试 15 passed；workspace-files 内无 session/HITL 耦合。

新增对应提交：`b64513af`（正式上传后端）、`feee30ff`（上传 contracts）、`73899956`（上传前端 transport）、`04ebe1f1`（Headless Tree Explorer）。

## 阶段 5：真实链路验收与收尾

> 需重建 API + Agent Node + 前端环境并启动长服务，尚未执行。

- [ ] 重建 API、Agent Node 和必要的前端环境。
- [ ] Preview/Published 分别验证同 surface 内 UI 与 Runner 双向修改可见。
- [ ] 验证不同 surface 文件互不可见、mount 不共享，发布/重发前后文件均不复制/覆盖/合并/回流。
- [ ] 验证 Published 所有已认证且可访问 App 的终端用户完整 CRUD，未授权用户被拒绝。
- [ ] 容器停止时验证普通 CRUD 可用。
- [ ] 验证 maintenance、配额、文件大小、递归删除。
- [ ] 安全审查和租户边界审查。
- [ ] 更新需求状态、测试报告和发布运维说明。

## 后续独立需求：OpenDAL S3

- [ ] immutable blob/manifest snapshot store。
- [ ] 本地 materializer/hydrate/checkpoint。
- [ ] lease/generation fencing 和失败恢复。
- [ ] snapshot namespace 按 runtime role 隔离；hydrate/checkpoint 仅用于同一 Workspace 自身备份、恢复或节点迁移，禁止作为发布或回流通道。
- [ ] 配额对账、生命周期和垃圾回收。

该阶段不与本轮本地 CRUD 混合提交。

## 提交节奏

每阶段验收后执行独立 `git commit -n`，不 push：

1. 文档和 ADR。
2. 领域模型与 Store。
3. Node/Console 接线。
4. 前端。
5. 验收与收尾。
