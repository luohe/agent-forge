# OpenAPI 接口清单

Blueprint: openapi
路由前缀: /openapi/v1

## 路由注册方式

- Blueprint: `bp = Blueprint("openapi", __name__, url_prefix="/openapi/v1")`
- 使用 Flask-RESTx `Namespace` (`openapi_ns`) 注册 Resource 类路由（path="/"，即直接挂载在 Blueprint 前缀下）
- SSO 相关端点使用 `@bp.route` 函数式注册（非 Resource 类）
- 统一通过 `ExternalApi` 包装，提供 Swagger 文档生成

---

## 1. 系统元信息 (index.py / _meta.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| HealthApi | GET /openapi/v1/_health | 健康检查接口，返回服务是否正常 | controllers/openapi/index.py |
| VersionApi | GET /openapi/v1/_version | 获取服务器版本号和 Edition（SELF_HOSTED/CLOUD），无需鉴权 | controllers/openapi/_meta.py |

## 2. 账户管理 (account.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| AccountApi | GET /openapi/v1/account | 获取当前账户信息，包括邮箱、所属工作空间列表和默认工作空间 | controllers/openapi/account.py |
| AccountSessionsSelfApi | DELETE /openapi/v1/account/sessions/self | 撤销当前会话（OAuth token） | controllers/openapi/account.py |
| AccountSessionsApi | GET /openapi/v1/account/sessions | 分页查询当前账户的活跃会话列表 | controllers/openapi/account.py |
| AccountSessionByIdApi | DELETE /openapi/v1/account/sessions/{session_id} | 按 ID 撤销指定会话 | controllers/openapi/account.py |

## 3. 应用管理 (apps.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| AppListApi | GET /openapi/v1/apps | 分页查询工作空间下的应用列表，支持按名称/模式过滤，RBAC 可见性控制 | controllers/openapi/apps.py |
| AppDescribeApi | GET /openapi/v1/apps/{app_id} | 获取单个应用的描述信息（基本信息、参数配置、输入 schema） | controllers/openapi/apps.py |

## 4. 应用 DSL 导入导出 (app_dsl.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| AppDslImportApi | POST /openapi/v1/workspaces/{workspace_id}/apps/imports | 导入 DSL YAML（inline 或 URL），创建或覆盖应用 | controllers/openapi/app_dsl.py |
| AppDslImportConfirmApi | POST /openapi/v1/workspaces/{workspace_id}/apps/imports/{import_id}:confirm | 确认挂起的 DSL 导入（大版本不匹配时需二次确认） | controllers/openapi/app_dsl.py |
| AppDslExportApi | GET /openapi/v1/apps/{app_id}/dsl | 导出应用当前草稿配置为 DSL YAML，可选包含加密凭证 | controllers/openapi/app_dsl.py |
| AppDslCheckDependenciesApi | GET /openapi/v1/apps/{app_id}/dependencies:check | 检查 DSL 导入后的插件依赖泄漏情况 | controllers/openapi/app_dsl.py |

## 5. 应用运行 (app_run.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| AppRunApi | POST /openapi/v1/apps/{app_id}:run | 运行应用（模式自适应：chat/completion/workflow），返回 SSE 流 | controllers/openapi/app_run.py |
| AppRunTaskStopApi | POST /openapi/v1/apps/{app_id}/tasks/{task_id}:stop | 停止正在运行的任务 | controllers/openapi/app_run.py |

## 6. 文件上传 (files.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| AppFileUploadApi | POST /openapi/v1/apps/{app_id}/files | 上传文件用于应用输入变量 | controllers/openapi/files.py |

## 7. 人工输入表单 (human_input_form.py) ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| OpenApiWorkflowHumanInputFormApi | GET /openapi/v1/apps/{app_id}/human-input-forms/{form_token} | 获取暂停中的人工输入表单定义 | ~~controllers/openapi/human_input_form.py~~ |
| OpenApiWorkflowHumanInputFormSubmitApi | POST /openapi/v1/apps/{app_id}/human-input-forms/{form_token}:submit | 提交人工输入表单响应 | ~~controllers/openapi/human_input_form.py~~ |

## 8. 工作流事件流 (workflow_events.py) ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| OpenApiWorkflowEventsApi | GET /openapi/v1/apps/{app_id}/tasks/{task_id}/events | 重连工作流运行的 SSE 事件流（支持状态快照和暂停续流） | ~~controllers/openapi/workflow_events.py~~ |

