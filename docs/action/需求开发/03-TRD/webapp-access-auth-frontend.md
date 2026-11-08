# webapp-access-auth — 前端 TRD

> 状态: 已完成 | 日期: 2026-11-08

## 关联文档

- PRD: [webapp-access-auth](../02-PRD/webapp-access-auth.md)
- 决策: [webapp-access-auth-decisions](../10-决策记录/webapp-access-auth-decisions.md)
- 后端 TRD: [webapp-access-auth-backend](webapp-access-auth-backend.md)

---

## 概述

恢复 webapp 登录/忘记密码页,新增京东 SSO 登录入口,在 Agent 访问点页加"SSO 开关 + 访问模式"选择,在 Agent 运行页加访问闸门跳转。

## 模块结构

### 恢复(从 `064dd7ca^`)

| 文件 | 说明 |
|---|---|
| `web/service/webapp-auth.ts` | 恢复 `set/getWebAppAccessToken`、`webAppLoginStatus`、`webAppLogout` 等 |
| `web/app/(shareLayout)/webapp-signin/*` | 恢复 `page.tsx`/`layout.tsx`/`normalForm.tsx`/`login-redirect.ts`/`check-code/page.tsx` |
| `web/app/(shareLayout)/webapp-signin/components/mail-and-password-auth.tsx` | 邮箱密码登录表单 |
| `web/app/(shareLayout)/webapp-signin/components/mail-and-code-auth.tsx` | 邮箱验证码登录表单 |
| `web/app/(shareLayout)/webapp-reset-password/*` | 忘记密码流程(4 页) |

### 自研(老 Dify 没有)

| 文件 | 说明 |
|---|---|
| `web/app/(shareLayout)/webapp-signin/components/jd-sso-auth.tsx` | 京东 SSO 按钮:302 到 `/api/sso/login?redirect_url=...` |

> 旧 `sso-auth.tsx`/`external-member-sso-auth.tsx` 是企业 SSO(SAML/OIDC/OAuth2),不恢复,由 `jd-sso-auth.tsx` 替代。

### 修改

| 文件 | 变更 |
|---|---|
| `web/features/agent-v2/agent-detail/access/components/web-app-access-card.tsx` | 加 SSO 开关 + 访问模式选择器;`handleSaveSettings` 不再剥离 `enable_sso`,改为提交 `access_mode` + `enable_sso` |
| `web/app/(shareLayout)/agent/[token]/page.tsx` | 加访问闸门:未登录受保护 Agent 跳 `/webapp-signin?redirect_url=...` |

## 核心设计

### 登录页状态机

`access_mode` 决定登录页展示:

| access_mode | 展示 |
|---|---|
| `public` | 无需登录 |
| `private` / `private_all` | `NormalForm`(SSO + 邮箱密码/验证码,当前 SSO 唯一入口) |
| `sso_verified` | 仅 SSO 入口 |

### 运行页闸门

`/agent/:token` 加载前先 `webAppLoginStatus(token, user_id)`;`app_logged_in=false` 且 `access_mode != public` → `router.replace(/webapp-signin?redirect_url=<当前 agent 页>)`。登录成功后回跳。

### 访问点页

`WebAppAccessCard` 内新增:

- SSO 开关(Switch,绑定 `site.enable_sso`)
- 访问模式(Select,`public/private/private_all/sso_verified`,绑定 `site.access_mode`)

保存走既有 `consoleQuery.apps.byAppId.site.post`,payload 含 `access_mode` + `enable_sso`(后端 TRD §3.12 已加字段)。

## 验证

- `dev/ty-check`、前端 lint。
- 手动:公开 Agent 匿名直达;非公开未登录跳登录;SSO 登录回跳;四模式切换生效。

## CR 修复后记(2026-11-08)

子代理 CR 后的收口变更,与上文正文不一致处以本节为准:

- 新增 `web/service/attach-web-access-mode.ts`,提供 `isWebAppAuthRequiredError` / `isAccessDeniedError` 判别器;Splash 改用共享判别器,不再本地内联。
- Splash 门禁链路收口:`web_app_access_denied`(403)渲染「无访问权限」死态(AppUnavailable + 确认重试按钮),绝不自动登出或跳登录页——登录页用同一身份也会失败,自动跳转即循环;确认按钮作废 passport 后重跑完整引导(管理员加白后无需手动刷新)。
- 通用 passport 失败(非 404/401/403)同样提供重试按钮,重试前清空失败态与 passport,避免旧 passport 二次命中 service 层 401 恢复链。
- i18n:`share.webapp-auth.accessDenied` / `share.webapp-auth.accessDeniedAcknowledge` 共 23 个 locale。
- `webapp-signin?page.tsx` 支持 `message` query(SSO 管线失败的服务端 302 落点),展示原始 message。
- 已知不修复(老 Dify 对齐):token 轮换窗口期并发请求可能短暂失败,与重写前行为一致。
