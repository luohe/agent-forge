# 知识模块 — Agent 三层知识注入架构

知识层是 Agent 智能行为的基础燃料系统，管理和注入 Agent 执行任务所需的领域知识、编码规范和历史经验。三者构成分级知识注入架构：Skills 按需注入可复用技能包 + Rules 按路径/条件匹配懒加载 + Memory 跨会话持久化经验记忆。

---

## 1. Skills 技能包

可复用的打包知识/能力单元，由 SKILL.md 指令和附属参考资料组成，按需注入 Agent 上下文以教会 Agent 完成特定领域操作。

### 1.1 核心能力

- **两种加载模式**：预加载（Agent Skill，启动时注入 `system_prompt`）和按需调用（Invoked Skill，通过 `Skill()` 工具显式触发），精细控制上下文占用
- **四种典型模式**：API 调用型（原子操作）、生成型（模板+输出）、工具型（CLI 封装）、知识型（纯参考注入）
- **渐进式上下文加载**：SKILL.md 为主入口，reference.md / examples.md 等附属文件按需引用
- **工具权限最小化**：`allowed-tools` 白名单限定 Skill 可使用的工具范围
- **命名空间与目录分组**：支持嵌套子目录实现分类组织

### 1.2 平台映射

| 层面 | 实现方式 |
|------|----------|
| 存储 | `agent_drive_files` 表，`is_skill=True` + `skill_metadata` TEXT 字段存储元信息；物理文件指向 `UploadFile`/`ToolFile` |
| 数据模型 | `AgentConfigSkillRefConfig`（Pydantic v2）持久化于 `AgentSoulConfig.config_skills` JSON |
| 租户隔离 | `(tenant_id, agent_id, key)` 唯一约束 + 索引 |
| 注入方式 | 预加载 Skill 通过 `AgentSoulConfig.config_skills` 列表注册，运行时展开为 `system_prompt` 片段；按需调用通过 `Skill()` 工具节点触发 |
| 版本管理 | `AgentConfigSnapshot` 不可变快照 + `AgentConfigRevision` 审计链 |
| 编辑 | `AgentConfigDraft` 草稿隔离编辑，发布后生成新 snapshot |

**前端交互：**
- 在线编辑 SKILL.md 正文与 frontmatter 元数据
- frontmatter 表单化配置（allowed-tools 多选、model 下拉）
- 上传附属文件（标准化后生成 zip 归档，`full_archive_key` / `full_archive_file_id`）
- 命名空间树形浏览
- 在 Agent 配置页勾选预加载 Skill
- 版本变更追踪与回滚

### 1.3 与现有 RAG 系统的协同

Skills 与 `core/rag/` 是**互补而非替代**关系：

| 维度 | Skills（指令注入） | RAG（检索增强） |
|------|-------------------|----------------|
| 注入时机 | 编译期/启动时静态拼装 | 运行时根据用户查询动态检索 |
| 内容形态 | 结构化指令、模板、参考文档 | 非结构化知识片段、文档段落 |
| 适用场景 | 确定性操作步骤、编码规范、API 调用模式 | 大规模知识库查询、语义相似度搜索 |
| 上下文消耗 | 固定占用，可预估 | 按检索 top_k 动态消耗 |
| 存储 | PostgreSQL `agent_drive_files` | 向量数据库（30+ 适配器）+ PostgreSQL `datasets` 表 |

**协作模式**：Agent 可同时配置 Skills（通过 `config_skills`）和 Knowledge Sets（通过 `knowledge.sets`），前者提供确定性操作指导，后者提供上下文相关的知识检索增强。

### 1.4 市场化

非常适合，市场主力商品。Skill 本质是自包含的知识包（SKILL.md + 附属文件的 zip 归档），无外部代码依赖，天然可导出/导入。支持 fork/定制。工具型 Skill 需标注前置依赖。

---

## 2. Rules 路径规则

路径敏感的条件指令系统，通过 glob 模式匹配实现懒加载式知识注入。

### 2.1 核心能力

- **路径作用域规则**：通过 frontmatter `paths` glob 模式，仅在 Agent 触碰匹配文件时加载，零上下文占用
- **全局规则**：无 `paths` 字段的 Rule 每次会话自动加载，等同于 CLAUDE.md 分片扩展
- **横切关注点注入**：像 AOP 切面一样自动注入约束，不参与主执行链路
- **CLAUDE.md 拆分治理**：超过 200 行上限时按作用范围拆分为独立 Rule
- **委派规则模式**：指定目录/文件模式强制委派给专属 Agent 处理

### 2.2 平台映射

| 层面 | 实现方式 |
|------|----------|
| 存储 | PostgreSQL JSONB 字段存储规则内容和 frontmatter 元数据，关联 `tenant_id` |
| 作用域 | 每条规则绑定 `(tenant_id, agent_id)` 或 `(tenant_id, project_id)`，支持全局和项目级 |
| 匹配引擎 | 后端实现 glob 模式匹配，根据当前操作文件路径筛选生效规则 |
| 注入方式 | 匹配的 Rule 内容拼接到 `system_prompt` 中，作为 `system-reminder` 片段注入 |
| 冲突检测 | 后端校验 paths 交集，前端可视化提示矛盾规则 |

