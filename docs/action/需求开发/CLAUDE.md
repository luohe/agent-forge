# 需求开发文档 — Claude 工作指令

## 你在这里做什么

`docs/action/需求开发/` 是 AgentForge 项目唯一的需求开发文档管理入口。你在这里读取需求上下文、撰写设计文档、记录决策。

**核心原则：文档不等同于代码事实。** 实现前必须回到代码和测试验证。

---

## 文档依赖关系（上下文链路）

干活时按依赖方向读取上游文档，确保理解完整上下文。每份文档都应通过链接关联其上下游。

```
00-总体规划/roadmap.md
       │
       ▼
01-需求池/xxx.md              ← 需求入口（一句话描述 + 优先级）
       │
       ▼
02-PRD/xxx.md                 ← 做什么（用户故事、验收标准、边界）
       │                ──────── 10-决策记录/xxx-*.md
       ├──────────────────────┐        ▲
       ▼                      ▼        │（每个阶段产生的决策都记录于此）
03-TRD/xxx.md            04-架构设计/xxx.md
（怎么做：技术方案）      （结构：模块边界、依赖方向）
       │                      │ ────── 10-决策记录/xxx-*.md
       ├──────────┬───────────┘        ▲
       ▼          ▼                    │
05-接口与数据契约/xxx.md  06-交互与流程/xxx.md
（API/Schema/Migration）  （时序图、状态机、异常流）
       │          │
       ▼          ▼
07-任务拆解与排期/xxx.md  ← 实现计划
       │
       ▼
08-测试验收/xxx.md        ← 验证实现
       │
       ▼
09-发布运维/xxx.md        ← 上线方案
```

**决策记录的位置：**
- `10-决策记录/` 不是链路末端，而是**伴随各阶段产生的平行产物**
- PRD 阶段可能产生范围决策、TRD 阶段产生技术选型决策、架构设计阶段产生模块边界决策
- 场景文档必须链接引用相关 ADR，这样干活时能直接看到"为什么这么做"
- 实现代码前，必须读完场景文档 + 其引用的所有决策记录

**其他横切关联：**
- `04-架构设计/` — 可被多份 TRD 共享引用
- `00-总体规划/roadmap.md` — 所有需求的阶段归属锚点

### 读取规则

| 你要做什么 | 必须先读 |
|-----------|---------|
| 写 PRD | roadmap → 需求池条目 → 已有相关 ADR |
| 写 TRD | PRD → 架构设计（如有）→ PRD 引用的 ADR |
| 写接口契约 | TRD → PRD 验收标准 → TRD 引用的 ADR → `api/controllers/API_SCHEMA_GUIDE.md`；若为 `/openapi/v1` 再读 `api/controllers/openapi/AGENTS.md` |
| 写任务拆解 | TRD → 接口契约 → 交互流程 → 相关 ADR |
| 做架构决策 | PRD → 现有架构快照 → 目标形态 → 已有 ADR（避免重复决策） |
| 实现代码 | TRD → 接口契约 → 场景文档中链接的所有 ADR → 当前代码；涉及 API 时按 surface 读取代码邻近规范 |

### 关联写法

每份文档的开头或末尾必须包含"关联文档"段落，用相对路径链接上下游：

```markdown
## 关联文档

- 需求来源: [需求简称](../01-需求池/{需求简称}.md)
- PRD: [需求简称](../02-PRD/{需求简称}.md)
- TRD: [需求简称](../03-TRD/{需求简称}.md)
- 架构设计: [模块名](../04-架构设计/{需求简称}-{模块}.md)
- 决策记录: [决策主题](../10-决策记录/{需求简称}-{决策主题}.md)
```

---

## 命名规范

### 需求简称（贯穿所有目录）

同一需求的所有文档使用**相同前缀**，确保 `grep` 或文件搜索能一次找全：

```
agent-sdk-mvp          ← 需求简称（全局唯一）
├── 01-需求池/agent-sdk-mvp.md
├── 02-PRD/agent-sdk-mvp.md
├── 03-TRD/agent-sdk-mvp.md
├── 04-架构设计/agent-sdk-mvp-codebase-design.md  ← 可用更具体的后缀
├── 05-接口与数据契约/agent-session-api.md   ← 可用更具体的后缀
├── 07-任务拆解与排期/agent-sdk-mvp.md
└── 10-决策记录/agent-sdk-mvp-architecture-decisions.md
```

### 文件名规则

| 规则 | 说明 |
|------|------|
| 全小写英文 + 连字符 | `agent-sdk-mvp.md`，不用下划线或驼峰 |
| 前缀 = 需求简称 | 同一需求跨目录可搜索 |
| 后缀 = 文档角色（可选） | `-backend` / `-frontend` / `-api` / `-migration` |
| 不用日期做文件名 | 日期放在文档内状态行 |
| 不用序号前缀 | 目录本身已有序号 |

### 需求简称命名

| 格式 | 示例 | 说明 |
|------|------|------|
| `{模块}-{功能}` | `agent-sdk-mvp` | 标准格式 |
| `{模块}-{功能}-{子项}` | `agent-sdk-mvp-streaming` | 大需求拆子项时 |
| `{问题类型}-{描述}` | `post-deletion-debt` | 技术债/修复类 |

