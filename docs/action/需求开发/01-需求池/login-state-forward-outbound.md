# 登录态转发-出站请求净化与 forward 规则

> 状态: 已确认 | 日期: 2026-10-22

## 关联文档

- 母需求: [当前登录转发出站](./login-state-forward.md)
- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)（§4.1 forward 规则、§4.2 capture 清洗、§4.4 同域直传）

## 一句话

对齐 PRD §4.1，确保出站请求不携带本站会话 cookie 和禁带 header，支持 `forward: all` / `forward.cookies` / `forward.headers` 声明式控制，并对所有注入出站请求的值做统一 sanitize（CR/LF/控制字符剥除）。

## 优先级

P1。属于登录态转发的安全底线，防止会话泄露和头部注入。

## 范围

做：
1. Cookie 剥离清单对齐 PRD §4.1（`access_token`, `refresh_token`, `csrf_token`, `webapp_access_token`, `passport`，含 `__Host-`/`__Secure-` 前缀形态，大小写不敏感）。
2. 禁带 Header 剥离（`Host`, `Content-Length`, `Authorization`, `Cookie`, `Connection`, `Transfer-Encoding`, `TE`, `Upgrade`, `Proxy-Authorization`, `Proxy-Authenticate`, `X-Forwarded-*`, `Forwarded`）。
3. `forward` 规则解析扩展：支持字符串 `"all"` 和映射 `{"cookies": [...], "headers": [...]}`。
4. 同域直传（`x-login-forward`）cookie 白名单：按 `cookies: all` / `cookies: [...]` 控制写入 `run_binding` 的范围。
5. 统一 sanitize：所有注入出站 header/cookie 的值（schema 参数、capture 回放、同域直传 cookie）在写入前统一剥除 CR/LF/控制字符，违规项丢弃。
6. 单元测试覆盖上述清洗与过滤逻辑。

不做：
- `x-login-exchange` 的交换、存储、TTL、加密、重试等生命周期管理（见 [login-state-exchange-lifecycle](./login-state-exchange-lifecycle.md)）。
- 交换地址与业务地址的名单分离（属于生命周期阶段的重构）。
