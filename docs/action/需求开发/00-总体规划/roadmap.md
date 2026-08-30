# AgentForge 开发路线图

> 状态: 已确认 | 日期: 2026-08-13

## 关联文档

- 需求池: [post-deletion-debt](../01-需求池/post-deletion-debt.md)
- PRD: [agent-sdk-mvp](../02-PRD/agent-sdk-mvp.md)
- 决策记录: [架构决策](../10-决策记录/agent-sdk-mvp-architecture-decisions.md)
- 目标形态: [platform-vision](../../目标形态/platform-vision.md)

## 愿景

基于 Claude Agent SDK 构建多租户 Claude Agent 协作平台，将 Claude Code 的核心能力以 Web 服务形态交付给团队和企业用户。

## 当前位置

Dify legacy Agent / Workflow / Sandbox / Socket.IO 执行层已大规模剥离。仓库保留多租户 RBAC、知识库、插件、MCP、PostgreSQL、Redis、Celery、Docker 等基座。API / Worker / Web 可正常启动。

## 阶段总览

```text
阶段 A：稳定化基线           ✅ 已完成
阶段 B：Stub 债务审计         ✅ 已完成
阶段 C：Agent SDK MVP 设计    ✅ 基本完成（PRD/TRD/架构/ADR 已确认，接口契约为草稿）
阶段 D：Agent SDK MVP 实现    ✅ 由「Claude Agent SDK Client 迁移（App 容器运行时）」承接并真实 E2E 验证
阶段 E：能力扩展（下一步：Agent Session 持久化 = 第二期）
```

> **第一期 = Claude Agent SDK Client 迁移（App 容器运行时）**，Task 0–15，见 [07-任务拆解与排期/claude-agent-sdk-client-migration.md](../07-任务拆解与排期/claude-agent-sdk-client-migration.md)。核心链路已收尾并经真实浏览器 E2E 验证（2026-08-30），验收见 [08-测试验收/claude-agent-sdk-client-migration.md](../08-测试验收/claude-agent-sdk-client-migration.md)。剩余：旧全局 Worker 链退役（Task 15 剩余）、目标环境发布门禁。
> **第二期 = Agent Session 持久化**（完整 Session 管理），见 [00-总体规划/agent-session-persistence-roadmap.md](./agent-session-persistence-roadmap.md)。
> **第二期先聊可用性**：其中「配置注入」（让容器化 agent 真正按 `AgentSoulConfig` 运行，删旧链前置）已完成 24 项逐项需求讨论，见需求池 [agent-config-injection](../01-需求池/agent-config-injection.md) 与决策记录 [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)。

---

## 阶段 A：稳定化基线

**目标：** 把删除后的仓库变成可验证、可启动、边界清晰的稳定基座。

| 任务 | 状态 | 说明 |
|---|---|---|
| Worker 默认队列清理 | ✅ | 移除 legacy workflow 执行队列 |
| 已删 task 导出清理 | ✅ | `tasks.app_generate` 不再导出已删任务 |
| Docker worker 队列清理 | ✅ | `entrypoint.sh` 移除 legacy workflow 队列 |
| 高风险 stub 显式 fail-fast | ✅ | WorkflowService / TriggerService / ModelManager 等不再静默成功 |
| API 启动验证 | ✅ | `dev/start-api` 通过 |
| Worker 启动验证 | ✅ | `dev/start-worker` 通过 |
| Web 启动验证 | ✅ | `dev/start-web` 通过 |
| 前端 typecheck / build | ✅ | 通过 |
| 债务清理台账文档 | ✅ | `docs/action/需求开发/99-归档/post-deletion-debt-cleanup-plan.md` |

**产物：**

- [post-deletion-debt-cleanup-plan.md](./post-deletion-debt-cleanup-plan.md)

---

## 阶段 B：Stub 债务审计

**目标：** 把残留 stub 分层归类，能删的删，不能删的边界明确。

| 任务 | 状态 | 说明 |
|---|---|---|
| 列出所有 stub 和兼容占位 | ✅ | 扫描 NotImplementedError / pass / return None — 35 处 fail-fast + 13 处空 stub + 30+ 合法接口 |
| 标记运行时是否允许调用 | ✅ | 分为 raise / 兼容占位 / 应删除 三类 |
| 删除已无引用 stub | ✅ | AgentConfigManager / workflow-history-store / 孤立 .pyc |
| trigger 执行链路决策 | ✅ | webhook/schedule/plugin trigger — 管理层 preserve，执行层 stub with 退出条件 |
| 旧 Agent/Workflow 测试清理 | ✅ | 删除 30+ 个对应已删生产代码的测试文件/目录 |
| 前端 workflow-shared 二次归类 | ✅ | 拆分为共享类型 / RAG 依赖 / 待删 / 待替换（详见审计文档） |
| 形成 stub-debt-audit 文档 | ✅ | `docs/action/需求开发/00-总体规划/stub-debt-audit.md` |
| P0 修复：编译断裂 + fail-fast 加固 | ✅ | workflow_schedule_tasks / ModelManager / TriggerManager / Provider |

