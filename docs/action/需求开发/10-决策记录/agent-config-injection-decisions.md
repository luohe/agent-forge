# Agent 配置注入决策记录

> 状态: 已确认 | 日期: 2026-08-30 | 实现进度更新: 2026-09-02（L1/L2 注入已落地 c423f095，见「实现进度」）

## 关联文档

- 需求来源: [agent-config-injection](../01-需求池/agent-config-injection.md)
- PRD（第一刀边界）: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 后端 TRD（第一刀技术方案）: [agent-config-injection-backend](../03-TRD/agent-config-injection-backend.md)
- 前端 TRD（第一刀技术方案）: [agent-config-injection-frontend](../03-TRD/agent-config-injection-frontend.md)
- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期）
- 相关决策: [claude-agent-sdk-client-migration-app-runtime-decisions](./claude-agent-sdk-client-migration-app-runtime-decisions.md)
- 相关需求: [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md)

## 背景

第二期需求讨论，对 `AgentSoulConfig`（`api/models/agent_config_entities.py:813`）全部 24 项配置逐项确认"要不要注入容器化 Claude 运行时、怎么注入"。本文是逐项取舍的完整决策记录。

**核心事实**：第一期容器链只注入 `model` 字符串，其余配置未进容器；唯一做配置注入的是要删的旧全局 Worker 链。删旧链 = 新链须重建配置注入能力。

**文档不等同代码事实**——实现前须回查当前代码与 SDK 0.2.152 落点。

> ## 实现进度（代码核实 2026-09-02）
>
> **config-injection 第一刀已完成**（L1/L2 结构化注入），见 commit `c423f095`（2026-09-01，"feat: inject agent config into container runtime"），后端 297 测试通过。本文多处"现状缺口/待接线"描述写于决策当时（8-30），已被该提交追平，逐处以 `【已落地 c423f095】` 标注。
>
> 已落地要点：
> - 新增 [config_injection.py](../../../../api/core/agent_sdk/config_injection.py)：`build_runtime_env`（模型名/凭证/endpoint/env.variables → 容器 env 增量）+ `build_launch_options_config`（追加式 system_prompt / 工具白名单 / max_turns / effort）。两个纯翻译函数，无 DB/SDK/Docker 副作用。
> - per-tenant 管道贯通：`create_agent_app_instance_task.resolve_runtime_env` → 按租户解析 Anthropic key/endpoint（决策 3/3a）→ `NodeAgentClient.ensure(app_id, runtime_env)` → `ContainerManager.ensure` / `DockerAppRuntime.ensure_instance` 均已收 `runtime_env` 参数并在容器 create 时注入。
> - 平台保留 env（key/url/model/launch）不可被租户 `env.variables` 覆盖（`_RESERVED_ENV_NAMES`）。
> - 配置变更触发 rebuild 的 refresh task 也已实现（保留 data 目录、仅重建容器）。
>
> **非第一刀项：已拆为独立后续需求（不是 config-injection 的欠账）**。第一刀边界是已落地的 L1/L2 结构化接线（含当前工具选择字段，但不含完整 permission/HITL 语义）；permission/HITL、Publish/role-aware resolver、L3 文件能力等属于 24 项全景，已按边界拆出：
> - **L3 路线二文件能力**（`.claude` 文件编辑器 + 文件管理，决策 11/14/17）→ [[agent-workspace-files]]。代码里尚不存在。
> - **permission 菜单 + HITL 双向通道**（决策 5 + M-3）→ [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)。当前 runtime 将最终集合同时传给 `tools`/`allowed_tools`、固定 `bypassPermissions`、未传 `can_use_tool`，且 AskUserQuestion / ExitPlanMode 被过滤；M-2 system/rate-limit notice 后端已有部分实现，仍需前端/E2E 闭环。
> - **Publish 数据层 + role-aware resolver + provider 校验**（E-3 + C-4）→ [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)。当前 Save 创建 immutable snapshot 并更新 active 指针；目标 Preview live draft / Published snapshot 尚未实现。
>
> 因此本文下方"第一刀边界"清单里被标 ⬜ 的项，不代表 config-injection 未完成，而是已迁往上述独立需求。

---

## 两条贯穿性架构判断（本次讨论最重要的产出）

### 判断一：一条运行链 + 配置解析层，不是多条平行链

build / preview / publish **不是**多条平行的"浏览器→console→node→容器"链，而是**同一条容器运行时 + 一个配置解析层**。配置态的差异只落在三根轴上：

- **配置源**：build 注 `debug_build` draft、preview 注共享 `DRAFT`、publish 注冻结 snapshot。
- **permission 取值**：见决策 5 的菜单机制。
- **会话归属/隔离/持久化**：这是第二期 session 持久化要回答的。

「配置态」是配置/数据问题，「链路」是执行问题，两者正交。同一套注入代码 + 不同配置源即可区分不同态。

> **注意态的数量**：数据模型定义了三个配置态枚举（DEBUG_BUILD=Build / DRAFT=Preview / snapshot=Publish），但 **Build 非承重、未接线**。**一期只实现两态：Preview + Publish**；Build 合并进 Preview，枚举位保留待将来"多编辑者隔离"需求再接（见判断三）。下文凡提"态"，一期语境即指 Preview/Publish 两态。

