# Contracts 生成体系修复（重新生成即删活接口）

> 状态: 草稿 | 日期: 2026-09-01

## 关联文档

- 触发来源: [agent-config-injection](./agent-config-injection.md)（F-1 工具白名单前端因本问题被迫用本地手写类型绕过）
- 相关技术债: [post-deletion-debt](./post-deletion-debt.md)

---

## 一句话

修复 `packages/contracts` 的 API 契约生成体系：当前跑 `pnpm gen-api-contract` 会**净删约 3.8 万行**、抹掉几十个仍在使用的 agent 接口类型，导致契约无法安全重新生成、长期停在 2025-08-01 的化石状态。

## 优先级

**P1 基础设施债**——不阻塞单个功能（可用本地手写类型临时绕过），但**只要不修，任何后端 schema 变更都无法安全传导到前端类型**，本地补丁会持续累积。

## 背景（实证，2026-09-01 核实）

第二期做 agent 配置注入（工具白名单 F-1）时发现：
- 后端已把 `sdk` 字段（含 `allowed_tools`）加入 `AgentSoulConfig`，但 `packages/contracts/generated` 里的 `AgentSoulConfig` **没有 sdk 字段**（`grep sdk` 计数为 0），停在 8-01 化石态。
- 尝试 `pnpm gen-api-contract` 重新生成 → **净删 ~38000 行**（`git diff --stat` 实测），删掉大批 agent 接口的 zod/type：`conversations`、`api_keys`、`build_draft`、`config_files`、`config_skills`、`chat_messages`、`composer` 等。
- 这些接口的**后端路由仍然存在**（如 `api/controllers/console/agent/chat.py:47` 的 chat-messages），只是新 spec 没导出它们 → openapi-ts 把没覆盖的类型全删了。
- **stash 掉本会话所有后端改动、用纯基线重新生成，同样净删 ~38000 行** → 证明这是生成体系的固有问题，非某次代码改动引入。

## 根因线索（已排查方向，非结论）

`gen-api-contract` 脚本（`packages/contracts/package.json:29`）的机制是**全删重建**，不是 diff 更新：
```
generate_swagger_specs.py  → 从 Flask app 的 /console/api/openapi.json 导出 spec
generate_fastopenapi_specs.py → 导出另一批
fs.rmSync('generated/api', {recursive, force})  ← 先把 generated/api 整个删光
openapi-ts                 → 从新 spec 从零重建
```
- 因为是全删重建，新 spec 覆盖不到的接口 = 永久消失。
- spec 由 `generate_swagger_specs.py` 从 Flask app 实例抓取；`console_ns` 上的路由要进 spec，依赖对应 controller 模块**在脚本的 app 初始化环境下被 import**。
- chat.py 与 roster.py 用相同的 `@console_ns.route` 注册，却一删一留 → 强烈指向**"生成时哪些 controller 被 import 到了"存在差异**（可能是 lazy import、blueprint 注册条件、或脚本用的 app factory 未加载全部模块）。
- **待核实**：脚本环境下 Flask app 实际注册了哪些 namespace 路由 vs 运行时 app 的完整路由集，差集就是被删接口。

## 范围

### 做

- 定位并修复 spec 生成脚本，使 `/console/api/openapi.json`（及 web/service/openapi）导出**完整**的当前路由集，重新生成不再丢接口。
- 重新生成契约，确认 diff 只反映真实的后端 schema 变更（含 `AgentSoulConfig.sdk`），不再有大规模误删。
- **清理本地手写类型补丁**（本问题的临时绕过，退出条件锚点）：
  - `web/features/agent-v2/agent-composer/form-state.ts:31` `AgentSoulSdkConfig`、`:41` `AgentSoulConfigWithSdk`
  - `web/features/agent-v2/agent-composer/conversions.ts` 中对 `AgentSoulConfigWithSdk` 的 5 处引用（:18/:564/:565/:583/:633）
  - 改回从 generated `@dify/contracts` import。

### 不做

- 不借机重构生成管线的其它部分（保持最小修复）。
- 不改后端 controller 的路由定义本身（除非根因确证是路由注册方式导致漏扫，且修复必须动它）。

## 退出条件

- `pnpm gen-api-contract` 重新生成后 `git diff` 无大规模误删（净变化与实际后端 schema 变更相符）。
- generated `AgentSoulConfig` 重新带 `sdk`；agent 各接口类型齐全。
- 上述本地手写类型补丁全部删除，前端改用 generated 类型，`tsc` 与 agent-composer 测试仍全绿。

## 风险

- 修复若涉及 controller import 顺序 / app factory，需注意多租户路由、blueprint 注册的既有行为不被破坏。
- 重新生成会刷新**整个 console/web/service API** 的 generated 文件（不止 agent），需完整回归前端类型与相关测试。
