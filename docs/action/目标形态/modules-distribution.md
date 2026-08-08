# 分发模块 — 能力打包与生态流通

分发层解决如何将平台能力从创建者流转到使用者的问题。当前基于已生产运行的 Plugin Daemon（Go 独立服务）和 Marketplace 远程市场两大基础设施，提供标准化的打包格式、版本管理、安装/卸载生命周期和市场化流通机制。AgentForge 新品类（Skills/Rules/Hooks/Commands）将作为扩展 manifest 类型注册到现有 Plugin Daemon，实现增量扩展而非重建。

---

## 1. Plugins 插件分发系统

### 1.1 当前架构（已生产验证）

#### Plugin Daemon — 核心运行时

独立的 Go 服务进程，负责插件的安装、加载、隔离执行和生命周期管理。

| 属性 | 值 |
|------|-----|
| Docker 镜像 | `langgenius/dify-plugin-daemon:0.6.3-local` |
| 默认端口 | 5002（通过 `PLUGIN_DAEMON_URL` 配置） |
| 通信协议 | HTTP JSON API |
| 认证 | `PLUGIN_DAEMON_KEY` 共享密钥 |
| 存储 | 独立 PostgreSQL schema `dify_plugin` + 文件系统 `/app/storage` |
| 超时 | `PLUGIN_DAEMON_TIMEOUT`（默认 600s） |

#### Python 端插件通信代理

`api/core/plugin/impl/` 目录下，每个能力类型对应一个代理客户端，统一继承 `BasePluginClient`：

| 代理 | 文件 | 职责 |
|------|------|------|
| PluginToolManager | `tool.py` | 工具提供者发现、调用、凭证验证 |
| PluginModelClient | `model.py` | 模型提供者元数据、推理调用 |
| PluginTriggerClient | `trigger.py` | 触发器提供者、事件分发、订阅 |
| AgentStrategy 代理 | `agent.py` | Agent 策略提供者管理 |
| DatasourceClient | `datasource.py` | 数据源提供者管理 |
| PluginEndpointClient | `endpoint.py` | 自定义 HTTP 端点管理 |
| OAuth 代理 | `oauth.py` | 插件 OAuth 凭证交换 |

#### 反向调用机制

`api/core/plugin/backwards_invocation/` — 插件运行时回调宿主平台的通道：

| 模块 | 用途 |
|------|------|
| `tool.py` | 插件调用宿主侧已注册的工具（builtin/custom/plugin/mcp） |
| `app.py` | 插件获取 App 信息、调用 App 能力 |
| `model.py` | 插件调用宿主侧已配置的模型 |
| `node.py` | 插件调用节点执行 |
| `encrypt.py` | 插件请求宿主加解密 |

### 1.2 工具系统四类桥接

当前工具系统由四类工具共存，统一通过 `ToolManager` 管理：

| 工具类型 | 目录 | 特征 |
|----------|------|------|
| Builtin | `core/tools/builtin_tool/` | 平台内置，Python 实现，随部署发布 |
| Custom | `core/tools/custom_tool/` | 用户通过 API Schema 自定义的工具 |
| Plugin | `core/tools/plugin_tool/` | Plugin Daemon 注册的外部工具 |
| MCP | `core/tools/mcp_tool/` | MCP 协议接入的外部服务器工具 |

**AgentForge 工具桥接设计**：Claude Agent SDK 的 `tools` 参数将包装上述四类工具基类实例，通过统一的 Tool Adapter 暴露为 SDK 可调用的工具定义。

### 1.3 核心能力

| 能力 | 当前状态 | 说明 |
|------|----------|------|
| 多品类打包 | 已实现 | Tool/Model/Extension/AgentStrategy/Datasource/Trigger |
| 安装/卸载/升级 | 已实现 | 通过 Plugin Daemon HTTP API |
| 安装任务追踪 | 已实现 | 异步安装、状态轮询、失败重试 |
| Bundle 批量安装 | 已实现 | 多插件捆绑包一次性安装 |
| 租户隔离 | 已实现 | 每个操作带 `tenant_id` 路由 |
| 凭证管理 | 已实现 | 加密存储、Plugin Daemon 密钥授权 |
| 版本管理 | 已实现 | `latest_version`/`latest_package_identifier` 追踪 |
| 调试模式 | 已实现 | Remote source 直连开发中插件 |
| 反向调用 | 已实现 | 插件回调宿主工具、模型、App |