## 9. 工作空间管理 (workspaces.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| WorkspacesApi | GET /openapi/v1/workspaces | 获取当前账户所属的工作空间列表 | controllers/openapi/workspaces.py |
| WorkspaceByIdApi | GET /openapi/v1/workspaces/{workspace_id} | 获取指定工作空间详情 | controllers/openapi/workspaces.py |
| WorkspaceSwitchApi | POST /openapi/v1/workspaces/{workspace_id}:switch | 切换当前工作空间（服务端标记 current） | controllers/openapi/workspaces.py |
| WorkspaceMembersApi | GET /openapi/v1/workspaces/{workspace_id}/members | 分页查询工作空间成员列表 | controllers/openapi/workspaces.py |
| WorkspaceMembersApi | POST /openapi/v1/workspaces/{workspace_id}/members | 邀请新成员加入工作空间（需 admin/owner 权限） | controllers/openapi/workspaces.py |
| WorkspaceMemberApi | DELETE /openapi/v1/workspaces/{workspace_id}/members/{member_id} | 移除工作空间成员（需 admin/owner 权限） | controllers/openapi/workspaces.py |
| WorkspaceMemberApi | PATCH /openapi/v1/workspaces/{workspace_id}/members/{member_id} | 更新成员角色（需 admin/owner 权限） | controllers/openapi/workspaces.py |

## 10. 外部授权应用 (apps_permitted_external.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| PermittedExternalAppsListApi | GET /openapi/v1/permitted-external-apps | 外部 SSO 用户查询可访问的应用列表（EE 专属） | controllers/openapi/apps_permitted_external.py |
| PermittedExternalAppDescribeApi | GET /openapi/v1/permitted-external-apps/{app_id} | 外部 SSO 用户获取单个可访问应用的描述信息（EE 专属） | controllers/openapi/apps_permitted_external.py |

## 11. OAuth 设备授权流程 — 协议端点 (oauth_device.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| OAuthDeviceCodeApi | POST /openapi/v1/oauth/device/code | 创建设备授权码（RFC 8628），返回 device_code 和 user_code | controllers/openapi/oauth_device.py |
| OAuthDeviceTokenApi | POST /openapi/v1/oauth/device/token | 设备端轮询 token（RFC 8628），返回 authorization_pending/slow_down/token | controllers/openapi/oauth_device.py |
| OAuthDeviceLookupApi | GET /openapi/v1/oauth/device/lookup | 通过 user_code 查询设备授权状态（公开，预验证用） | controllers/openapi/oauth_device.py |

## 12. OAuth 设备授权流程 — 账户审批端点 (oauth_device.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| DeviceApproveApi | POST /openapi/v1/oauth/device/approve | 账户用户批准设备授权请求，铸造 OAuth token（需 console cookie 登录） | controllers/openapi/oauth_device.py |
| DeviceDenyApi | POST /openapi/v1/oauth/device/deny | 账户用户拒绝设备授权请求（需 console cookie 登录） | controllers/openapi/oauth_device.py |

## 13. OAuth 设备授权流程 — SSO 分支 (oauth_device_sso.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| sso_initiate (函数) | GET /openapi/v1/oauth/device/sso-initiate | SSO 发起：302 重定向到 IdP 授权页面（EE 专属） | controllers/openapi/oauth_device_sso.py |
| sso_complete (函数) | GET /openapi/v1/oauth/device/sso-complete | SSO 回调：IdP ACS 回调处理，设置 approval-grant cookie（EE 专属） | controllers/openapi/oauth_device_sso.py |
| approval_context (函数) | GET /openapi/v1/oauth/device/approval-context | SPA 读取 approval-grant cookie 中的 claims（EE 专属） | controllers/openapi/oauth_device_sso.py |
| approve_external (函数) | POST /openapi/v1/oauth/device/approve-external | 外部 SSO 用户批准设备授权，铸造 dfoe_ token 并清除 cookie（EE 专属） | controllers/openapi/oauth_device_sso.py |

---

## 接口统计

| 分类 | 接口数 |
|------|--------|
| 系统元信息 | 2 |
| 账户管理 | 4 |
| 应用管理 | 2 |
| 应用 DSL 导入导出 | 4 |
| 应用运行 | 2 |
| 文件上传 | 1 |
| 人工输入表单 | 2 |
| 工作流事件流 | 1 |
| 工作空间管理 | 7 |
| 外部授权应用 | 2 |
| OAuth 设备授权（协议） | 3 |
| OAuth 设备授权（账户审批） | 2 |
| OAuth 设备授权（SSO 分支） | 4 |
| **合计** | **36** |
