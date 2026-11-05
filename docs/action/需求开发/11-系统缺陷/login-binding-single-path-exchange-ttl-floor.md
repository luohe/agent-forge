> 状态: 新建 | 严重度: 中 | 日期: 2026-11-06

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

**待修复，行为变化需评审后单独实施（本次清理任务明确不做，范围 C）。** 候选终态（对齐 bulk 语义，待评审）：

- 单行 exchange 按用户 policy 接线兜底：follow_cookie → 1 天；custom_days=N → N 天；目标站真实 Expires 优先（捕获层优先级 1 不变）。参考 bulk `_bulk_exchange_fallback_ttl`。
- 两步流程时序：preview 阶段不兜底存原始项（session cookie `expires_at=0`），confirm 按选定 policy 兜底写库；preview 的自然寿命展示对无 Expires 情形显示"授权时确定"+ caption 提示（可复用 bulk `followCookieDegradedHint` 语义）。
- 单步 create / recapture 与 bulk 同样直接按 policy 接线。
- 修复后单行与 bulk 行为完全对齐，`cookie_is_session` 无需复活（preview 用 `cookie_natural_* = null` 表达未知）。

**备注**：用户的既有拍板"如果获取不到,则默认一天"（决策 10.4）可作为本缺陷修复的默认口径起点，但单行 preview 展示语义与两步时序改动需重新确认。