**产物：**

- [stub-debt-audit.md](./stub-debt-audit.md)

**验收标准：**

- ✅ 不存在可实例化但无行为的核心对象（ModelManager / TriggerManager / PluginTriggerProviderController 已加固为 fail-fast）。
- ✅ 旧测试集不再覆盖已删除功能（30+ 测试文件已删除）。
- ✅ `workflow-shared` 每个子目录有归属标记（审计文档中详细分类）。

---

## 阶段 C：Agent SDK MVP 设计

**目标：** 产出一个最小闭环的技术方案，覆盖"用户发起 → Claude Agent 执行 → 结果返回"。

| 任务 | 状态 | 说明 |
|---|---|---|
| 读 Claude Agent SDK 索引和速查 | ✅ | `.claude/source/claude-agent-sdk/`；结论沉淀在 PRD / TRD / ADR |
| 设计后端 adapter 边界 | ✅ | 见 TRD 与代码架构设计，包含 SDK subprocess 封装、错误处理、事件翻译 |
| 设计 session/message/run 数据模型 | ✅ | 设计已调整为复用 `AgentRuntimeSession` / `Conversation` / `Message`，不新建 `AgentSession` / `AgentMessage` / `AgentRun` 独立表 |
| 设计 tenant/cwd/env/tool 权限边界 | ✅ | 见 TRD、领域建模、凭证管理 ADR、接口契约 |
| 设计流式推送方案 | ✅ | 见 TRD 与接口契约，复用现有 SSE / Redis Streams / BroadcastChannel 链路 |
| 设计前端最小会话页面 | ✅ | MVP 前端范围收敛为创建 Agent 类型入口并复用 agent v2 配置页与 preview chat panel |
| 输出 MVP spec | ✅ | 已产出 PRD、TRD、领域建模、代码架构设计、接口契约、ADR |

**产物：**

- `docs/action/需求开发/02-PRD/agent-sdk-mvp.md`
- `docs/action/需求开发/03-TRD/agent-sdk-mvp.md`
- `docs/action/需求开发/04-架构设计/agent-sdk-mvp-domain-model.md`
- `docs/action/需求开发/04-架构设计/agent-sdk-mvp-codebase-design.md`
- `docs/action/需求开发/05-接口与数据契约/agent-session-api.md`（草稿）
- `docs/action/需求开发/10-决策记录/agent-sdk-mvp-architecture-decisions.md`
- `docs/action/需求开发/10-决策记录/agent-sdk-mvp-async-worker-tech.md`
- `docs/action/需求开发/10-决策记录/agent-sdk-mvp-credential-management.md`

**验收标准：**

- ✅ 数据模型明确；阶段 C 设计结论为复用已有模型，接口契约仍为草稿，migration 是否需要以阶段 D 代码审计为准。
- ✅ 权限边界有明确规则，不依赖"上线后再想"。
- ✅ 前端 MVP 范围已明确：新增 Agent 类型入口，复用现有 agent v2 配置页和 preview chat panel。

**注意：** 阶段 C 的“已完成”仅表示设计文档闭环完成；阶段 D 实现状态必须结合当前代码和测试重新验证。

---

## 阶段 D：Agent SDK MVP 实现

**目标：** 落地最小可用的 Claude Agent 会话链路。

### 后端

| 任务 | 状态 | 说明 |
|---|---|---|
| AgentSession / AgentMessage / AgentRun 模型 + migration | ✅ | 后端单元测试覆盖 runtime session/message/thought 持久化与 app 创建 |
| Claude Agent SDK adapter service | ✅ | 后端单元测试覆盖 query / stream / abort、resume、timeout、stop |
| 流式推送 (WebSocket/SSE) | ✅ | 后端 controller 单元测试覆盖 Console / Service API SSE 订阅与分发 |
| 最小权限策略 | ✅ | 后端单元测试覆盖 `bypassPermissions` 禁用、TaskPayload 不携带明文 API key |
| cwd/env 隔离 | ✅ | 后端单元测试覆盖 app workspace UUID 校验、路径穿越拒绝与凭证 fallback |
| session persistence | ✅ | 后端单元测试覆盖 `AgentRuntimeSession` 保存与 `resume_session_id` 复用 |
| 审计日志 | ⬜ | 未在本次 automated/manual smoke 中验证 |