### 判断三：配置态定位 + 一期只做 Preview/Publish 两态（路径甲）

**配置态定位（数据模型定义三态，一期实现两态）**：
- **Build（构建）** = 编辑者私人工作台。配置源 = per-editor 活草稿（`DEBUG_BUILD`），改即生效，私有调试会话。
- **Preview（预览）** = 发布前团队验收台。配置源 = 共享草稿（`DRAFT`），保存后生效，team 可见同一份。
- **Publish（发布）** = 对外运行版本。配置源 = 冻结 `AgentConfigSnapshot`，鉴权 API key/EndUser，permission 走菜单机制（决策 5），**所有终端用户共用一个容器**（已定）。

**数据层现状（git 查实，关键）**：`AgentConfigDraft` / `AgentDebugConversation` 两表**生产代码零读写**（仅测试构造）；agent 实际运行靠 `Agent.active_config_snapshot_id` 指针 + snapshot 表。`active_config_is_published` 只被写 `False`，`PUBLISH_DRAFT` 无生产调用者——**publish 本身尚未接线**。故 `DEBUG_BUILD`/Build **非承重**，只是可选枚举值。

**决策：一期只做 Preview + Publish，且走「路径甲」——不做两实例，共用容器，只在"读哪份配置"上分叉。**
- 只做 Preview + Publish 是**干净的非破坏性子集**：无 migration、不删列/行，Build 行只是从不创建（`DEBUG_BUILD` 枚举位保留，将来加多编辑者隔离再接，仍非破坏）。
- **路径甲目标形态**：不动 `AgentAppInstance` 的 `UNIQUE(app_id)`，一 App 一容器共用；Preview 读 live draft，Published 读冻结 snapshot，都进同一个 `build_options`；L3 文件类一期不做。**当前尚未达到该形态**：Save 已创建 immutable snapshot 并更新 `active_config_snapshot_id`，Preview 仍读 active snapshot；没有承重的 live draft，也没有 role-aware resolver 或 publish controller。
- **只隔离 L1/L2、不隔离 L3 的依据**：两类冻结机制独立——L1/L2 靠 snapshot 数据层冻结（一个查询分支），L3 靠文件只读/快照（重）。L3 当前未注入，故一期不隔离 L3 = L3 整个先不做，天然对齐。

**路径甲的已知代价（必须记账）**：
- edit/published 共用容器 = 退回"编辑污染线上"，L3 上线前无感；**L3 一上线，共用容器立即污染，那一刻必须同步做两实例**——此为路径甲欠债。
- 会话 transcript 共用一套目录（编辑调试 + 终端用户混用），一期内部可忍，**第二期 session 持久化必须正视此边界**（可能正是引入两实例/目录分离的时机）。

**现在就留的钩子（0 实现，防破坏性返工）**：
- 发起请求带 `role`（edit/published）语义，一期两者路由同一容器，但让 `resolve_for_request` 这层**认识 role 维度**。将来加两实例 = "让 role 真的分容器"，而非从无到有引入 role。
- 发布分叉（published 读 snapshot、edit 读 DRAFT）写在一个清晰解析点，将来换"按 role 取不同实例"改一处。与"预留发布版本概念钩子"合并。

### 两实例模型（第二期/L3 阶段的目标形态，已论证可行，一期不实现）

当 L3 文件类要做时，"一 App 两实例 `(app_id, role={edit,published})`"是目标形态。**可行性已论证**：单实例假设只锁在 schema `UNIQUE(app_id)`（`agent_app_instance.py:124`）+ 解析层 `.one_or_none()` 两处；其余（Docker label、本地目录、Node URL、Redis key、status 行）全是机械加 `(app_id, role)` 维度，加法型改动无重构。

- **edit 实例** = 活镜子：活配置 + 活文件（文件编辑器直接改其目录），编辑者用，可按需回收（当前容器**无 idle 回收**，冷启动后常驻至 App 删除/节点重启，回收模型可基于现成 `ensure`/`destroy` primitives 建）。
- **published 实例** = 冻结服务：冻结 snapshot + 目录快照，终端用户共用，建议常驻。
- **发布 = 冻结复制**：edit 的 `config/` → snapshot + tar 冻结 → 覆盖 published 的 `config/`。