**前端交互：**
- frontmatter 可视化配置（paths glob 模式选择器）
- Markdown 正文编辑
- 规则列表视图（匹配路径 + 加载模式 + 摘要）
- 规则冲突检测（paths 交集矛盾提示）
- 规则生效预览（输入文件路径即可看到触发的 Rule）

### 2.3 与现有系统的关系

Rules 与 RAG 无直接交互。Rules 是**编译期静态规则**，在 Agent 启动或文件操作时确定性注入；而 RAG 是**运行时动态检索**。两者共享同一套租户隔离机制（`tenant_id` 贯穿），但各自独立工作。

### 2.4 市场化

适合。轻量 Markdown 文件，按技术栈/行业/编码规范分类。导出为标准 frontmatter + markdown 格式，无平台依赖。

---

## 3. Memory 记忆系统

多层持久化记忆体系，让 Agent 跨会话保持对项目、用户偏好和代理经验的理解。

### 3.1 核心能力

- **分层记忆**：CLAUDE.md（项目常驻上下文）→ Rules（条件加载）→ Auto Memory（自动归类）→ Agent Memory（代理经验）
- **作用域隔离**：通过 `AgentSoulMemoryConfig.scope` 区分 user / project / local 级别
- **记忆制品**：`AgentMemoryArtifactConfig` 支持多种类型的记忆片段（id + type + name + url）
- **预算控制**：`AgentSoulMemoryConfig.budget` 控制记忆上下文消耗上限
- **Auto Memory 自动分类**：user/feedback/project/reference 四种类型

### 3.2 平台映射

| 层面 | 实现方式 |
|------|----------|
| 数据模型 | `AgentSoulMemoryConfig`（Pydantic v2）持久化于 `AgentSoulConfig.memory` JSON |
| 存储 | 嵌入 `agent_config_snapshots.config_snapshot` / `agent_config_drafts.config_snapshot` JSONB 字段 |
| 租户隔离 | 继承 Agent 模型的 `tenant_id` 约束 |
| 作用域 | `scope` 字段区分记忆级别；`artifacts` 列表管理具体记忆片段 |
| 注入方式 | 运行时根据 scope 和 budget 从记忆存储中检索，拼接到 Agent 上下文 |
| 版本管理 | 随 `AgentConfigSnapshot` 一同快照，保留完整历史 |

**前端交互：**
- 项目级 CLAUDE.md 在线编辑器（支持层级管理）
- Auto Memory 管理面板（偏好/反馈/项目状态/外部引用条目的 CRUD）
- Agent Memory 可视化（按代理维度展示经验知识，支持 scope 切换）
- 记忆用量监控（budget 上限提示）
- 记忆继承关系可视化（当前激活的记忆层）

### 3.3 与现有 RAG 系统的协同

| 维度 | Memory（经验记忆） | RAG（知识检索） |
|------|-------------------|----------------|
| 数据来源 | Agent 自身运行经验、用户偏好 | 外部文档、知识库 |
| 检索方式 | 按 scope 过滤 + budget 截断 | 向量相似度 + 关键词 + metadata filter |
| 持久化 | AgentSoulConfig JSON | 向量数据库 + PostgreSQL `datasets`/`documents` |
| 更新频率 | 每次会话结束可能更新 | 文档变更时重新索引 |

**协作模式**：
- Memory 中的项目状态记忆可辅助 RAG 查询意图理解
- RAG 检索结果可沉淀为 Memory artifacts（将频繁引用的知识片段缓存为记忆）
- 两者共享租户边界，确保跨会话数据不泄露

### 3.4 市场化

中等。Memory 模板和经验包可跨团队复用，但记忆内容的上下文敏感性较高。适合以"起始记忆模板"形式分发。

---

## 数据架构总览

```
┌─────────────────────────────────────────────────────────────────┐
│                    AgentSoulConfig (JSON)                        │
│  ┌──────────────┐  ┌──────────────┐  ┌───────────────────────┐  │
│  │ config_skills│  │   memory     │  │      knowledge        │  │
│  │ (Skill 引用) │  │ scope/budget │  │ sets → datasets → RAG │  │
│  │              │  │ artifacts    │  │                       │  │
│  └──────────────┘  └──────────────┘  └───────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
         │                   │                      │
         ▼                   ▼                      ▼
┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────┐
│ agent_drive_files│  │ PostgreSQL JSONB │  │    core/rag/        │
│ is_skill=True   │  │ (snapshot 内嵌)  │  │ 向量数据库 30+ 适配  │
│ skill_metadata  │  │                 │  │ retrieval_service    │
│ tenant_id 隔离  │  │                 │  │ tenant_id 隔离       │
└─────────────────┘  └─────────────────┘  └─────────────────────┘
```

### SDK 对接方式

| 知识类型 | SDK 参数 | 注入机制 |
|----------|----------|----------|
| Skills（预加载） | `system_prompt` 拼接 | 启动时将 Skill 内容序列化后拼入 system prompt |
| Skills（按需） | `Skill()` 工具调用 | 运行时通过工具接口加载 Skill 内容到当前上下文 |
| Rules | `system_prompt` 拼接 | 按文件路径匹配后以 `system-reminder` 形式注入 |
| Memory | `system_prompt` 拼接 | 按 scope/budget 检索后注入项目/用户级记忆 |
| Knowledge (RAG) | `tools` 或内置检索 | 通过 `AgentKnowledgeSetConfig` 配置，运行时调用 `core/rag/retrieval/` |
