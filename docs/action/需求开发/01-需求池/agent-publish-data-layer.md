# Agent 发布数据层接线（E-3 + provider 配置期校验）

> 状态: 草稿 | 日期: 2026-09-01

## 关联文档

- 拆分来源: [agent-config-injection](./agent-config-injection.md)（本需求从其第一刀边界拆出）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（判断三：路径甲两态 Preview/Publish）
- PRD 对应条目: [agent-config-injection](../02-PRD/agent-config-injection.md)（US-10 / E-3 / C-4）
- 相关需求: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)（发布前端）

---

## 一句话

把"发布"从一个数据层动作真正接通：编辑者点发布 → 冻结当前配置为已发布版本快照 → 首次真正把 `active_config_is_published` 置 True；并把 model provider 校验从"运行期失败"提前到"配置/发布期拒绝"。为将来"发布版对外服务"打底，本期只做数据层，不做双实例。

## 优先级

**P0（PRD 3.1 第一刀必做，但被任务拆解剔除、代码未做）**——2026-09-01 核对发现 PRD 将 E-3/C-4 列为 P0，而实现中未落地；决定单独立项补齐。

## 拆分背景（实证）

三路核对（2026-09-01）确认：
- **"保存即生效"已通**：`save_composer`（`api/services/agent_roster_service.py:187`）每次保存即创建新的 immutable `AgentConfigSnapshot` 并翻转 `active_config_snapshot_id`，agent 据此运行。
- **"发布"语义尚未接线**：全仓无任何代码把 `active_config_is_published` 置 `True`（仅 `app_service.py:637` 写 `False`）；无 publish service / controller。`PUBLISH_DRAFT` 无生产调用者。
- **C-4 校验只在运行期**：`get_anthropic_runtime_credentials` 在 ensure 时对非 anthropic provider 抛错 → 表现为裸 ensure 失败，体验差；PRD 要求的"配置校验/发布期拒绝"（保存时即拦、给明确业务错误）缺失。

即：agent 能跑（跑最近保存的 snapshot），但"发布"作为独立的、把某版本标记为已发布版本的动作是空的。

## 范围

### 做

- **E-3 发布数据层接线**（判断三 / US-10）
  - 点发布：以当前配置建 `AgentConfigSnapshot`（或复用当前 active snapshot）→ `active_config_snapshot_id` 指过去 → **首次真正把 `active_config_is_published` 置 True**。
  - 提供 publish service + console controller 入口。
  - 走**路径甲**：不做双实例，edit/published 共用容器，仅在"读哪份配置"上分叉。
  - **留 0 实现钩子**（防破坏性返工，决策记录判断三）：请求带 `role`（edit/published）语义、发布分叉写在一个清晰解析点，将来加双实例改一处。
- **C-4 provider 配置期校验**
  - `save_composer`（或发布入口）解析 `AgentSoulModelConfig.model` 三段式 → 校验 `model_provider == anthropic` → 非 anthropic 返回明确业务错误（422），不再拖到运行期裸失败。

### 不做（本需求边界）

- **双实例**（edit/published 分容器）：L3 上线时的目标形态，本期路径甲共用容器。
- L3 目录快照 / 目录冻结复制：跟随 L3 文件能力需求。
- 发布前端 UI：见 [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)（本需求聚焦数据层与后端契约，前端另行承接）。

## 退出条件

- 编辑者点发布后，目标版本被冻结为快照且 `active_config_is_published=True`，语义上存在"已发布版本"。
- 非 anthropic provider 在保存/发布期被明确拒绝，不再拖到容器 ensure 才失败。
- 路径甲的已知代价被记账并对产品知情：edit 与 published 读不同配置但共用容器/transcript（第一刀内部可忍，L3 上线时必须同步做双实例）。

## 待核实项（启动时回查）

- 发布应"复用当前 active snapshot"还是"另建冻结副本"——取决于 save 与 publish 的 snapshot 是否要区分版本谱系。
- `active_config_is_published` 首次置 True 后，读取侧（`_load_agent_config` / resolve_for_request）是否需要感知该标志（路径甲下 edit/published 都读 active snapshot，本期可能仅数据层置位、读取侧暂不分叉）。
- C-4 校验落点：`save_composer` 入口 vs 独立发布入口，与 `AgentSoulConfig` 校验器的关系。
