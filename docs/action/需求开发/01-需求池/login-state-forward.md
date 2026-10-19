# 当前登录转发出站

> 状态: 已确认 | 日期: 2026-10-19

## 关联文档

- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)
- TRD: [当前登录转发出站 — 后端](../03-TRD/login-state-forward-backend.md)
- 相关需求: [Agent 工具桥接](./agent-tool-bridge.md)、[定时触发](./schedule-trigger-agent.md)、[Webhook 触发](./webhook-trigger-agent.md)

## 一句话

自定义 API 工具按 OpenAPI 里的声明，用访问者带到本站的登录 cookie 去调用目标接口。留下的登录态放在 Redis，用 schema 点名的用户 token 和平台盐一起加密。仅认证失败或可恢复传输失败时重新交换，默认最多重试 3 次。本需求不包含定时任务和 Webhook。

## 优先级

P1。页面上的工具调用使用访问者这次带来的登录。不绑定具体部署域名。定时任务和 Webhook 另做。

## 范围

做：OpenAPI 扩展声明、Redis 登录态、在线对话出站、访问失败后重新交换并默认重试 3 次、失败时的可读提示。

不做：把 token 写入数据库；为某个域名写死转发逻辑；把本站自己的会话 cookie 转给目标站；定时任务和 Webhook。