### 前端

| 任务 | 状态 | 说明 |
|---|---|---|
| 最小 Agent Chat 页面 | ⬜ | |
| 会话列表 | ⬜ | |
| 消息流展示 | ⬜ | |
| Tool permission confirmation UI | ⬜ | 占位 |
| 错误 / 中断 / 重试状态 | ⬜ | |

### 验证

| 任务 | 状态 | 说明 |
|---|---|---|
| smoke test：单租户发起会话并收到响应 | ⬜ | 完整手工 smoke 未执行；后端单元测试仅覆盖 Controller → Service → Worker/Translator 最小链路 |
| 权限确认链路 e2e | ⬜ | 未在本次 automated/manual smoke 中验证 |
| 多租户隔离验证 | ✅ | 后端单元测试覆盖 app/conversation/message owner 与 tenant/app scope 校验 |

**验证缺口：**

- `审计日志` 未在本次 automated/manual smoke 中验证，保持未完成。
- `权限确认链路 e2e` 未执行真实浏览器/Worker 手工链路，保持未完成。
- `smoke test：单租户发起会话并收到响应` 未执行完整 API + Redis + DB + Agent Worker + Anthropic 凭证手工链路，保持未完成；后端单元测试覆盖情况仅作为自动化验证说明。

**验收标准：**

- 单租户能发起 Claude Agent 会话、流式收到响应、消息持久化。
- 高危工具调用被拦截或需确认。
- 不同租户的 session 互不可见。

---

## 阶段 E：能力扩展

**目标：** 根据 MVP 结果，推进下一模块。

候选模块（按预期优先级排序，实际顺序由 MVP 结果决定）：

| 模块 | 对应目标形态 | 说明 |
|---|---|---|
| Skills | 知识分区 | 可复用知识单元，Agent 按需调用 |
| Rules | 知识分区 | 路径敏感条件指令 |
| MCP 管理 | 能力分区 | 外部工具连接协议管理 |
| Commands | 通用分区 | 用户触发的编排入口 |
| Agents 编辑器 | 通用分区 | 带围栏的专职子代理管理 |
| Memory | 知识分区 | 跨会话持久化记忆 |
| Agent Teams | 编排分区 | 多代理协作 |
| Dynamic Workflows | 编排分区 | JS 脚本控制并行执行 |
| Claude Agent SDK Client 迁移 | 通用分区 | **P0**：将直接 Claude CLI subprocess 迁移为官方 SDK 边界；详见 [Claude Agent SDK Client 迁移规划](./claude-agent-sdk-client-migration-roadmap.md) |
| Agent Session 持久化 | 运行分区 | **待实现**：单轮 MVP 后实现 Shared Session Store、跨 Worker Resume、Session Index 与用户删除；详见 [Agent Session 持久化路线](./agent-session-persistence-roadmap.md) |
| Claude 兼容模型代理 | 通用分区 | 后续评估 Anthropic-compatible proxy provider，让 Claude Agent SDK 可通过兼容 Anthropic API 的聚合服务访问非官方 Anthropic 模型；不纳入当前 Anthropic 官方模型对接主线 |
| Agent Runtime 应用级沙箱 | 运行分区 | 从最小环境与路径加固演进到每任务容器、网络出口隔离、租户资源治理；详见 [Agent Runtime 应用级沙箱路线规划](./agent-runtime-sandbox-roadmap.md) |
| Marketplace | 分发分区 | 能力打包与复用 |

---

## 核心原则

1. **不再按名称大规模删除** — 后续删除必须基于引用图和影响面扫描。
2. **已删执行路径不能静默成功** — stub 要么 raise，要么彻底移除。
3. **文档和代码同步** — 每批清理后更新台账，不让规划和现实漂移。
4. **先稳后建** — 在基线清晰前不铺开 AgentForge 全量功能。
5. **最小切片验证** — 每个阶段只做一个垂直闭环，验证后再扩展。

---

## 相关文档

| 文档 | 路径 |
|---|---|
| 目标形态 | `docs/action/目标形态/platform-vision.md` |
| 删除后债务清理 | `docs/action/需求开发/99-归档/post-deletion-debt-cleanup-plan.md` |
| Stub 债务审计 | `docs/action/需求开发/99-归档/stub-debt-audit.md` |
| Agent / Workflow 删除历史 | 旧引用目录 `docs/action/reform/`、`docs/action/修改进度总结/` 当前不在仓库中；历史归档以 `docs/action/需求开发/99-归档/` 为准 |
| Claude Agent SDK 索引 | `.claude/source/claude-agent-sdk/python-sdk-index.md` |