**目录模型（Claude 支持多目录重定向：cwd→project 配置、`CLAUDE_CONFIG_DIR`→user 配置+transcript、`add_dirs`、`setting_sources` 是加载开关非隔离机制）**：
```
{app_id}/{role}/
  ├── config/     ← L3 配置文件（skills/CLAUDE.md/.mcp.json/settings）；published 侧 :ro 只读挂载，发布覆盖
  ├── workspace/  ← agent 干活 scratch，必须可写
  └── runtime/    ← CLAUDE_CONFIG_DIR，transcript 落此，必须可写，发布永不碰
```
- **隔离靠 `config/` 目录 `:ro` 挂载**（内核级强制，bypass+Bash 也写不进），**不是**把 `~/.claude` 整个只读——transcript 住在 `CLAUDE_CONFIG_DIR` 必须可写，workspace 要给 agent 写。
- L1/L2（权限/模型/工具）的冻结靠 snapshot，**只读挂载管不到**（它们是 SDK 启动参数非文件）。
- 待核实：Claude memory（`#`）会往 CLAUDE.md 追加写；若 CLAUDE.md 在只读 `config/`，publish 下记忆写入会失败——这对 publish 是**好事**（防终端用户会话污染共享配置跨用户泄漏），实现时确认失败是静默跳过而非崩会话。
- transcript 被 SDK `cleanupPeriodDays` 自动清扫；session 持久化需管好清扫周期或用 `SessionStore` 适配器镜像到外部存储（与 [[session-persistence-fallback]] 合并）。

### 判断二：路线二（文件驱动）——文件类配置的真源是容器活文件

Claude 读两处目录（都是 bind-mount 持久化）：
- 项目级 `/app-data/workspace/.claude/`（skills / settings / CLAUDE.md / .mcp.json）
- 用户级 `/app-data/claude/`（`CLAUDE_CONFIG_DIR`）

**分界线**：
- **SDK 启动参数**（非文件）→ 路线一：结构化配置 + 注入（通道 A）。对应 L1/L2。
- **文件即配置**（Claude 原生读文件）→ 路线二：UI = 文件编辑器，编辑者直接改这两个目录，**运行时零注入**（SDK `setting_sources` 本就读）。对应 L3 文件类。

路线二把 L3 一大半原本"每项一套 config→文件翻译管线"的工作量，收敛成**一个文件编辑器 + 文件管理能力**。

**目录快照分阶段**：内部阶段跑活文件、改即生效、不做快照；对外开放前必补目录快照（tar `.claude/` → 存 → publish 加载冻结副本 + 可回滚）。文件驱动的快照 = tar 目录，很轻。**现在就留钩子**：数据模型/接口预留"发布版本"概念的位置（0 实现、只占位），别把"活文件即一切"写死。

---

## 注入通道

| 通道 | 含义 | 用于 |
|---|---|---|
| **A** | SDK 启动参数（改 `build_options` / `RuntimeLaunchRequest`） | L1/L2 结构化参数 |
| **B** | 挂载目录塞文件 | L3 文件类（但路线二下改为"编辑者直接编辑"，非注入） |
| **C** | 容器 env（`extra_env` 现成透传口，当前无人用） | 凭证、env 变量 |

---

## 决策总览

| # | 配置项 | 层 | 决策 | 实现 |
|---|---|---|---|---|
| 1 | prompt.system_prompt | L1 | **追加式**（保留 claude_code preset + append 人设），非替换式 | ✅ c423f095 |
| 2 | model | L1 | 只认 Anthropic 官方模型；非 anthropic provider 校验期拒绝 | ✅ c423f095 |
| 3-管道 | 模型配置接线 | L1 | **第一刀硬前置**：model名+key+endpoint 一次性穿过 ensure 注入容器，替掉 node 级固定配置。与 3a 合并 | ✅ c423f095 |
| 3a | 凭证注入 | L1 | 必做地基：租户自配凭证按 app/租户注入容器 env（走 3-管道），替掉 node 级共享 key | ✅ c423f095 |
| 3b | 平台托管+额度 | L1 | 近期：复用现成 CreditPoolService；平台托管作 fallback；容器外挂扣减钩子 | ⬜ 未做 |
| 4 | model.model_settings | L1 | 只注能生效的（最多 max_tokens）；采样参数不注入，**UI 直接隐藏** | ◑ 部分（launch 未含 max_tokens） |
| 5 | sdk.permission_mode | L2 | **菜单机制**：编辑者定义 publish 下终端用户可选参数（含 bypass），终端用户菜单内选 | ⬜ 未做（仍硬编码 bypass，依赖 HITL） |
| 6 | sdk.allowed_tools | L2 | 编辑者配置工具集（替掉硬编码 ALL_TOOLS）；平台不设硬上限；Bash+bypass UI 风险提示 | ✅ c423f095（后端注入） |
| 7 | sdk.disallowed_tools | L2 | 不暴露给编辑者；仅平台内部兜底 | ⬜ 未做 |
| 8 | sdk.max_turns | L2 | 注入配置默认 200 作失控保护；不在 UI 暴露 | ✅ c423f095 |
| 9 | sdk.effort | L2 | SDK 0.2.152 确认支持；注入默认 high；不在 UI 暴露 | ✅ c423f095 |
| 10 | sdk.max_budget_tokens | L2 | 保持 None；靠 max_turns + 3b 配额治理；不在 UI 暴露 | ✅（保持 None，无需注入） |
| 11 | config_skills/files.skills | L3 | 路线二：编辑者直接编辑 `.claude/skills/`，SDK 自动发现 | ⬜ 未做（[[agent-workspace-files]] 承接） |
| 12 | tools.dify_tools | L3 | 标准 MCP→路线二（.mcp.json）；**Dify 工具桥接→平台核心能力，独立后续工程** | ⬜ 未做 |
| 13 | tools.cli_tools | L3 | 自动安装管线先不做（独立后续）；内部阶段编辑者手动装 | ⬜ 未做 |
| 14 | config_note/memory | L3 | CLAUDE.md 走路线二；memory.artifacts 结构化概念先不碰 | ⬜ 未做（[[agent-workspace-files]] 承接） |
| 15 | env.variables | L3 | 第一刀做：明文变量注入容器 env；顺带补容器链 env 注入通道 | ✅ c423f095 |
| 16 | env.secret_refs | L3 | 先不做，独立后续项（与 12 一批）；存储方式留待独立设计 | ⬜ 未做 |
| 17 | config_files/files.files | L3 | 路线二文件管理，上传落 workspace；跟目录快照一致 | ⬜ 未做（[[agent-workspace-files]] 承接） |
| 18 | knowledge.sets | L4 | RAG 要做，形态=知识库包装成检索工具/MCP；归 12 批次，后续工程 | ⬜ 未做 |
| 19 | human.* | L4 | 不做；"人在环路"走 HITL 审批线 | ⬜ 不做 |
| 20 | app_features | L4 | 仅保留开场白+建议问题（纯前端）；语音/审核/答后建议 不做 | — 纯前端 |
| 21 | app_variables | L4 | 不做；"带参启动"将来单独设计 | ⬜ 不做 |
| 22 | sandbox | L4 | **明确不做**，与固定容器规格冲突；资源分级是平台运维能力 | ⬜ 不做 |
| 23 | misc_legacy | L4 | 丢弃 | ⬜ 不做 |
| 24 | schema_version | 元 | 不注入，仅解析用 | — |