**禁止：**
- 中文文件名
- 空格或特殊字符
- 超过 50 字符的文件名

---

## 目录结构与职责

| 子目录 | 放什么 | 什么时候读 |
|---|---|---|
| `00-总体规划/` | 路线图、里程碑、阶段目标 | 理解当前位置和方向 |
| `01-需求池/` | 原始需求、待澄清问题 | 新需求入口 |
| `02-PRD/` | 产品需求文档、用户故事、验收口径 | 理解"做什么" |
| `03-TRD/` | 技术方案、分端设计、约束与非功能需求 | 理解"怎么做" |
| `04-架构设计/` | 领域模型、模块边界、依赖关系 | 理解整体结构 |
| `05-接口与数据契约/` | API 契约、数据模型、迁移方案 | 实现接口时 |
| `06-交互与流程/` | 时序图、状态流转、异常流程 | 实现交互逻辑时 |
| `07-任务拆解与排期/` | 任务拆分、迭代计划 | 排期和跟踪 |
| `08-测试验收/` | 测试计划、验收清单 | 验证实现 |
| `09-发布运维/` | 发布计划、配置变更、回滚方案 | 上线前 |
| `10-决策记录/` | ADR、架构决策、关键取舍 | 理解"为什么这么做" |
| `11-系统缺陷/` | 发现的系统 bug（现象、根因、影响面、处置） | 记录/查修待修复缺陷 |
| `99-归档/` | 过期/废弃文档 | 历史追溯 |

---

## 文档状态标注

每份文档首行必须标注状态：

```markdown
> 状态: 已确认 | 日期: 2026-08-09
```

| 状态 | 含义 |
|------|------|
| `草稿` | 初步撰写，尚未对齐 |
| `评审中` | 待评审或讨论 |
| `已确认` | 方案已对齐，待实现 |
| `进行中` | 正在实现 |
| `已完成` | 已实现并验证 |
| `已归档` | 移入 `99-归档/` |

---

## 维护规则

1. **新需求** → 先在 `01-需求池/` 建入口，确定需求简称，后续所有文档用该前缀。
2. **同一需求多份文档** → 文档开头互链（"关联文档"段落），用相同的需求简称前缀。
3. **新增 ADR** → 必须在对应的场景文档中添加链接指向该 ADR。
4. **完成后** → 更新状态标注，过渡文件移入 `99-归档/`。
5. **不要** → 把临时分析当长期文档保留；不要留空文件。
6. **接口契约** → 必须声明 API surface、完整路径前缀、认证主体、错误协议来源、当前/目标状态、兼容性和 breaking-change 策略；遵守 `05-接口与数据契约/CLAUDE.md`。
7. **多 surface 接口** → Console、Web、Service、OpenAPI v1 的请求、响应、认证和错误契约分别描述，不得用一套“统一协议”覆盖差异。
8. **规范归属** → 跨需求长期 API 规范维护在 `api/controllers/API_SCHEMA_GUIDE.md`；需求文档记录具体 endpoint 契约并链接规范，不复制出会漂移的第二份基线。

---

## 本地启动与验证

需要真实启动项目做验证时，**先到仓库根目录 `dev/` 找现成脚本**，不要手敲零散命令。脚本已封装路径切换、`.env` 加载、依赖安装、DB 迁移等前置步骤。

- 一次性校验（可日常运行）：`dev/reformat`（格式化+lint）、`dev/ty-check` / `dev/pyrefly-check-local <路径>`（类型检查）、`dev/sync-uv`（锁文件校验）。
- 长服务（需用户明确要求才启动）：`dev/start-docker-compose`（中间件）→ `dev/start-api`（后端，自动迁移，:5001）→ `dev/start-worker`（异步）→ `dev/start-web`（前端，:3000）。
- 完整脚本清单与验证流程见 [08-测试验收/local-dev-startup.md](docs/action/需求开发/08-测试验收/local-dev-startup.md)。
- 容器化部署编排（`docker/` 目录:全栈 compose、开发中间件、Agent 节点 systemd）见 [09-发布运维/docker-deployment.md](docs/action/需求开发/09-发布运维/docker-deployment.md)。

---

## 开发工作流 — Superpowers（自动触发）

本项目使用 **obra/superpowers** 作为核心开发方法论。Skills 在会话启动时自动加载，按需触发，不需要手动指定。

### 核心流程

```
bmad-product-brief（产品简报）→ bmad-prd（PRD）→ [bmad-ux（UX 设计）] → brainstorming（技术设计）→ design-pressure-test → writing-plans → [using-git-worktrees] → subagent-driven-development → verification-before-completion → requesting-code-review → finishing-a-development-branch
```

### 阶段与 Skill 映射

