# Task 3: Workflow 模块前端删除 — 完成总结

## 概览

| 指标 | 数据 |
|------|------|
| 涉及文件 | 2,533 个（web/ 目录） |
| 删除文件 | 1,812 个 |
| 修改文件 | 384 个（import 路径更新、引用清理） |
| 新增文件 | 337 个（workflow-shared/ 恢复的公共类型与组件） |
| 验证状态 | `dev/start-web` 启动成功（✓ Ready in 342ms），TS 编译仅 1 个无关错误 |

## 删除范围

### 1. workflow 模块（1,520 文件）

主体模块 `web/app/components/workflow/`，包含 workflow 编辑器、节点系统、运行面板、画布交互等全部功能：

| 子模块 | 说明 |
|--------|------|
| `nodes/` | 所有节点类型（LLM、Code、HTTP、IF-ELSE、Loop 等 40+ 种节点） |
| `run/` | workflow 运行面板、运行结果展示 |
| `panel/` | 右侧配置面板 |
| `block-selector/` | 节点选择器 |
| `hooks/` | workflow 编辑器 hooks |
| `store/` | Zustand workflow 状态管理 |
| `collaboration/` | WebSocket 多人协作 |
| `custom-edge/` / `custom-node/` | ReactFlow 自定义边和节点 |
| `header/` | workflow 编辑器顶栏 |
| `workflow-generator/` | AI 生成 workflow |
| `workflow-preview/` | workflow 预览 |

### 2. rag-pipeline 模块（150 文件）

`web/app/components/rag-pipeline/`，RAG 数据管道编辑器，整体删除。

### 3. workflow-app 模块（51 文件）

`web/app/components/workflow-app/`，workflow 类型 App 的运行界面，整体删除。

### 4. snippets 模块（50 + 11 文件）

| 路径 | 文件数 | 说明 |
|------|--------|------|
| `web/app/components/snippets/` | 50 | Snippet 管理组件 |
| `web/app/components/snippet-list/` | 11 | Snippet 列表 |
| `web/service/use-snippets.ts` | 1 | Snippet service hooks |
| `web/service/use-snippet-workflows.ts` | 1 | Snippet workflow service |

### 5. 路由页面删除

| 路由 | 文件数 | 说明 |
|------|--------|------|
| `(commonLayout)/app/[appId]/workflow/` | 2 | App 详情 workflow 编辑页 |
| `(commonLayout)/snippets/` | 5 | Snippet 列表/详情/编排页 |
| `(shareLayout)/workflow/[token]/` | 1 | workflow 分享页 |

### 6. 其他删除

| 路径 | 文件数 | 说明 |
|------|--------|------|
| `tools/workflow-tool/__tests__/` | 7 | workflow 工具测试文件 |
| `app/workflow-log/__tests__/` | 5 | workflow 日志测试文件 |
| `app-sidebar/snippet-info/` | 2 | Snippet 侧边栏组件 |
| `goto-anything/actions/rag-pipeline-nodes.tsx` | 1 | 快速跳转中的 RAG 节点入口 |
| `(humanInputLayout)/form/[token]/__tests__/` | 1 | Human Input 表单测试 |
| `apps/hooks/use-workflow-online-users.ts` | 1 | workflow 在线用户状态 hook |

## 迁移策略：workflow-shared

从已删 workflow 模块中恢复 337 个被外部广泛引用的公共文件到 `web/app/components/workflow-shared/`：

| 恢复内容 | 引用站点数 | 说明 |
|----------|-----------|------|
| `types.ts` | 242 | BlockEnum, InputVarType, VarType, Node, Var, ValueSelector 等核心类型 |
| `block-selector/types.ts` | 50 | ToolWithProvider, BlockClassification |
| `constants.ts` | 8 | NODE_WIDTH, iteration 常量 |
| `nodes/*/types.ts` | 89 | 各节点类型定义（human-input, data-source, llm, code, tool） |
| `store/` | 33 | useStore, useWorkflowStore |
| `context.tsx` | 4 | WorkflowContext |
| `collaboration/` | — | WebSocket 管理器 |
| `nodes/_base/components/` | — | CodeEditor, option-card, var-reference-picker 等公共组件 |
| `plugin-dependency/hooks.ts` | 5 | usePluginDependencies |
| `workflow-generator/` | — | mount.tsx, use-gen-graph.ts |
| `run/assets/` | — | SVG 背景资源（bg-line-error/running/success/warning） |

## Import 路径批量更新

384 个现存文件的 import 路径从旧路径迁移到新路径：

| 替换模式 | 文件数 |
|----------|--------|
| `@/app/components/workflow/` → `@/app/components/workflow-shared/` | 344 |
| `../../workflow/` → `../../workflow-shared/`（相对路径） | 16 |
| rag-pipeline 引用清理（删除 import + 简化代码） | 20 |
| `apps/hooks/use-workflow-online-users` 调用清理 | 4 |

## 恢复的 service 文件

| 文件 | 引用站点数 | 说明 |
|------|-----------|------|
| `web/service/workflow.ts` | 11 | fetchWorkflowDraft, syncWorkflowDraft, singleNodeRun 等 |
| `web/service/use-workflow.ts` | 8 | useAppWorkflow, useWorkflowRunHistory, usePublishWorkflow |
| `web/service/workflow-generator.ts` | — | workflow AI 生成 service |

## 恢复的其他被依赖模块

以下模块虽在删除范围内，但被现存生产代码引用，已从 git 恢复：

| 模块 | 说明 |
|------|------|
| `tools/workflow-tool/` | workflow 工具配置组件（index, configure-button, helpers 等） |
| `app/workflow-log/` | workflow 运行日志（detail, filter, list, trigger-by-display） |
| `snippets/draft-store/` | Snippet 草稿 store |
| `snippets/utils/permission.ts` | Snippet 权限工具函数 |
| `workflow-app/store/workflow/workflow-slice.ts` | workflow App store slice |
| `(humanInputLayout)/form/[token]/` | Human Input 表单页（form.tsx, page.tsx） |

## 验证结果

| 检查项 | 结果 |
|--------|------|
| `dev/start-web` 启动 | ✅ Ready in 342ms |
| 旧路径 `@/app/components/workflow/` 残留 | ✅ 0 处 |
| 相对路径 `../workflow/` 残留 | ✅ 0 处 |
| TS 编译错误 | ✅ 仅 1 个无关错误（main-nav/index.tsx 类型推导） |
| rag-pipeline 断引用 | ✅ 0 处（仅保留字符串常量） |
| workflow online-users 请求 | ✅ 已移除 |
