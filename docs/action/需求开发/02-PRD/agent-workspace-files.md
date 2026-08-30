# Agent Workspace 文件管理 — PRD

> 状态: 草稿 | 日期: 2026-08-30

## 关联文档

- 需求来源: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- 母需求: [agent-edit-publish-frontend](../01-需求池/agent-edit-publish-frontend.md)
- 后端地基决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)

---

## 1. 目标与背景

编辑者在 preview 面板测试 Agent 时，需要查看和调整 Agent 工作目录（workspace）里的文件——比如看 Agent 写出的产物、改一个配置、删掉测试文件。当前这条链路是**断裂**的：前端有个未启用的只读面板，但它调的 console 接口已被删除（详见[需求池现状](../01-需求池/agent-workspace-files.md)）。

本需求**重建并贯通** workspace 文件的四项核心操作：列表、查看、编辑保存、删除。界面参考 assistant-ui demo 的「代码」Tab（左树右内容 + 代码编辑器）形态。

**成功标准（一句话）**：编辑者在 preview 面板能浏览 workspace 文件树、点开文件用 Monaco 查看/编辑并保存、新建文件、删除文件，全程受路径边界与租户校验保护。

## 2. 用户故事

- **US-1**：作为编辑者，我希望看到 Agent workspace 的文件树，这样我知道 Agent 产出/依赖了哪些文件。
- **US-2**：作为编辑者，我希望点开一个文件看到带语法高亮的内容，这样我能读懂代码/配置。
- **US-3**：作为编辑者，我希望直接编辑文件内容并保存，这样我能快速调整 Agent 的工作文件，不用重新上传。
- **US-4**：作为编辑者，我希望新建文件、删除文件，这样我能管理 workspace。
- **US-5**：作为平台，写/删操作必须受路径边界（禁目录逃逸）和租户归属校验，这样一个租户改不到别人的文件。

## 3. 功能范围与验收标准

### 3.1 P0 — 第一期四项 CRUD（全链路贯通）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F-1 | 文件树列表 | 展示 workspace 目录树；支持展开子目录（懒加载）；文件按类型显示图标；面包屑或树形导航 |
| F-2 | 读文件内容 | 点击文件在右侧 Monaco 展示内容，带语法高亮（按扩展名）；大文件/二进制有截断或降级提示；图片类只读预览 |
| F-3 | 编辑保存（write） | Monaco 可编辑文本文件；保存写回容器 workspace；保存成功/失败有反馈；有未保存改动提示 |
| F-4 | 新建文件 | 可在指定目录新建文本文件（输入文件名 + 初始内容）；创建后出现在树里 |
| F-5 | 删除文件 | 可删除文件；有确认弹窗（防误删）；删除后从树移除 |
| F-6 | 安全边界 | 所有读写删经后端路径 realpath containment（拒 `../`/绝对路径/symlink 逃逸）+ 租户 owner chain 校验；maintenance 态禁写；越界返回明确错误 |
| F-7 | Dify 设计系统 | 文件树/工具栏用 Dify token + `i-ri-*` 图标；Monaco 复用现有封装；保留 focus indicator |

### 3.2 界面形态

- **布局**：左文件树 + 右内容区（对齐 demo「代码」Tab），可作为 preview 面板的一个 Tab 或抽屉。
- **入口**：preview 面板（edit 态）；具体挂载点（Tab/抽屉/按钮）TRD 定，参考现有未启用的 `working-directory-panel` 挂载钩子。

## 4. 非目标

- **rename / mkdir / move**：本期不做（store 底层也缺，需一并新增，留后续）。
- **`.claude/ 配置目录编辑**：本期只做 workspace；配置目录编辑虽同属母需求第 1 项，scope 与安全语义不同，另期。
- **富文件编辑**：图片/二进制只读预览，不编辑。
- **多人协同/版本**：不做并发编辑锁、历史版本。
- **publish 态文件编辑**：本期只 edit 态（一期路径甲共用容器，不隔离 L3）。

## 5. 依赖与前提

- **后端全栈重建**：console 路由（已删，需重写）+ node_agent_client 加 `list_files`/`read_file`/`write_file`/`delete_file` + node surface 补 read/write。
- **store 地基复用**：`local_file_store` 的 list/read/write/delete + containment 已在，直接用。
- **Monaco 复用**：`web/app/components/workflow-shared/nodes/_base/components/editor/code-editor/`（现成封装，不新引依赖）。
- **契约重新生成**：清理 `types.gen` 里的残留 sandbox 契约，按新 console 路由重新生成。

## 6. 验收方式

- 后端单测：路由 + 网关 + surface 的 list/read/write/delete；**安全测试**（路径逃逸拒绝、租户越界拒绝、maintenance 禁写）。
- 前端单测：文件树渲染、Monaco 挂载、保存/删除交互、未保存提示。
- 真实浏览器：起服务，在 preview 浏览 workspace → 打开文件 → 编辑保存 → 新建 → 删除，全链路走通；验证越界路径被拒。

## 7. 已定决策（2026-08-30 用户拍板，原开放问题收敛）

1. **入口形态**：**复用现有 `use-working-directory-panel` 抽屉钩子**（已存在，改造启用最省），不新建 Tab。
2. **残留契约处置**：**另起 `/preview/workspace/files` 路径**，删除残留 `sandbox` 契约（详见[接口契约](../05-接口与数据契约/agent-workspace-files-api.md)）。
3. **新建目录**：F-4 **只新建文件**，不含新建文件夹（mkdir 归后续）。
4. **保存冲突**：编辑期 Agent 也写同文件 → **后写覆盖 + 不加锁**，冲突检测留后续。
5. **文件大小上限**：新增配置 `AGENT_WORKSPACE_FILE_MAX_BYTES`，默认约 **1MB 文本**；超限行为（截断 vs 413）由后端 TRD 定。