### 1.4 AgentForge 扩展方向

新品类作为扩展 manifest 类型注册到现有 Plugin Daemon，复用已有的安装/生命周期/隔离基础设施：

| 新品类 | Manifest 类型 | 说明 |
|--------|---------------|------|
| Skills | `skill` | 自包含知识单元，注入 Agent System Prompt |
| Rules | `rule` | 路径敏感规则包，条件触发 |
| Hooks | `hook` | 生命周期钩子脚本（pre/post） |
| Commands | `command` | 可调用的 Slash Command 定义 |

**设计原则**：
- 不新建独立 Daemon；扩展 PluginCategory 枚举 + PluginDeclaration.Plugins 字段
- 新品类共享现有 install/uninstall/upgrade 通道
- Token 开销由品类特征决定：Skills/Rules 为 always-on（注入 context），Hooks/Commands 为 on-invoke

**市场化：** 核心载体。Plugin 是市场的高级交易形态，所有可交易制品的统一打包容器。

---

## 2. Marketplace 架构设计

### 2.1 当前实现

#### 远程市场 API

| 属性 | 值 |
|------|-----|
| API 基地址 | `https://marketplace.dify.ai`（`MARKETPLACE_API_URL` 配置） |
| 超时 | 30s |
| 核心接口 | `/api/v1/plugins/download`、`/api/v1/plugins/batch` |
| 版本标识 | 请求头 `X-Dify-Version` |

#### 前端 Marketplace 路由

当前已有的前端路由和组件：

```
web/app/(commonLayout)/marketplace/     -- 市场浏览页
web/app/(commonLayout)/plugins/         -- 已安装插件管理页
web/app/components/plugins/marketplace/ -- 市场组件集
  ├── index.tsx                         -- 主入口
  ├── plugin-type-switch.tsx            -- 品类切换
  ├── query.ts                          -- 搜索查询逻辑
  ├── hooks.ts                          -- 数据获取 hooks
  ├── state.ts / atoms.ts              -- Jotai 状态管理
  └── marketplace-install-permission-provider.tsx -- 安装权限控制
```

技术栈：@orpc/client + TanStack Query + Jotai

### 2.2 品类体系

#### 当前已支持品类

| 品类 | 前端 Key | 后端 Category | 说明 |
|------|----------|---------------|------|
| 工具 | `tool` | `Tool` | 外部工具提供者 |
| 模型 | `model` | `Model` | LLM/Embedding/TTS 等模型提供者 |
| Agent 策略 | `agent` | `AgentStrategy` | Agent 推理策略 |
| 扩展 | `extension` | `Extension` | 通用扩展能力 |
| 数据源 | `datasource` | `Datasource` | 外部数据源连接 |
| 触发器 | `trigger` | `Trigger` | 事件驱动触发器 |
| 捆绑包 | `bundle` | - | 多插件组合安装 |

#### AgentForge 扩展品类（规划）

| 新品类 | 来源模块 | 说明 |
|--------|----------|------|
| Skills 技能包 | 知识层 | 自包含知识单元，Agent 能力增强 |
| Rules 规范包 | 知识层 | 编码规范/行业合规/路径敏感规则 |
| Hook 规则包 | 能力层 | 安全/审计/CI-CD 生命周期钩子 |
| Command 定义 | 通用层 | Slash Command 可复用定义 |
| Agent 模板 | 通用层 | 按领域/模式分类的 Agent 配置包 |
| MCP 连接器 | 能力层 | JSON 声明式 MCP Server 配置 |
| Memory 模板 | 知识层 | 项目记忆模板/经验包 |

### 2.3 治理机制

#### 当前已实现