> 状态列（2026-09-02 代码核实）：✅ 已落地 | ◑ 部分 | ⬜ 未做/不做 | — 不适用。L1/L2 结构化注入随 `c423f095` 完成；L3 文件类整体未做，其中 `.claude` 文件编辑/管理由 [[agent-workspace-files]] 承接；permission_mode（决策 5）因依赖 HITL 反向通道仍未做。

---

## L1 核心身份

### 1 — prompt.system_prompt：追加式

**决策**：追加式（`system_prompt` 用 claude_code preset + append agent 人设），非替换式。

**理由**：整个平台围绕 Claude Code 工具能力建，追加式保留 Claude Code 的工具调用规范/文件操作纪律底座，agent = "会用工具的专家"；替换式会丢掉底座、退化成纯角色对话体，浪费容器里的 Bash/Edit/Skills。旧链用的是替换式（`--system-prompt`）。

**实现注**：SDK `ClaudeAgentOptions` 追加式对应 preset+append 形态，实现时按 0.2.152 核准确字段名。

> **【已落地 c423f095】** `build_launch_options_config` 产出 `system_prompt_append`（`config_injection.py:104`），经 `AGENT_RUNNER_LAUNCH_CONFIG` env 传入容器，Runner 侧重建为启动参数。

### 2 — model：只认 Anthropic 官方

**决策**：只认 Anthropic 官方模型；`model` 三段式（plugin_id/model_provider/model）解析后校验 `model_provider == anthropic`，非 anthropic 在配置校验/发布期拒绝；`model` 透传 SDK。

**理由**：与"基于 Claude Agent SDK"定位一致，注入逻辑简单（透传+校验，不转换）。兼容模型代理是 roadmap 独立后续项，不混入主线。

### 3-管道 — 模型配置接线（历史决策，Provider secret 入容器部分已废止）

> **后续决策覆盖（2026-09-17）**：第一刀曾把模型名、key、自定义 endpoint 经 `ensure` 注入容器；该做法会让 Bash/`/proc`/inspect 读取 Provider secret，现由 [Agent Node 内嵌模型代理](./agent-model-gateway-decisions.md) 覆盖。当前只把代理地址、逻辑模型名和无权限占位 auth 放入容器；真实 model/key/endpoint 由 Node 按 active snapshot 的显式 `credential_ref` 解析。以下内容保留为历史落地记录，不再是目标架构。

**历史决策**：把租户在「模型供应商」页配的模型名、key、自定义 endpoint 接进容器，让 SDK 按该租户配置调通。

**接线链**：
```
provision（create_agent_app_instance_task → create_instance → node ensure）：
  1. 解析 agent AgentSoulModelConfig.model → 模型名（Dify 模型名=Anthropic 官方 id，无需翻译层）
  2. get_anthropic_runtime_credentials(tenant, provider, model) → api_key + api_url（现成，只是这条链没调）
  3. model + api_key + api_url 穿过 ensure（现只收 app_id，需加参数）
  4. 注入容器 AGENT_RUNNER_MODEL / ANTHROPIC_API_KEY / ANTHROPIC_BASE_URL
```

**三项映射**：
| 配置 | 一期做法 |
|---|---|
| 模型名 | 从 `AgentSoulModelConfig.model` 解析 → `AGENT_RUNNER_MODEL`，替掉 node 级共享（现所有容器跑同一模型） |
| key | 租户自己的 key（模型供应商页凭证），按 tenant 解析 → `ANTHROPIC_API_KEY`（=3a） |
| endpoint | **透传租户 `anthropic_api_url`** → `ANTHROPIC_BASE_URL` |

