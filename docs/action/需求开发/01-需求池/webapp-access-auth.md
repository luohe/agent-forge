# webapp-access-auth — 需求池

> 状态: 已确认 | 日期: 2026-11-08

## 需求描述

在 Agent 应用级访问点页恢复老 Dify 的 Web App 访问鉴权全套:访问模式(公开/指定成员/组织全员/SSO 验证)、SSO 开关、登录方式(SSO + 邮箱密码 + 邮箱验证码)。SSO 用京东 ssa,身份落到 console Account;access_mode 本地化(无企业插件);尽量恢复已删除的登录代码。

## 优先级

P1 — 访问点页当前只有"开启/关闭 + URL",无访问控制能力。

## 关联文档

- PRD: [webapp-access-auth](../02-PRD/webapp-access-auth.md)
- TRD: [webapp-access-auth-backend](../03-TRD/webapp-access-auth-backend.md) / [webapp-access-auth-frontend](../03-TRD/webapp-access-auth-frontend.md)
- 决策: [webapp-access-auth-decisions](../10-决策记录/webapp-access-auth-decisions.md)
