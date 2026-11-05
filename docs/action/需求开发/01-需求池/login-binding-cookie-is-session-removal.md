# login-binding 单行链路 `cookie_is_session` dead code 删除与清理挂账销账

> 状态: 进行中 | 日期: 2026-11-06

## 一句话

删除单行授权链路 preview 响应中恒为 `false` 的 `cookie_is_session` 字段（后端计算/透传/前端死分支/契约），并对决策记录中三条"清理另立任务"挂账完成销账。

## 关联文档

- 挂账来源（bulk 三字段 + 单行 dead code）: [app-bulk-login-binding 决策记录](../10-决策记录/app-bulk-login-binding-decisions.md)（决策 8.2、决策 10.4）
- 挂账来源（`enabled_remote`）: [app-remote-login-binding 决策记录](../10-决策记录/app-remote-login-binding-decisions.md)（决策 5）
- 已完成的先行清理: commit `3604d938`（v3.5 selections 链路整体下线，`AppLoginBindingBulkConfig` model/migration/controller/service 全量删除）
- 本次不修的关联缺陷: [login-binding-single-path-exchange-ttl-floor](../11-系统缺陷/login-binding-single-path-exchange-ttl-floor.md)

## 背景

三处清理挂账的现状核实（2026-11-06，基于 feat/app-remote-login-binding）:

1. **`app_login_binding_bulk_config` 三字段（`default_expires_policy/custom_days/enabled`）** —— 决策 8.2 挂账"后续清理另立任务"。实际已随 `3604d938` 完成代码层全量删除，且两个 migration 从未推送（生产从未建表），**无 DDL/代码可清**，本次仅销账。
2. **`enabled_remote` 字段** —— 决策 5（remote v2）挂账"字段不删，后续清理"。同样已随 `3604d938` 随模型一并删除，唯一残留是 `service.py` `bulk_authorize` docstring 的一处措辞，本次顺手修正。
3. **单行链路 `cookie_is_session` dead code** —— 决策 10.4 挂账"清理另行评估"。本次删除（范围 C，用户 2026-11-06 拍板"先 C 后 A"）。

## `cookie_is_session` dead code 判定（已核实）

判定链（file:line 已回查）:

- 捕获层 [login_forward_lifecycle.py:118](../../../api/core/tools/utils/login_forward_lifecycle.py): `ttl = default_ttl_seconds or _EXCHANGE_DEFAULT_TTL_SECONDS(3600)`；
- 单行链路全部调用方（preview / create / recapture / recapture-preview，console trigger 与 service_api 四端点）**均不传** `default_ttl_seconds`，恒为缺省 0 → 捕获层对无 Expires 的 session cookie 恒兜底 `now + 3600` → `items[*].expires_at` 恒 `> 0`；
- 故 service 层 `cookie_is_session = all(int(c.get("expires_at") or 0) <= 0 for c in items)`（service.py 两处）**恒为 `False`**；
- 前端禁用分支与 caption（`cookie_is_session === true`）从不触发。

删除前后端行为零变化。

## 拆除清单

**后端：**

| 位置 | 处置 |
|---|---|
| `api/services/offline_login_binding/service.py` `preview_capture` | 删计算（~L726/806）、`if cookie_is_session:` natural 置 None 分支（~L828-832）、日志字段、返回字段 |
| `api/services/offline_login_binding/service.py` `preview_recapture` | 同上（~L1317/1386/1407-1409/1429-1435/1444） |
| `api/services/offline_login_binding/service.py` `bulk_authorize` docstring | `enabled_remote` 措辞修正为"密钥即开关"语义 |
| `api/controllers/console/app/offline_login_bindings.py` L461/L724 | 删 2 处透传行 |
| `api/controllers/console/app/trigger_login_bindings.py` L416-424/L695 | 删注释块 + 2 处透传行 |
| `api/tests/unit_tests/services/offline_login_binding/test_preview.py` | 删 `TestPreviewCaptureCookieIsSession`（2 用例） |

**前端（新老两套弹窗，同构改动）：**

| 位置 | 处置 |
|---|---|
| `web/app/components/app/overview/trigger-login-binding/{capture-dialog.tsx,types.ts}` | 删类型字段、exchange 禁用半支（保留 forward 半支）、caption 块、auto-reset 注释措辞 |
| `web/features/agent-v2/agent-detail/access/components/offline-login-binding-modal/{capture-dialog.tsx,types.ts}` | 同上 |
| `web/i18n/{zh-Hans,en-US}/app-overview.json` | 删 `overview.triggerInfo.loginBinding.dialog.exchangeLifetimeHint`（仅这两 locale 存在该 key） |

**契约/流程文档：**

| 位置 | 处置 |
|---|---|
| [service-api-login-binding 契约](../05-接口与数据契约/service-api-login-binding.md) | preview 响应删 `cookie_is_session` 字段与说明 |
| [trigger-login-binding 契约](../05-接口与数据契约/trigger-login-binding.md) | 预览响应字段表与变更说明同步删 |
| [service-api-login-binding 交互流程](../06-交互与流程/service-api-login-binding.md) | 禁用条件描述同步删 |

**决策记录销账：** 三处"另立任务/另行评估/后续清理"加注销账状态，不改决策原文。

## 边界（明确不做）

- **单行 exchange 兜底 TTL 缺陷（1h 地板截断 follow_cookie / custom_days）不修** —— 已立档 [login-binding-single-path-exchange-ttl-floor](../11-系统缺陷/login-binding-single-path-exchange-ttl-floor.md)，行为变化（1h→1 天 / N 天）需单独评审（用户拍板"先 C 后 A"）。
- `BulkConfigError` / `BulkConfigInvalidPolicyError` 类名不动（wire code = 类名 snake_case，决策稳定性要求）。
- forward 分支的 `preview_cookie_natural_lifetime` 严格 JWT-only 语义不动；forward 行 `natural_ttl=null` 禁用 follow_cookie 的分支保留。

## 验收标准

- 后端 `grep cookie_is_session api/` 仅命中历史文档；`preview_capture` / `preview_recapture` 返回 dict 无该字段，4 个 console 端点响应无该字段。
- 前端 `grep cookie_is_session web/` 0 命中；`exchangeLifetimeHint` 0 命中。
- `TestPreviewCaptureCookieIsSession` 删除后 `offline_login_binding` 相关单测全绿；两套弹窗组件无类型错误。
- 决策记录三处挂账标注销账完成。
