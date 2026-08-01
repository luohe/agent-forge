# 知识模块 — Agent 三层知识注入架构

知识层是 Agent 智能行为的基础燃料系统，管理和注入 Claude 执行任务所需的领域知识、编码规范和历史经验。三者构成分级知识注入架构：CLAUDE.md 始终加载 + Rules 按路径匹配懒加载 + Skills 按需显式调用。

## Skills 技能包

可复用的打包知识/能力单元，由 SKILL.md 指令和附属参考资料组成，按需注入 Agent 上下文以教会 Claude 完成特定领域操作。

**核心能力：**
- 两种加载模式：预加载（Agent Skill，启动时注入）和按需调用（Invoked Skill，Skill 工具显式触发），精细控制上下文占用
- 四种典型模式：API 调用型（原子操作）、生成型（模板+输出）、工具型（CLI 封装）、知识型（纯参考注入）
- 渐进式上下文加载：SKILL.md 为主入口，reference.md / examples.md 等附属文件按需引用
- 工具权限最小化：`allowed-tools` 白名单限定 Skill 可使用的工具范围
- 命名空间与目录分组：支持嵌套子目录实现分类组织

**平台映射：**
- 在线编辑 SKILL.md 正文与 frontmatter 元数据
- frontmatter 表单化配置（allowed-tools 多选、user-invocable 开关、model 下拉）
- 上传附属文件（reference.md、examples.md 等）
- 命名空间树形浏览
- 在 Agent 配置页勾选预加载 Skill
- 在 Command 编排中插入 `Skill()` 调用节点
- 版本变更追踪与回滚

**市场化：** 非常适合，市场主力商品。Skill 本质是自包含的知识包，无外部代码依赖，天然可导出/导入。支持 fork/定制。工具型 Skill 需标注前置依赖。

---

## Rules 路径规则

路径敏感的条件指令系统，通过 glob 模式匹配实现懒加载式知识注入。

**核心能力：**
- 路径作用域规则：通过 frontmatter `paths` glob 模式，仅在 Agent 触碰匹配文件时加载，零上下文占用
- 全局规则：无 `paths` 字段的 Rule 每次会话自动加载，等同于 CLAUDE.md 分片扩展
- 横切关注点注入：像 AOP 切面一样自动注入约束，不参与 Command-Agent-Skill 执行链路
- CLAUDE.md 拆分治理：超过 200 行上限时按作用范围拆分为独立 Rule
- 委派规则模式：指定目录强制委派给专属 Agent 处理

**平台映射：**
- frontmatter 可视化配置（paths glob 模式选择器，可从项目目录树勾选路径生成 glob）
- Markdown 正文编辑
- 规则列表视图（匹配路径 + 加载模式 + 摘要）
- 规则冲突检测（paths 交集矛盾提示）
- 规则生效预览（输入文件路径即可看到触发的 Rule）

**市场化：** 适合。轻量 Markdown 文件，按技术栈/行业/编码规范分类。

---

## Memory 记忆系统

五层持久化记忆体系，让 Claude 跨会话保持对项目、用户偏好和代理经验的理解。

**核心能力：**
- 五层记忆分层：CLAUDE.md → Rules → Auto Memory → /memory 命令 → Agent Memory
- 按路径懒加载：祖先目录启动时加载，子目录按需加载
- Auto Memory 自动分类：user/feedback/project/reference 四种类型
- Agent Memory 三种作用域隔离：user/project/local
- 多层级继承与隔离：根级全局生效，子目录领域隔离

**平台映射：**
- 项目级 CLAUDE.md 在线编辑器（支持根目录和子目录层级）
- Auto Memory 管理面板（偏好/反馈/项目状态/外部引用条目的 CRUD）
- Agent Memory 可视化（按代理维度展示经验知识，支持 project/user/local 作用域切换）
- 记忆用量监控（200 行上限提示）
- 记忆继承关系可视化（当前激活的记忆层）

**市场化：** 中等。Memory 模板和经验包可跨团队复用，但记忆内容的上下文敏感性较高。
