> 状态: 已修复 | 严重度: 中 | 日期: 2026-11-06

# 单行 exchange 授权链路 session cookie 被 1h 地板截断（兜底 TTL 未按用户策略接线）

## 关联

- 发现于需求: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)（决策 10 v2.1 评审时确认）
- 相关决策: [决策 10.4](../10-决策记录/app-bulk-login-binding-decisions.md)（"单行路径不动…清理另行评估"）；范围拍板"先 C 后 A"（2026-11-06，见 [login-binding-cookie-is-session-removal](../01-需求池/login-binding-cookie-is-session-removal.md)）
- bulk 已修复参照: `api/services/offline_login_binding/service.py` `_BULK_EXCHANGE_SESSION_FALLBACK_TTL_SECONDS`(1 天) 与 `_bulk_exchange_fallback_ttl()`
- 代码位置:
  - `api/core/tools/utils/login_forward_lifecycle.py:118`（`ttl = default_ttl_seconds or _EXCHANGE_DEFAULT_TTL_SECONDS`，缺省兜底 3600）
  - `api/controllers/console/app/{trigger_login_bindings,offline_login_bindings}.py` 单行 create/recapture/preview/recapture-preview 调用点（均不传 `default_ttl_seconds`）

## 现象

单行授权弹窗（trigger 面板与 Service API 面板）对 exchange 声明行：

- 目标站未在 Set-Cookie 返回 Expires/Max-Age（session cookie）时，捕获层兜底 `now + 3600`（1 小时）写入 `item_expires_at`；
- **用户选 `follow_cookie`**：三层 min 后 `effective_expires_at` 只有约 1 小时——用户预期"跟随 cookie 自然寿命"，实际绑定 1 小时即过期；
- **用户选 `custom_days=N`**：`min(item=now+1h, user=now+N天)` 仍被 item 地板截断为约 1 小时——用户显式指定的天数被静默吞掉；
- preview 弹窗展示的"自然寿命"同样是该 1h 兜底值（`cookie_is_session` 恒 False 分支删除后仍然如此），对用户有误导性。

bulk 一键授权路径已由决策 10（v2.1）修复（follow_cookie → 1 天兜底；custom_days=N → N 天为兜底；目标站真实 Expires 胜出），单行路径未对齐。

## 根因（已确认）

- 单行链路所有 service 入口（`preview_capture` / `capture_exchange` / `recapture` / `preview_recapture`）的 `default_ttl_seconds` 均是签名缺省值 0，controller 从不接线用户策略；
- 捕获层 `_parse_captures` → `_resolve_item_expires_at` 对 `default_ttl_seconds=0` 一律落 `_EXCHANGE_DEFAULT_TTL_SECONDS=3600`；
- 两步流程（preview→confirm）的技术约束：preview 捕获时**用户尚未最终选定 policy**，Redis 暂存的 `items`/`item_expires_at` 在预览时刻已以 1h 兜底定格，confirm 无权再按选定 policy 兜底。

## 影响面

- 范围：单行授权弹窗（trigger + service_api 两个 console 入口）的 exchange 行；bulk 一键授权不受影响。
- 无安全/多租户风险；影响为绑定寿命短于用户预期（follow_cookie 从预期自然寿命 → 1h；custom_days=N → 1h），用户需更频繁重复授权。
- 无既有数据损坏：已落库 binding 反映的是当时捕获事实，修复只影响新捕获。

## 处置

**已修复（2026-11-06，同日"先 C 后 A"拍板后的范围 A）**。行为变化经用户评审两项拍板：① 兜底口径对齐 bulk（follow_cookie → 1 天，custom_days=N → N 天，真实 Expires 优先）；② 界面上拿不到自然寿命时禁用「跟随 cookie」只允许自定义天数（复用 forwardLifetimeUnknown 文案），API 层绕过 UI 直发 follow_cookie 仍宽松兜底 1 天（与 forward 的 TTL_CAP 宽松兜底同风格，不新增错误码）。

实际方案（在候选终态基础上落地）：

- **lifecycle**(`api/core/tools/utils/login_forward_lifecycle.py`):`_resolve_item_expires_at`/`_parse_captures` 的 `default_ttl_seconds` 支持 `None`——不兜底，保留 `expires_at=0` 原始事实；`0` 的历史 1h 兜底保留给运行时 replay 链路（`http_surface.py` 构造点不接线，行为不变）。
- **service**(`api/services/offline_login_binding/service.py`):
  - `_bulk_exchange_fallback_ttl` 改名 `_exchange_session_fallback_ttl`（单行/bulk 共用同一函数）；
  - 单步 `capture_exchange`/`recapture` exchange 分支在 `default_ttl_seconds<=0` 时按 policy 接线（follow→1 天，custom→N 天）；console controller 零改动；
  - 两步 `preview_capture`/`preview_recapture` exchange 分支恒传 `None` 不兜底，`cookie_natural_*` 按有真实 Expires 项算 max，全 session → `null`；
  - 两步 `confirm_capture`/`confirm_recapture` 对 `expires_at<=0` 项按选定 policy 兜底重写后落库（共用 `_apply_exchange_session_fallback`），三层 min 与真实 Expires 优先级 1 不变。
- **前端**（新旧两套 capture-dialog):follow_cookie 禁用信号从"仅 forward + natural=null"统一为"natural=null"（forward/exchange 同信号），"无法预知"展示分支与 auto-reset 同口径。
- **测试**:新增后端 14 用例（lifecycle 三态 4、单步接线 5、两步链路 5——含此前零覆盖的 `preview_recapture`/`confirm_recapture`）；前端两套 spec 各 +1。回归：后端 OLB+utils 全套 379 passed，前端两套 spec 42 passed，type-check 365 预存基线零新增。
- 修复 commit：本分支（`feat/login-binding-cookie-is-session-cleanup`）范围 C 之后的 `fix(api)` / `fix(web)` / `docs` 三个提交。
- 同步修订：trigger/service-api 契约 preview 字段语义与 confirm 兜底说明、service-api 交互禁用条件、app-bulk ADR 决策 10.4 二次销账。
