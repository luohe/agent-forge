# Agent 发布数据层与配置解析接线

> 状态: 已完成 | 日期: 2026-10-14 | 事实校准: 2026-09-07

## 关联文档

- 拆分来源: [agent-config-injection](./agent-config-injection.md)（独立需求，不计入配置注入第一刀）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（路径甲：Preview / Published 两态）
- 相关需求: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)

---

## 一句话

消除 Publish 的四方 split-brain，并建立唯一的 role-aware 配置解析边界：Preview 读取 live draft，Published 读取冻结 snapshot；本期仍不做双实例。

## 优先级

**P0（独立发布需求）**——当前前端已经提供 Publish 操作，但后端生产契约与实现没有闭环，容易形成“按钮成功、发布未发生”的错误认知。

## 当前态（2026-09-07 核实口径）

### 四方 split-brain

| 位置 | 当前事实 |
|---|---|
| Python controller / service | Agent Console 没有 publish controller，也没有真正执行发布的数据层 service |
| generated Agent ORPC | 当前生成的 Agent ORPC 没有 publish operation，前端不能依赖生成客户端完成发布 |
| OpenAPI markdown | 文档声称存在 publish API，与实际 Python 路由和 generated contract 不一致 |
| 前端 | Publish Bar 与 mutation 已存在，因此 UI 意图领先于后端真实能力 |

这四处必须以“Python 实际路由 + 可再生 generated contract + 前端调用”重新统一；OpenAPI markdown 不能单独作为已实现证据。

### Save 不是 live draft

- `save_composer` 当前每次配置变化都会创建新的 immutable `AgentConfigSnapshot`，随后更新 `Agent.active_config_snapshot_id`；相同内容则复用当前 snapshot。
- 因此当前 Preview 实际读取的是 active snapshot，而不是 live draft。
- `active_config_is_published` 尚未形成真正发布语义；无 publish controller/service 将目标版本标为已发布。
- 尚无 role-aware resolver：请求链没有一个稳定边界按 `role=preview|published` 选择不同配置源。

### 目标态与过渡态必须分开

- **目标态**：Preview 读取 live draft；Published 读取冻结 immutable snapshot。
- **当前态**：Save 即创建并激活 immutable snapshot，Preview 读取 active snapshot。
- **历史规划**：旧 `AgentConfigDraft` / `PUBLISH_DRAFT` / Workflow 相关字段只能帮助理解曾经的建模意图，不代表当前生产路径已经使用 live draft。

## 范围

### 做

1. **统一 Publish 契约**
   - 以实际 Python controller 为起点新增 publish operation。
   - 修正 OpenAPI 源并重新生成 Agent ORPC，使 generated client 与 Python 路由一致。
   - 将现有前端 Publish mutation 接到生成契约或项目认可的单一调用层，移除假成功路径。

2. **明确 Preview live draft**
   - 设计并实现真实编辑态存储，而不是继续把每次 Save 等同于发布候选 snapshot 激活。
   - Save 更新 live draft；Publish 才从 live draft 冻结出 immutable snapshot。
   - 对当前已有 snapshot 版本谱系给出兼容/迁移策略，避免静默丢失现有配置。

3. **发布动作**
   - 在租户与 Agent owner chain 内锁定并读取 live draft。
   - 校验发布就绪条件（含 provider 限制与配置完整性）。
   - 原子创建 immutable `AgentConfigSnapshot`，更新 published snapshot 指针/现有兼容字段，并将发布状态置为 true。
   - 返回明确的发布版本与状态，不把前端 mutation 本身视为成功证据。

4. **role-aware resolver**
   - 建立唯一解析边界，例如 `resolve_for_request(agent_id, tenant_id, role)`。
   - `preview` 解析 live draft；`published` 解析冻结 snapshot。
   - 本期两者仍可路由同一容器（路径甲），但请求、缓存键与配置解析必须认识 role，避免未来引入双实例时破坏性返工。

5. **provider 配置期校验**
   - 当前过渡态继续拒绝非 Anthropic provider；[agent-model-gateway](./agent-model-gateway.md) 落地后，改为校验目标 Runtime、协议、逻辑模型投影和兼容等级，不再按 Provider 名称硬编码。

### 不做

- edit / published 双实例和目录快照；L3 文件能力上线时再引入 `(app_id, role)` 实例隔离。
- HITL / permission 模式（归 [agent-permission-hitl](./agent-permission-hitl.md)）。
- 把现有 Save 行为误标为已实现的 live draft。

## 数据一致性要求

- 发布事务必须保证 snapshot 创建、published 指针更新和发布状态更新原子完成。
- Preview 保存不得覆盖 Published 指向的冻结版本。
- tenant_id、agent_id、account 权限从可信 owner chain 解析，不信任前端传入的 snapshot id 或 role。
- 容器刷新/缓存失效必须绑定实际解析出的配置版本与 role；路径甲共用容器时要明确并发覆盖风险。

## 退出条件

- Python controller、OpenAPI 源、generated Agent ORPC、前端 Publish mutation 四方一致，契约可重新生成。
- Save 只更新 live draft；Publish 才生成 immutable snapshot 并更新 published 指针/状态。
- Preview 解析 live draft，Published 解析冻结 snapshot；存在唯一 role-aware resolver，并有租户边界测试。
- 当前过渡态下非 Anthropic provider 在配置/发布期被明确拒绝；模型网关落地后，以 Runtime 兼容性和投影就绪状态替代该硬编码判断。
- 文档、单测和浏览器验证能证明“点击 Publish 后 published 请求读取的是该冻结版本”，而非仅按钮反馈成功。

## 待决策

- live draft 复用 `AgentConfigDraft` 还是引入新的承重模型；历史空壳字段不可直接当作现成实现。
- 现有 `active_config_snapshot_id` 是迁移为 published 指针，还是新增显式 published 指针并保留兼容期。
- 路径甲共用容器下，preview/published 配置切换的缓存和并发语义；若无法安全隔离，需提前升级双实例而非掩盖风险。
