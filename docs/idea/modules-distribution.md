# 分发模块 — 生态流通基础设施

分发层解决如何将 Agent 能力从创建者流转到使用者的问题。提供标准化的打包格式、版本管理、市场化流通机制，使 Skills、Agents、Hooks、MCP/LSP Servers 等组件以可安装、可更新、可分享的单元形态在个人、团队、社区之间流动。分发层是平台从单人工具进化为生态平台的关键基础设施。

## Plugins 插件分发系统

可分发扩展包机制，将 Skills/Agents/Hooks/MCP/LSP 打包为可安装、可更新、可分享的单元，通过 Marketplace 分发。

**核心能力：**
- 多组件打包：将 Skills/Agents/Hooks/MCP/LSP 打包为单一安装单元
- 语义化版本管理与一键更新
- 三级作用域安装：user 全局 / project 团队共享 / local 个人项目级
- Marketplace 多源分发：官方/社区/团队私有
- Token 开销透明化：always-on（始终注入 skill descriptions）+ on-invoke（调用时产生成本）两层成本模型
- 完整 CLI 生命周期：install/uninstall/update/enable/disable/validate/init/tag

**平台映射：**
- 可视化 Plugin Marketplace：浏览/搜索/安装/卸载插件界面
- 管理员配置租户级插件白名单和私有 Marketplace 源
- 三级作用域安装（user/project/local）独立存储
- 展示每个插件的 Token 开销、组件清单、版本历史
- 在线 Plugin Builder（填写 plugin.json + 上传组件 + validate 校验 + Token 开销估算 + 一键发布）
- 支持启用/禁用开关、版本锁定、自动更新策略
- 支持配置多个 Registry 源对接外部社区和企业 Marketplace

**市场化：** 核心载体。Plugin 是市场的高级交易形态，六大可交易制品的统一打包容器。

---

## Marketplace 架构设计

### 品类体系

| 品类 | 来源模块 | 说明 |
|------|----------|------|
| Skills 技能包 | 知识层 | 自包含知识单元，市场主力商品 |
| Agent 定义模板 | 通用层 | 按领域/模式分类的 Agent 配置 |
| MCP 连接器 | 能力层 | JSON 声明式服务器配置包 |
| Hook 规则包 | 能力层 | 安全/审计/CI-CD 模板集合 |
| 工作流脚本 | 编排层 | JavaScript 编排经验沉淀 |
| 综合插件 Plugin | 分发层 | 多种组件打包为单一安装单元 |
| Rules 规范包 | 知识层 | 技术栈编码规范/行业合规模板 |
| 团队模板 | 编排层 | Agent Teams 角色组合方案 |
| 配置预设 | 通用层/运行层 | Settings/CLI Flags 参数组合 |
| Memory 模板 | 知识层 | 项目记忆模板/代理经验包 |

### 治理机制

- **依赖图管理：** Agent 引用 Skills 和 MCP Server，Command 引用 Agents，工作流引用 agentType 和 Skill。安装时自动解析依赖图并提示安装缺失组件
- **版本兼容性：** 配置格式向前兼容，市场模板标注最低平台版本要求，支持语义化版本锁定
- **安全审核：** 工具型 Skill 的外部 CLI 依赖需标注前置条件；API 调用型 Skill 的敏感端点信息需审核；Hook 的 command 脚本需沙箱校验；managed-settings 级配置不适合市场流通
- **多源分发：** 支持平台官方源、社区公开源、企业私有源（类似 npm registry），团队可建立仅内部可见的私有 Marketplace

### 商业模式

- 免费+付费混合模式，按 Token 开销和组件复杂度做定价参考
- always-on 类制品产生持续成本，on-invoke 类制品仅调用时产生成本，据此设计按用量计费、订阅制或一次性购买
- 支持 fork/定制（用户基于市场制品修改为自己的版本），鼓励社区生态演化
- 提供安装量统计、用户评分、星标收藏、使用量排行等社区功能
- 工作流执行完成后提供「一键发布到市场」入口，降低分享门槛

### 外部集成

支持对接外部 Claude Agent 生态平台、企业内部 Artifactory 等外部 Registry 源，实现跨平台插件流通。插件的 `plugin.json` 清单格式保持与 Claude Code 原生格式兼容，降低迁移成本。
