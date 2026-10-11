> 状态: 新建 | 严重度: 低 | 日期: 2026-10-11

# 三个 legacy Dify 入口（工作室 / 数据集流水线 / 创建弹窗 DSL）已废弃但底层页面/路由/后端未清理

## 关联

- 发现于需求: 知识库检索工具改造（agent-rag-retrieval-tool）；与 legacy workflow/app 引擎移除方向一致
- 相关决策: 不重建 legacy Dify workflow engine（见 `.claude/rules/agentforge-target.md`）
- 代码位置（本次已摘除的 UI 入口）:
  - 工作室主导航项: `web/app/components/main-nav/routes.ts:50-58`（`key: 'apps'`, `href: '/apps'`, label `menus.apps`）
  - 数据集流水线导航项: `web/app/components/app-sidebar/dataset-detail-section.tsx:109-115`（`unshift` 的 `/datasets/${datasetId}/pipeline`）
  - 创建弹窗 DSL 菜单项: `web/app/components/app/create-app-dropdown.tsx:96-120`（`onClick={onImportDSL}` 的「导入 DSL」项）

## 现象

侧栏/顶栏仍展示三个不再使用的入口：

1. 左侧主导航的「工作室」（`/apps`）。
2. 数据集详情页侧栏的「流水线」标签（`/datasets/{id}/pipeline`）。
3. 应用列表「创建」下拉弹窗里的「导入 DSL」菜单项。

这三处均已无用户使用价值（legacy Dify workflow/app 引擎的残留入口），但 UI 层仍渲染。

## 根因（已确认）

workflow 引擎移除改造只摘掉了运行时编排，未同步清理前端入口和其背后的页面/路由/后端。入口对应的落地物均仍存在：

- `/apps` 页面: `web/app/(commonLayout)/apps` 仍在
- 流水线页面: `web/app/(commonLayout)/datasets/(datasetDetailLayout)/[datasetId]/pipeline` 与 `web/app/(commonLayout)/@detailSidebar/datasets/[datasetId]/pipeline` 仍在
- 后端 pipeline 接口: `api/controllers/console/datasets/datasets_document.py:1529`（`pipeline-execution-log`）等仍在
- DSL 导入链路: `importDSL` / `importDSLConfirm`（`web/service/apps`）、`UpdateDSLModal`、`app-info-detail-panel.tsx` 的「导入 DSL」入口仍被多处复用

属典型「半迁移残留」：入口已废、底层未清。

## 影响面

- 单纯 UI 冗余，误导使用者导航到已废弃功能；无安全、多租户、数据风险。
- **注意不是单一入口**：DSL 导入功能在 `CreateAppDropdown` 之外还有 `app-list-header-filters.tsx`、`first-empty-state/index.tsx` 两个入口，本轮仅按反馈摘掉「创建弹窗」这一处，其余未动。

## 处置

- 本次已做（摘 UI 入口，未清底层）:
  - 删 `/apps` 主导航项
  - 删数据集侧栏「流水线」导航项（连带移除仅此处使用的 `PipelineLine/PipelineFill`、`RemixiconComponentType` import）
  - 删创建弹窗「导入 DSL」菜单项（`CreateAppDropdown.onImportDSL` prop 改为可选并停止解构，避免调用方 TS 报错）
- 后续清理（**独立立项/单独提交，不在本次**）:
  - 删 `/apps`、`/datasets/{id}/pipeline` 前端页面与对应 Next 路由
  - 删后端 pipeline 接口、`knowledge_pipeline` feature 及 `pipeline-execution-log` 链路
  - 收敛 `importDSL`/`importDSLConfirm`、`UpdateDSLModal`、`app-info-detail-panel` 里残留 DSL 导入入口及后端的 `importDSL` API
  - 清理已无引用的 i18n key（如 `menus.apps` 导航专用文案、`datasetMenus.pipeline`、`app.importDSL` 等），其中 `menus.apps` 仍被 `app-detail-top.tsx` / `apps/index.tsx` / `apps/list.tsx` 复用，需在页面删除后一并处理
  - 同步更新 `main-nav/__tests__/index.spec.tsx` 中 4 处断言 `/apps` 链接存在的用例（564/744/781/823 行）及其他槽位测试