**endpoint 出口约束 = 软约定**：运维要求租户把自定义 endpoint 配到同一个出口；**第一刀不做技术强制 egress 白名单**（内部可信阶段），随网络出口隔离到对外开放前再变硬强制。用户明确：不做强制，能把用户配置接进来即可。

**现状缺口（查实）**：容器模型/key/endpoint 全来自 node 级 host env（`agent_node.py:135` `_provider_env`，节点启动冻死、tenant-agnostic）。`NodeAgentClient.ensure` 只收 `app_id`；`ContainerManager.ensure`/`DockerAppRuntime.ensure_instance` 不收 per-app model/凭证；`provider_env` 启动冻结。能按租户解析的 `get_anthropic_runtime_credentials` 只被旧链 `worker.py:239` 调。整条 per-tenant 管道在新容器链**不存在**，需新建。

> **【已落地 c423f095】**（2026-09-02 核实）此缺口已补齐：`NodeAgentClient.ensure(app_id, runtime_env)`、`ContainerManager.ensure` / `DockerAppRuntime.ensure_instance` 均已加 `runtime_env` 参数；`create_agent_app_instance_task.resolve_runtime_env` 按租户解析凭证 + `build_runtime_env` 组装后穿过 ensure 注入容器。node 级 `_provider_env` 降级为兜底（租户 `runtime_env` 覆盖它，见 `docker_app_runtime.py:185`）。

**改动点**：`NodeAgentClient.ensure` 加 model/凭证参数；`ContainerManager.ensure`/`DockerAppRuntime.ensure_instance` 收 per-app 参数；`provider_env` 不再启动冻死，改为 per-app 解析注入。

### 3a — 凭证按 app/租户注入（历史过渡，已废止）

**当前决策**：租户凭据继续按 tenant 隔离存储，但不再注入 Agent 容器。Node 模型代理依据 physical instance 与 active snapshot 的显式 `credential_ref` 精确查询并解密；不得 fallback 到平台托管/default/env。第一刀的按 App env 注入只保留作历史说明。

**理由**：现状是 node 级共享一把 key（`agent_node.py:135`），多租户安全洞。凭证纪律：`credential_ref` 存引用不存明文，运行时从租户凭证库解析，不信 payload，不落 snapshot/log/git。

**现状**：`get_anthropic_runtime_credentials`（`credentials.py:36`）能解析，但只接了旧链；新容器链凭证从没跨过线（ensure body 空、消息 body 只有 text/files），容器只有 node 级 env key。

> **【已落地 c423f095】**（2026-09-02 核实）凭证已跨线：`resolve_runtime_env` → `_resolve_credentials(tenant_id, model_config)` 按租户解析真 key/endpoint，经 `build_runtime_env` 写入 `ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL` 进 ensure body 注入容器；`credential_ref` 纪律（不落 snapshot/log、运行时解析）维持不变。

### 3b — 平台托管 + 额度扣减（近期）

**决策**：平台托管（`HostedAnthropicConfig`）作为租户未配 key 时的 fallback；按租户额度扣减复用现成 `CreditPoolService`。

**血缘/成熟度**（git 查实）：平台托管 = 上游 Dify 框架能力（10 个 provider 之一，非我们家造），仅 CLOUD 版启用。额度扣减 = 上游 Dify quota + 我们家 `CreditPoolService`，成熟、在跑（RAG/插件/聊天链）、测试厚，但**与 agent 运行时零连接**。

**含义**：不用从零造轮子，工作量在"接线"。**唯一真新增**：容器跑完的用量（LLMUsage）须**可信回传到容器外**扣减（容器不可信，不能自报）——这块和第二期 session 持久化的"用量/配额"是同一块，合并做。

### 4 — model.model_settings：只注能生效的，UI 隐藏

**决策**：只注入能真正生效的（最多 `max_tokens`，待核准 SDK 落点）；温度/top_p/penalty/stop 等采样参数**不注入，UI 直接隐藏**（不显示，不做"不生效"标注）。

**理由**：Claude Agent SDK 跑 Claude Code CLI，不是裸 Chat Completions，不透传经典采样参数——这些字段在 agent 运行时无处可注。靠 prompt 软约束是伪实现，不做。

---

## L2 能力与安全

### 5 — sdk.permission_mode：菜单机制

**决策**：编辑者在 preview 定义 publish 下终端用户可选的 permission 参数集（**含 bypass**），终端用户在菜单内选；preview 下编辑者可直接用任意模式含 bypass。理由 = 编辑者对自己容器风险自担。

**安全前提（按爆炸半径分层，见下）**：bypass + Bash 仍会放大跨用户数据与网络出口风险；Provider secret 暴露不能以“内部可信”接受，现由 Node 内嵌模型代理强制容器零 Provider secret。

**HITL**：工具审批 UI 进待办，后续实现。

### 6 — sdk.allowed_tools：历史字段名与正确 SDK 语义

