# Contracts 生成体系修复（重新生成即删活接口）

> 状态: 草稿 | 日期: 2026-09-01 | 事实校准: 2026-09-07

## 关联文档

- 触发来源: [agent-config-injection](./agent-config-injection.md)
- 发布契约依赖: [agent-publish-data-layer](./agent-publish-data-layer.md)
- 相关技术债: [post-deletion-debt](./post-deletion-debt.md)

---

## 一句话

修复 `packages/contracts` 的 API 契约生成体系，使重新生成不会删除仍在使用的 Agent 接口，并让 Python 路由、OpenAPI 源、generated ORPC 与前端调用保持可重复的一致状态。

## 优先级

**P1 基础设施债**——局部 schema 缺口已有过渡修复，但生成体系仍不可信，并直接阻塞 Publish 契约闭环。

## 当前态：已解决与未解决必须分开

### 已解决

- generated Agent `AgentSoulConfig` 当前已经包含 `sdk` 字段。
- Config Injection 的前端 `sdk.allowed_tools` 往返不应再被描述为“generated 类型缺 sdk、只能永久手写”的当前缺陷。

### 尚未解决

- `pnpm gen-api-contract` 的完整性/可重复性风险仍未证明消除；历史实测会大规模删除仍在使用的 Agent 接口。
- 生成脚本采用全删重建；任何未进入本次 OpenAPI spec 的路由都会从 generated 目录消失。
- Publish 仍存在契约 split-brain：Python controller 无 publish、generated Agent ORPC 无 publish、OpenAPI markdown 声称有、前端 Publish Bar/mutation 已存在。
- 因此“某个 generated 类型现在正确”不等于“生成体系已修复”，更不等于 Publish 已实现。

## 历史证据（保留作根因线索）

2026-09-01 曾验证：

- 重新生成出现约 3.8 万行净删除，涉及 conversations、api_keys、build_draft、config_files、config_skills、chat_messages、composer 等仍有生产路由的 Agent 类型。
- 在无本地后端改动的基线上重跑仍出现相同问题，说明问题位于 spec 导出/路由加载/生成流程，而非单次 schema 修改。
- 生成机制会先删除 `generated/api` 再按当次 spec 重建，因此漏扫路由会被真实删除，而非仅保持旧文件。

这些是历史调查事实；实现前仍需在当前 main 上复现并更新准确 diff，不应把旧数字当作永久不变的当前输出。

## 范围

### 做

1. **建立路由完整性基线**
   - 比较生成脚本环境下 Flask/FastOpenAPI 实际注册路由与生产 app 路由集。
   - 对 Agent 关键路由建立 allowlist/快照断言，至少覆盖 composer、chat/session、files/skills、API keys，以及新增后的 publish。

2. **修复 spec 导出**
   - 定位 controller import、blueprint/namespace 注册、app factory 条件或多 spec 合并中的漏扫原因。
   - 确保 `/console/api/openapi.json` 及其他生成输入覆盖当前承重路由。

3. **让生成可重复**
   - 在干净工作树连续生成两次，第二次零 diff。
   - 生成 diff 只包含真实 schema/API 变化，不出现无解释的大规模删除。
   - CI 增加契约生成/完整性校验，防止再次静默漏路由。

4. **收敛 Publish split-brain**
   - Publish 必须先有真实 Python controller 与 OpenAPI 源，再进入 generated Agent ORPC。
   - 修正误导性的 OpenAPI markdown；文档声明不能领先实际路由。
   - 前端 mutation 最终使用一致的生成契约或项目明确认可的单一适配层。

5. **清理过渡类型（如仍存在）**
   - 核对 `form-state.ts` / `conversions.ts` 当前是否仍定义 `AgentSoulConfigWithSdk` 等本地补丁。
   - 仅在确认 generated 类型覆盖且生成稳定后删除；当前 generated 已有 sdk，不能继续把“补 sdk”列为未达退出条件。

### 不做

- 不借机重写全部 contracts 工具链。
- 不为了让 generated 文件保留而伪造不存在的 Python 路由。
- 不把 Publish 业务实现塞进纯生成脚本修复；业务实现归 [agent-publish-data-layer](./agent-publish-data-layer.md)，本需求负责契约一致性与可再生性。

## 退出条件

- 当前 main 上可复现的漏扫根因已修复，并有自动化路由完整性保护。
- 干净工作树连续两次运行 `pnpm gen-api-contract`，第二次零 diff；首次 diff 无无法解释的大规模删除。
- generated Agent `AgentSoulConfig.sdk` 保持存在，并直接由生成源产出。
- Publish 在 Python controller、OpenAPI、generated Agent ORPC、前端调用四方一致；若 Publish 业务尚未实现，则 generated 与文档都不得虚构该 operation。
- 前端不再需要因 `sdk` 缺失维护本地影子类型；若还有影子类型，必须说明与 generated schema 不同的真实原因。

## 风险

- 修复 controller import/app factory 可能影响多租户路由或启动副作用，需以路由集对比和契约测试约束。
- 全量重新生成会刷新 console/web/service 多个客户端，必须审查全仓类型回归，不能只看 Agent 目录。
