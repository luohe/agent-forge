# OAuth & SSO API 接口清单

Blueprint: console（共用 console 蓝图）
路由前缀: /console/api
说明: 社交登录与 SSO 相关的认证端点，以 302 重定向形式工作

## 路由注册方式

- 注册在 `console_ns` namespace 下
- 使用 `@console_ns.route(...)` 装饰器定义路由
- 实际访问路径前缀为 `/console/api`

## 接口列表

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| OAuthLogin | /console/api/oauth/login/\<provider\> | GET | 发起 OAuth 社交登录流程（github/google），重定向到第三方授权页面 | controllers/console/auth/oauth.py |
| OAuthCallback | /console/api/oauth/authorize/\<provider\> | GET | 处理 OAuth 回调，完成登录并重定向回前端（附带 session cookie） | controllers/console/auth/oauth.py |
| OAuthDataSource | /console/api/oauth/data-source/\<provider\> | GET | 发起数据源 OAuth 授权（如 Notion），重定向到第三方授权页面 | controllers/console/auth/data_source_oauth.py |
| OAuthDataSourceCallback | /console/api/oauth/data-source/callback/\<provider\> | GET | 处理数据源 OAuth 回调，保存凭证后重定向回前端 | controllers/console/auth/data_source_oauth.py |
| OAuthDataSourceBinding | /console/api/oauth/data-source/binding/\<provider\> | GET | 获取数据源 OAuth 绑定列表 | controllers/console/auth/data_source_oauth.py |
| OAuthDataSourceSync | /console/api/oauth/data-source/\<provider\>/\<binding_id\>/sync | GET | 同步指定数据源绑定的页面/数据 | controllers/console/auth/data_source_oauth.py |

## 补充说明

### 社交登录支持的 Provider

| Provider | 说明 |
|----------|------|
| github | GitHub OAuth2 登录 |
| google | Google OAuth2 登录 |

### 请求流程

1. 前端重定向到 `GET /console/api/oauth/login/<provider>`
2. 后端生成授权 URL，302 跳转到第三方（GitHub/Google）
3. 用户授权后，第三方回调到 `GET /console/api/oauth/authorize/<provider>`
4. 后端完成账号创建/匹配，设置 session cookie，302 回前端

### Enterprise SSO 端点

Enterprise SSO 端点属于企业版功能，代码不在开源仓库中，但前端有相关调用：

| 接口路径（预期） | HTTP 方法 | 功能概述 |
|-----------------|-----------|----------|
| /console/api/enterprise/sso/saml/login | GET | 获取/跳转 SAML SSO 登录 URL |
| /console/api/enterprise/sso/oidc/login | GET | 获取/跳转 OIDC SSO 登录 URL |
| /console/api/enterprise/sso/oauth2/login | GET | 获取/跳转 OAuth2 SSO 登录 URL |

### 响应特点

- 所有端点以 HTTP 302 重定向形式工作，不返回 JSON body
- 登录成功后通过 Set-Cookie 设置 access_token、refresh_token、csrf_token
- 失败时重定向回前端并携带 error query 参数