- **版本兼容性**：`minimum_dify_version` 字段约束平台最低版本
- **废弃管理**：`status=deleted` + `deprecated_reason` + `alternative_plugin_id` 提供迁移路径
- **租户隔离**：每个 Daemon API 调用携带 `tenant_id`，数据天然按租户隔离
- **安装权限**：前端 `marketplace-install-permission-provider.tsx` 控制安装权限
- **资源声明**：`PluginResourceRequirements` 声明内存等资源需求

#### AgentForge 扩展治理（规划）

- **依赖图管理**：Agent 引用 Skills/MCP，Command 引用 Agents；安装时自动解析依赖
- **安全审核**：Hook command 脚本沙箱校验；Skill 外部 CLI 依赖标注前置条件
- **多源分发**：支持官方源、社区公开源、企业私有源
- **Token 开销透明化**：区分 always-on（context 注入）和 on-invoke（调用时）两层成本

### 2.4 商业模式

- 免费+付费混合：按 Token 开销和品类复杂度做定价参考
- always-on 品类（Skills/Rules）产生持续 context 成本 → 适合订阅制
- on-invoke 品类（Tools/Hooks/Commands）仅调用时产生成本 → 适合按用量计费
- 支持 fork/定制：用户基于市场制品修改为自己的版本
- 社区功能：安装量统计、用户评分、星标收藏、使用量排行

### 2.5 外部集成

| 集成点 | 方式 | 说明 |
|--------|------|------|
| Marketplace 远程市场 | HTTPS API | 已实现，`marketplace.dify.ai` |
| GitHub Release | 包下载 | 已实现，`PluginInstallationSource.Github` |
| 企业私有 Registry | 扩展 `MARKETPLACE_API_URL` | 规划，支持多源配置 |
| Claude Agent 生态 | `plugin.json` 格式兼容 | 规划，降低跨平台迁移成本 |

---

## 3. 与现有系统的关系

```
┌────────────────────────────────────────────────────────────┐
│                    Frontend (Next.js 16)                     │
│  marketplace/ page ←→ plugins/marketplace/ components       │
│  @orpc/client + TanStack Query + Jotai                      │
└────────────────────┬───────────────────────────────────────┘
                     │ HTTP API
┌────────────────────▼───────────────────────────────────────┐
│                Python API (Flask 3.1)                        │
│  controllers/console/plugin_*.py                            │
│  core/plugin/plugin_service.py  ← 租户缓存 owner           │
│  core/plugin/impl/*             ← 能力代理客户端            │
│  core/helper/marketplace.py     ← Marketplace API 辅助     │
└──────┬─────────────────────────────────────┬───────────────┘
       │ HTTP (localhost:5002)               │ HTTPS
┌──────▼──────────────┐          ┌──────────▼──────────────┐
│   Plugin Daemon     │          │   Marketplace API       │
│   (Go, 独立进程)     │          │   marketplace.dify.ai   │
│   - 安装/卸载/升级   │          │   - 插件包下载          │
│   - 沙箱隔离执行     │          │   - 元数据批量查询      │
│   - 生命周期管理     │          │   - 版本发现           │
│   - 租户路由        │          │   - 废弃迁移指引        │
└─────────────────────┘          └─────────────────────────┘
```

**核心复用点**：Plugin Daemon 已具备完整的插件生命周期管理能力，AgentForge 新品类只需扩展 manifest schema 和品类枚举，不需要重建安装/隔离/执行基础设施。

---

## 4. 开发指南

### 新增插件品类扩展点

1. **后端枚举扩展**：`core/plugin/entities/plugin.py` → `PluginCategory` 枚举
2. **代理客户端**：`core/plugin/impl/` 下新增对应品类的 Client 类，继承 `BasePluginClient`
3. **Daemon manifest**：Plugin Daemon 侧注册新品类的 manifest schema
4. **前端品类**：`web/app/components/plugins/types.ts` → 品类枚举
5. **市场筛选**：`web/app/components/plugins/marketplace/constants.ts` → 品类映射

### 前端新功能增量添加

已有路由和组件框架支持增量扩展：
- 新品类 Tab：扩展 `plugin-type-switch.tsx` 中的选项
- 新查询逻辑：扩展 `query.ts` 和 `hooks.ts`
- 新安装流程：复用 `marketplace-install-permission-provider.tsx` 权限框架