**决策校准**：产品意图是“编辑者配置模型可见工具集合”，但 SDK 中 `tools` 才是模型可见集合，`allowed_tools` 只是其中自动批准的子集，`disallowed_tools` 表示明确禁止；仅当权限仍需用户决定时才回调 `can_use_tool`。第一刀保留了历史字段 `sdk.allowed_tools` 作为工具选择输入，当前 runtime 将展开后的同一集合同时传入 `tools` 与 `allowed_tools` 并固定 bypass，因此只完成集合接线，不代表权限模型完成。

完整拆分由 [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) 决定。工具分类引用 `web/features/agent-v2/agent-composer/builtin-tools.ts` 的 visible/hidden/disabled/dependency 定义，不在 ADR 复制固定清单。

### 7 — sdk.disallowed_tools：不暴露，仅平台兜底

**决策**：不作为独立配置项暴露给编辑者（白名单已够表达）；仅留作平台内部兜底（SDK 若有隐式默认工具，实现时核实关闭）。

### 8 — sdk.max_turns：默认 200 失控保护

**决策**：注入配置默认值 200，替掉"用 SDK 默认"现状；不在 UI 暴露。

**理由**：成本/失控保护（防死循环烧钱），非产品行为；"轮次"对普通编辑者难理解，第一刀不放出。

### 9 — sdk.effort：默认 high

**决策**：注入配置默认 `high`；不在 UI 暴露。

**SDK 已核实**：0.2.152 原生支持 `ClaudeAgentOptions.effort`（`types.py:2218`，Literal low/medium/high/xhigh/max），真下发 `--effort`（`subprocess_cli.py:767`）。配置模型只允许 low/medium/high（SDK 子集，透传 OK）。另有 `thinking` 通道（adaptive/enabled/disabled）可精细控制思考预算，配置模型无对应字段，第一刀不碰。

### 10 — sdk.max_budget_tokens：保持 None

**决策**：保持 `None`（不设单次硬顶）；成本失控靠 max_turns（200）兜底 + 3b 租户配额治理；不在 UI 暴露。

**理由**：单次 token 硬顶的数难拍准（低了误伤长任务，高了没意义）；真正的成本治理交给 3b 的租户级累计配额，那才是对的层次。

---

## L3 知识与连接（大部分走路线二，见判断二）

### 11 — 技能：路线二

编辑者直接编辑容器 `.claude/skills/`，SDK `setting_sources` 自动发现。不做 config→文件解包注入管线。

### 12 — tools.dify_tools：拆两条

- **标准 MCP server** → 路线二（编辑 `.mcp.json`）。
- **Dify 内部工具/插件桥接** → **平台核心能力，要做，独立后续工程**。约束（规划时勿丢）：容器内工具调用经 MCP 协议桥回 Dify 插件/工具系统（builtin/api/workflow/plugin）；`credential_ref` 解析必须在容器外（桥接层持凭证、容器只发调用）；涉及 runtime_parameters + 租户边界。一整块子系统。

### 13 — cli_tools：自动安装先不做

自动安装管线（声明式 install_commands + 执行时机 + 失败处理 + 风险授权）记为后续工程（与 12 一批）；内部阶段编辑者用路线二文件/Bash 能力手动装。

### 14 — config_note/memory：CLAUDE.md 走路线二

CLAUDE.md（config_note + 文本记忆）走路线二文件编辑器；`memory.artifacts` 结构化记忆概念先不碰，将来需要再评估。

### 15 — env.variables：第一刀注入

明文普通变量第一刀做，注入容器 env（通道 C）。**顺带补齐**：`SdkExecutionConfig` 与新容器链当前**无 env 字段**，需加"把声明的 env 注入容器"通道（通道 C 从"有接口没人用"到真能用）。

### 16 — env.secret_refs：先不做

密钥先不做，独立后续项（与 12 工具桥接一批规划）；存储方式留待独立设计时定。**用户明确决定：不现在钉死"只存加密引用、禁明文 value"纪律。**

**风险备注（非约束）**：`AgentSoulConfig` 当前明文 JSON 存储不加密（`JSONModelColumn`）。若 secret_refs 用 `value` 字段存明文密钥，会明文落进 `AgentConfigDraft`/`AgentConfigSnapshot`。当前该字段是纯空壳 schema（无 service/resolver/运行时注入），无人填写。存储方式（明文/加密引用/加密 value）留待该项独立设计时决定。

### 17 — config_files/files.files：路线二文件管理

编辑者上传/管理文件，落容器 workspace（`POST /nodes/apps/{app_id}/files` 接口已通）；跟目录快照分阶段一致。

---

## L4 Dify 聊天应用包袱（非 Claude 原生概念）

### 18 — knowledge.sets（RAG）：做，但形态变

**决策**：RAG 要做，但形态 = **知识库包装成检索工具/MCP 让 agent 按需调用**，不是"注入 knowledge 配置"。归第 12 项工具桥接批次，后续工程。

**理由**：Dify RAG 在编排层预检索塞 prompt；Claude Agent 是自主体，更适合把知识库暴露成工具让它自己决定何时检索。技术形态与工具桥接同类。