| 开发阶段 | Skill | 产出物 | 存放到 |
|---------|-------|--------|-------|
| 产品规划 | `bmad-product-brief` | 产品简报（愿景、问题、方案、差异化） | `00-总体规划/` |
| PRD 写作 | `bmad-prd` | 产品需求文档 | `02-PRD/` |
| UX 设计 | `bmad-ux` | UX Design / 交互方案 | `06-交互与流程/` |
| 领域建模 | `mattpocock-skills:domain-modeling` | 领域建模文档 | `04-架构设计/` |
| 领域建模压测 | `mattpocock-skills:grilling` | 压测结果（`*-pressure-test.md`） | 与 spec 同目录 |
| 架构设计 | `mattpocock-skills:codebase-design` | 架构设计文档 | `04-架构设计/` |
| 架构设计压测 | `mattpocock-skills:grilling` | 压测结果（`*-pressure-test.md`） | 与 spec 同目录 |
| 技术设计 | `superpowers:brainstorming` | TRD 文档 | `03-TRD/` |
| 设计压测 | `superpowers:design-pressure-test` | 压测结果（`*-pressure-test.md`） | 与 spec 同目录 |
| 实现计划（接口） | `mattpocock-skills:codebase-design` | 接口定义 | `05-接口与数据契约/` |
| 实现计划 | `superpowers:writing-plans` | 任务分解计划 | `07-任务拆解与排期/` |
| 工作空间隔离 | `superpowers:using-git-worktrees` | 独立分支 | — |
| 编码实现 | `superpowers:subagent-driven-development` / `superpowers:executing-plans` | 代码 | — |
| TDD 测试 | `superpowers:test-driven-development` | 测试文件 | `08-测试验收/` |
| 调试 | `superpowers:systematic-debugging` | 修复代码 | — |
| 代码审查 | `superpowers:requesting-code-review` / `superpowers:receiving-code-review` | 审查意见 | — |
| 完成验证 | `superpowers:verification-before-completion` | 验证通过 | `08-测试验收/` |
| 分支收尾 | `superpowers:finishing-a-development-branch` | PR 或合并 | `09-发布运维/` |
| 并行任务 | `superpowers:dispatching-parallel-agents` | 多子代理执行 | — |

### 关键规则

1. **产品需求先于技术设计**：任何功能开发先通过 `bmad-product-brief` → `bmad-prd` 明确"做什么"，再通过 `brainstorming` 设计"怎么做"。
2. **TDD 强制**：实现代码前先写失败测试（RED），再写最少代码通过（GREEN），再重构（REFACTOR）。
3. **子代理驱动**：每个任务由独立子代理执行，保持上下文隔离，避免长会话漂移。
4. **持续执行不中断**：计划确认后连续执行所有任务，不在任务间暂停询问。
5. **验证后才能宣称完成**：必须运行测试/验证命令并确认输出后才能标记完成。
6. **压测记录必须完整保留用户原文**：design-pressure-test 中每个 G-n 的结论必须包含用户输入的完整理由、补充条件和代码片段，不得只记摘要式结论。用户的详细输入是后续 writing-plans 和实现的关键约束来源。

### 产出物存放规则

> 所有产出物存放到 `docs/action/需求开发/` 对应子目录，**不使用** `docs/superpowers/`。一份文件只存一个目录，按主要内容判断归属。`00-总体规划/` 和 `01-需求池/` 是 brainstorming 的输入，不是产出目标。

上表未覆盖的 brainstorming 细分产出：

| brainstorming 产出方向 | 存放到 |
|----------------------|-------|
| 需求定义 | `02-PRD/` |
| 架构选型 | `04-架构设计/` 或 `10-决策记录/` |
| 交互探索 | `06-交互与流程/` |
| 关键取舍 | `10-决策记录/` |
| 术语定义 | 与 spec 同目录的 `CONTEXT.md` |

### 横跨阶段（实现中随时触发）

| 类别 | Skill | 触发时机 |
|------|-------|----------|
| Code Review | `superpowers:requesting-code-review`、`/backend-code-review`、`/frontend-code-review` | 任务完成后、PR 前 |
| 调试 | `superpowers:systematic-debugging` | 遇到 bug、测试失败、非预期行为 |
| 安全 | `/agent-runtime-security`、`/tenant-boundary-review`、`/security-review` | 涉及权限、租户、session |
| SDK 集成 | `/agent-sdk-integration` | 涉及 Claude Agent SDK |

### 使用规则

1. Superpowers skills 自动触发，只要有 1% 可能相关就必须调用。
2. 用户指令（CLAUDE.md、直接请求）优先于 skills 默认行为。路径冲突时，`docs/action/需求开发/` 是唯一权威位置，不使用 `docs/superpowers/`。
3. Superpowers skill 触发前，必须遵守"读取规则"表中的前置依赖（如写 TRD 前必须先读 PRD + ADR）。
4. 产出物按"产出物存放规则"表存放到 `docs/action/需求开发/` 对应子目录。
5. 子代理执行时使用 git worktree 隔离工作空间。
6. Code Review 和安全类 Skill 不限阶段，在代码实现中按需触发。

---

## 子目录 CLAUDE.md

每个子目录可以有自己的 `CLAUDE.md`，定义该目录的特定规则（模板、分文件策略等）。子目录规则优先于本文件的通用规则。
