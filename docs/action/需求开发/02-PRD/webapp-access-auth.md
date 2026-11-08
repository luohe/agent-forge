# webapp-access-auth — PRD

> 状态: 已完成 | 日期: 2026-11-08

## 背景

Agent 应用访问点页(Web App 入口)目前只有 `enable_site` 开关与访问 URL,所有已发布 Agent 对所有人匿名开放。老 Dify 应用有一套 Web App 访问鉴权(访问模式 + SSO + 登录方式),随 workflow/chat 应用一起被下架。需把这套能力移植到新的 Claude Agent 运行页,开关落在 Agent 应用级访问点页。

## 用户故事

- US-1: 作为 Agent 所有者,我能在访问点页设置访问模式(公开/指定成员/组织全员/SSO 验证),控制谁能打开 Web App。
- ~~US-2: 作为 Agent 所有者,我能开启/关闭 SSO 登录开关。~~(决策 8 收敛:登录入口唯一,SSO 开关无有效自由度,已删除;SSO 可用性由访问模式直接决定)
- US-3: 作为访客,访问受保护 Agent 时被引导到登录页;公开 Agent 保持匿名直达。
- US-4: 作为访客,我可用京东 SSO 登录(当前唯一开放入口),也可用邮箱密码/验证码登录(后端已恢复、入口暂隐)。
- US-5: 作为访客,我可走忘记密码流程重置邮箱密码。

## 验收口径

- AC-1: `access_mode=public` 的 Agent,Web App 匿名可访问,行为与当前完全一致(回归)。
- AC-2: 非 public 的 Agent,未登录访客访问 Web App 被 302/前端跳转到登录页,登录后回跳原页。
- AC-3: 访问模式四选一,切换后立即生效(按发布态配置判定)。
- AC-4: 登录页唯一入口为京东 SSO(无登录方式开关);SSO 登录后账号落到 console Account(`provider=jd_sso`),占席位。
- AC-5: 指定成员/组织全员/SSO 验证三种模式的成员校验正确;无权限访客被拒并提示。
- AC-6: 邮箱密码、邮箱验证码、忘记密码后端端点可用(入口是否可见由前端控制)。

## 边界(非目标)

- 不支持 SAML/OIDC/OAuth2 企业 IdP(仅京东 ssa)。
- 不恢复 workspace 群组概念;指定成员白名单仅 account 级。
- 不做平台级 webapp 鉴权总开关。
- 不迁移历史企业插件里的既有权限数据(无数据源)。

## 关联文档

- 需求来源: [webapp-access-auth](../01-需求池/webapp-access-auth.md)
- TRD: [webapp-access-auth-backend](../03-TRD/webapp-access-auth-backend.md) / [webapp-access-auth-frontend](../03-TRD/webapp-access-auth-frontend.md)
- 决策: [webapp-access-auth-decisions](../10-决策记录/webapp-access-auth-decisions.md)