### 19 — human.*：不做

人工介入不做。"人在环路"的对应物是 HITL 工具审批（已在待办），不复用聊天应用的转人工字段。

### 20 — app_features：仅留纯前端项

- **开场白 opening_statement、建议问题 suggested_questions** → 保留，**纯前端渲染，不涉运行时注入**。
- **TTS/STT、内容审核、答后建议问题** → 不做。

### 21 — app_variables：不做

会话级结构化输入变量与 agent 自然语言交互模型不合。"带参启动 agent"将来单独设计。

### 22 — sandbox：明确不做

**与已定架构冲突**：第一期定"一 App 一容器、固定规格、固定 `/app-data/workspace` cwd"。自定义镜像/CPU/工作目录推翻固定容器模型 + 巨大安全面（自定义镜像=任意代码）。固定容器规格是平台约束，不开放配置。资源分级将来是平台运维能力，非 agent 配置项。

### 23 — misc_legacy：丢弃

历史兼容占位，不注入、不暴露。

---

## 消息链路与交互缺口（模型消息如何到前端 + 交互能力）

### 链路事实（查实）

模型消息到前端 = **两次转换（容器内）+ 三跳字节透传**：
- **Layer 1 SDK→中性 union**（`claude_agent_sdk_runtime.py:115` `SdkMessageTranslator`）：`StreamEvent`→`SdkTextDelta`（文本增量）；`AssistantMessage` 的 `ToolUseBlock`→`SdkToolEvent(tool_use)`、`TextBlock`→仅当未见增量时补发（`_saw_partial_text` 去重）；`UserMessage.ToolResultBlock`→`SdkToolEvent(tool_result)`；`ResultMessage`→`SdkResult`。未知类型（SystemMessage/thinking/RateLimit）→ `return []` **丢弃**。中性 union 仅三种：`SdkTextDelta | SdkToolEvent | SdkResult`。
- **Layer 2 中性→SSE**（`session_actor.py:176` + `sse_events.py`）：`SdkTextDelta`→`message`；`SdkToolEvent`→`agent_thought`；`SdkResult` 成功→`message_end`、中断→`error`/`agent_stopped`；每轮开头 `message_accepted`。带单调 `sequence`。
- **Layer 3-5**：Node（`runner_proxy.py:72`）、Console（`preview_sessions.py:248` `_sse_response` gevent）字节透传不改；Node 只偷看 `sdk_session_id`。前端（`session-transport.ts` + `session-command-state.ts`）解析。
- **线上事件词表（5）**：`message_accepted`、`message`、`agent_thought`、`message_end`、`error`。

### 四项缺口与处置

| 缺口 | 现状 | 处置 | 成本 |
|---|---|---|---|
| **工具调用实时渲染** | `agent_thought` 已在线上、前端解析进 `raw`，但 reducer/hook **故意丢弃不实时渲染**（`session-command-state.ts:68` 只推进 sequence）→ agent 调 Bash/Read 时前端空白，像卡住 | ✅ **第一刀做**：纯前端接线（数据已在线上），reducer/hook 接上 | 低 |
| **限流等系统消息** | 历史基线曾在 Layer 1 静默丢弃；当前后端已存在 `SdkSystemNotice` + SSE `system_notice` 的部分实现，前端消费/E2E 仍需核对 | ◑ 后端部分实现；独立需求补闭环 | 低 |
| **问答/审批 HITL 双向通道** | 反向回答通道仍缺失，且 AskUserQuestion / ExitPlanMode 当前被工具策略过滤 | ⬜ 独立需求，不属于第一刀 | 高 |
| thinking 透出 | `_extract_text_delta` 只认 `text_delta`，thinking 块从源头丢弃；与 effort=high 矛盾（花了深度推理却看不见） | ❌ **一期暂不做**（用户明确） | — |

### 问答/审批 HITL 双向通道（历史决策背景；现已拆为独立需求）

**缺口本质**：SDK 有完整**双向控制协议**（`can_use_tool` 回调、interrupt、set_permission_mode），但我们的链路**整条单向**——Runner 只收 `SendMessageCommand`/`StopCommand`，没有"回答进行中的问题/审批"的通道；发新消息只会起**新 run**，解不开在途的 `can_use_tool` 请求。

**两类交互（按当前事实校准）**：
1. **权限审批（HITL）**：`tools` 控制模型可见集合，`allowed_tools` 是自动批准子集，`disallowed_tools` 明确禁止；只有仍需交互的权限判定才调用 `can_use_tool`。当前 `build_options` 将同一集合传给 `tools`/`allowed_tools`，固定 bypass 且不传回调，因此没有真实审批点。
2. **AskUserQuestion / ExitPlanMode**：当前被工具策略标为 disabled 并在启动前过滤，不会作为普通 `ToolUseBlock` 流到前端。独立需求必须先解除过滤，再按本地 0.2.152 wheel Probe 的真实回调行为设计交互。

