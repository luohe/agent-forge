# Agent Workspace 文件与目录管理 — 任务拆解

> 状态: 待实施 | 日期: 2026-09-12

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 后端 TRD: [agent-workspace-files-backend](../03-TRD/agent-workspace-files-backend.md)
- 前端 TRD: [agent-workspace-files-frontend](../03-TRD/agent-workspace-files-frontend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)

## 阶段 1：领域模型与安全本地 Store

- [ ] 新建 Workspace contracts、errors、ports。
- [ ] 编写路径规范化和根目录保护测试。
- [ ] 实现 `SecurePosixWorkspaceStore` 的 list/stat/read/write/mkdir/delete/rename/move。
- [ ] 原子写与不跟随 symlink 测试。
- [ ] 递归删除、目标冲突、目录移动到自身后代测试。
- [ ] maintenance、大小和配额策略接口。
- [ ] 迁移现有 `LocalFileStore` 调用；不保留第二套本地 CRUD。

退出标准：Store 契约测试全部通过，路径逃逸和 symlink 安全用例通过。

## 阶段 2：Node Agent Surface 与 Transport

- [ ] Node 文件路由补齐完整 CRUD。
- [ ] 所有请求接入 instance ID + generation fencing。
- [ ] `NodeAgentClient` 和 `NodeHttpTransport` 补 PUT/DELETE 或统一 request。
- [ ] 新增 `NodeWorkspaceGateway`。
- [ ] 完成稳定错误码映射和大小限制。
- [ ] 覆盖 container-gone、stale generation、query 编码测试。

退出标准：在 Node 层不启动 Runner 容器也能完成 CRUD；过期 generation 被拒绝。

## 阶段 3：Console Facade 与 API

- [ ] 新增 WorkspaceFacade 和 composition。
- [ ] 新增独立 preview Workspace Controller。
- [ ] 接入 tenant → agent → app owner chain。
- [ ] 实现 maintenance 动作矩阵与审计。
- [ ] 将 legacy 上传旁路迁入或标记后续迁移。
- [ ] 更新 OpenAPI 并生成前端 contract。

退出标准：跨租户访问隐藏为 404；Console 到 Node 全链路单测通过。

## 阶段 4：前端

- [ ] 改造现有 working-directory panel 和 hook。
- [ ] 替换残留 sandbox API/type。
- [ ] 实现文件树懒加载和刷新。
- [ ] 实现文本查看、编辑、保存和 dirty guard。
- [ ] 实现新建文件/文件夹。
- [ ] 实现 rename/move 对话框。
- [ ] 实现文件、空目录、递归目录删除确认。
- [ ] 映射结构化错误并完善 loading/empty/error 状态。
- [ ] 启用 Preview 入口。

退出标准：前端组件测试通过；操作不进入 Session/HITL transport。

## 阶段 5：真实链路验收与收尾

- [ ] 重建 API、Agent Node 和必要的前端环境。
- [ ] 容器运行时验证 UI 与 Agent 双向修改可见。
- [ ] 容器停止时验证普通 CRUD 可用。
- [ ] 验证 maintenance、配额、文件大小、递归删除。
- [ ] 安全审查和租户边界审查。
- [ ] 更新需求状态、测试报告和发布运维说明。

## 后续独立需求：OpenDAL S3

- [ ] immutable blob/manifest snapshot store。
- [ ] 本地 materializer/hydrate/checkpoint。
- [ ] lease/generation fencing 和失败恢复。
- [ ] 发布绑定 Workspace snapshot。
- [ ] 配额对账、生命周期和垃圾回收。

该阶段不与本轮本地 CRUD 混合提交。

## 提交节奏

每阶段验收后执行独立 `git commit -n`，不 push：

1. 文档和 ADR。
2. 领域模型与 Store。
3. Node/Console 接线。
4. 前端。
5. 验收与收尾。