**要打通的反向通道（runtime→前端全链路）**：
1. runtime：`build_options` 去 bypass、传 `can_use_tool` 回调（接决策 5 permission 菜单）。
2. 中性 union + SSE：新增消息类型（如 `permission_request`/`question`）+ 对应 SSE 事件。
3. Runner/Node 新端点：如 `POST /sessions/{id}/permissions/{request_id}`，把回答路由回挂起的控制请求。
4. SessionActor：writer 接第三种命令（回答），解开在途 `can_use_tool`，而非只起新 run。
5. 前端：审批 UI / 问题选项 UI。

**★ HITL ↔ permission 强绑定（保留的顺序依赖）**：SDK 0.2.140 起 string prompt 已可与 `can_use_tool` 共用控制通道，不再需要等待 SDK 补齐该前置；但 AgentForge 产品 HITL 尚未实现。开放需要交互的 permission 路径前，仍必须先打通并验证 HITL，否则在途 run 无法获得回答。具体哪些调用触发 `can_use_tool` 必须以锁定的本地 `claude-agent-sdk==0.2.152` wheel Probe 为准，不能简化为“所有非 bypass 工具都会回调”。

**范围演进说明**：早期讨论曾把 HITL、限流与 L3 纳入“第一刀”；实现收敛后，第一刀完成范围明确为 L1/L2 结构化注入，HITL/permission、Publish 与 L3 均拆为独立需求。此处保留历史背景，不再作为 Config Injection 的完成标准。

---

## 安全三条（按爆炸半径分层，非按内外部）

当前使用者全是**内部可信用户**，公网级隔离不在内部阶段做。按爆炸半径分：

| 风险 | 爆炸半径 | 处置 |
|---|---|---|
| 共享 key 明文可读（bypass+Bash 可 echo） | **整租户/平台** | 历史 3a 的 per-app 明文注入仅是过渡实现，现由 [Agent Node 内嵌模型代理](./agent-model-gateway-decisions.md) 取代：容器零 Provider secret，不使用所谓短期 Provider token；Node 按物理容器身份与显式 `credential_ref` 解密并代理请求 |
| 跨用户数据（共用容器 workspace 互读） | 单容器 | 推到对外开放前 |
| 网络出口（Bash 自由发请求探内网） | 单容器 | 推到对外开放前 |
| 无 HITL 审批 UI | — | 待办，后续实现 |

"编辑者对自己容器风险自担"仅在"容器里没有别人的秘密、也碰不到别人"时成立——故整租户半径那条不推后（0 增量并入 3a）。

---

## 第一刀边界与后续分批

**第一刀（让 preview 从裸运行时→真正作为 agent 运行，删旧链前置）**：

> **实现进度（2026-09-02 核实）**：下列 ✅ 项随 `c423f095` 落地；⬜ 项仍未做。第一刀并非整体完成——结构化注入（L1/L2）done，文件能力与 HITL 通道未 done。

- ✅ L1/L2 结构化注入（通道 A）：prompt 追加、model、凭证 3a、工具白名单、max_turns/effort。（**permission 菜单除外**——见下）
- ⬜ L3 路线二文件能力：一个文件编辑器 + 文件管理，统管技能/MCP文件/CLAUDE.md/附件。→ 由 [[agent-workspace-files]] 承接。
- ◑ 零散：✅ env.variables 注入（补 env 通道）done；开场白/建议问题（纯前端，另计）。
- ✅ **模型配置接线（3-管道）**：model名+key+endpoint 穿过 ensure 注入容器——硬前置。
- ⬜ **permission 菜单（决策 5）**：仍硬编码 bypass，依赖下面的 HITL 通道，未做。
- ⬜ **消息链路缺口**：工具调用实时渲染（低）、限流等系统消息透出（低）、**问答/审批 HITL 双向通道（高，架构级，单独子任务）**。

**独立后续工程**：Dify 工具桥接（12，核心能力）、RAG 检索工具（18）、cli_tools 自动安装（13）、agent 密钥库（16）。

**对外开放前必做**：目录快照、跨用户隔离、网络出口隔离（endpoint egress 硬强制）、3b 平台托管+额度扣减（含 usage 可信回传）。

**明确不做**：sandbox、语音/内容审核、app_variables、人工介入、misc_legacy、thinking 透出（一期）。

---

## 前端待办（实现阶段）

- 模型调参区移除采样参数展示（隐藏，非灰掉）。
- Bash + bypass 组合的风险提示。
- **工具调用实时渲染**（`agent_thought` 已在线上，reducer/hook 接上）。
- **限流等系统消息提示**。
- **HITL 审批 UI + AskUserQuestion 问题选项 UI**（配合双向通道）。
- permission 菜单（编辑者定义 publish 可选项）。
- 文件编辑器 + 文件管理（`.claude/` 配置目录 + workspace 附件）。

## 待核实项（实现前回查）

- SDK 0.2.152 追加式 system_prompt 的确切字段形态（决策 1）。
- `max_tokens` 在 SDK 的确切落点（决策 4）。
- `SdkExecutionConfig`/容器链补 env 字段的改动面（决策 15）。
- HITL 双向通道：中性 union 新消息类型 + SSE 事件 + Runner/Node 回答端点 + SessionActor 第三种命令的完整改动面（消息链路缺口）。
