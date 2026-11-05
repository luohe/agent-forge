# Service API 登录态绑定 — 交互与流程

> 状态: 进行中 | 日期: 2026-11-01

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)
- 后端 TRD: [service-api-login-binding-backend](../03-TRD/service-api-login-binding-backend.md)
- 前端 TRD: [service-api-login-binding-frontend](../03-TRD/service-api-login-binding-frontend.md)
- 接口契约: [service-api-login-binding](../05-接口与数据契约/service-api-login-binding.md)
- 上游交互基线: [trigger-login-binding](./trigger-login-binding.md)(面板交互心智模型与异常文案口径以它为准)

## 概述

本文档描述 Service API(scope=`service_api`)登录态管理面的交互流程。轨迹与 trigger 面板同构:**入口不同**(触发器面板内嵌 vs Service API 卡片 Modal),**数据语义不同**(PREVIEW vs PUBLISHED 声明源),**绑定对象是 app 本身**。凡本文档未强调的交互细节(行级操作、倒计时 badge、was_capped toast、错误文案)沿袭 trigger 面板。

## 1. 入口与导航

```
Agent 详情 → Access 页 → 「Service API」卡片
  → 「登录态管理」按钮(与 API Key/API Reference 同级)
  → OfflineLoginBindingModal { appId, open, onOpenChange }
       └─ eligibility 列表(PUBLISHED 声明 × 现存绑定 JOIN)
```

- Modal 打开时才发起 `GET …/eligibility`(enabled: open),关闭即停。
- 图中前台渲染只接受 `scope_type='service_api'` 的行(前端防御;后端已按 scope 过滤)。

## 2. 授权主流程(两步,现行推荐)

```
用户点行内「授权」
  → POST /preview {tool_id, declaration_type, registered_domain}
     后端:按 PUBLISHED 声明立即捕获(forward 用浏览器随身 Cookie;exchange 换票)
           明文入 Redis(5min,一次性),返回 preview_token + cookie 自然寿命 + items_summary
  → Dialog 展示:捕获项摘要、cookie 自然寿命、过期策略选项
     - 自然寿命未知(natural=null;forward 无 JWT exp 或 exchange 全 session cookie) → 「跟随 cookie」选项禁用,展示「无法预知 cookie 自然寿命」文案(forward/exchange 同一信号)
  → 用户确认「确认授权」
  → POST /confirm {preview_token, user_expires_policy, custom_days?}
     后端:一次性消费 token → KEK 加密 wrapped_capture 落 offline_login_bindings
          (scope_type='service_api', scope_id=app_id)
  → 响应实体 → 乐观更新列表;was_capped=true 时 toast 提示「已达上限,实际 N 天」
```

单步 `POST /`(创建+首捕)保留给无确认场景的直流程;面板默认两步。

## 3. 调整过期策略 / 凭据更新:统一重捕获两步

无独立「调整过期策略」入口(已下线)。用户想要改策略或换凭据都走:

```
用户点行内「重新授权」
  → POST …/{binding_id}/recapture-preview {}   → preview_token(带 binding_id)
  → Dialog 同 §2(展示新自然寿命与策略选项)
  → POST …/{binding_id}/recapture-confirm {preview_token, 策略}
     后端:UPDATE 同行(binding_id 不变),刷新 wrapped_capture 与过期字段,清 revoked_*
```

防御:preview 内 scope 必须等于 binding 行 scope,不符作 token 失效处理(资源隐藏同构,不回显差异)。单步 `recapture` 仍可用(按原 capture_source 直接重捕)。

## 4. 吊销 / 删除

- 「吊销」→ `POST …/{binding_id}/revoke` → 状态 `revoked`(reason=manual),运行侧下次即失效。
- 「删除」→ `DELETE …/{binding_id}` → 软删除,唯一键释放,该域可重新授权。

## 5. 状态机(行内展示)

```
            授权/重捕获成功
   (无)  ─────────────────→  active ──自然/策略到期──→ expired
                              │  │
                吊销(manual) ▼  └── 账号登出/失效(级联任务,reason 对应)
                           revoked
   expired / revoked ──重新授权(§3)──→ active(同行 UPDATE)
   deleted(软删)  不可见;重新授权落新行
```

badge 四色与倒计时语义与 trigger 面板同款(剩余 >7d 绿、1–7d 黄、<1d 红、expired/revoked 灰)。

## 6. 异常流(用户可见)

| 场景 | 后端信号 | 前端行为 |
|---|---|---|
| 浏览器没带目标 cookie | `400 missing_cookie + cookie_name` | toast 指明需先登录目标站(cookie 名展示) |
| 同域已有 active 绑定 | `409 already_exists` | toast「该域已有绑定」,引导重捕获而非新建 |
| preview_token 过期/被消费/scope 不符 | `400 invalid_input + code=preview_expired` | 关闭 dialog,toast「授权会话已失效,请重试」;不回显 scope 差异 |
| 目标站登录失败(exchange) | `400/500` 对应 code | dialog 内错误态,可重试 |
| RBAC 拒绝 | `403` | 入口按钮照常展示,操作被 403 时 toast(权限口径与 trigger 面板一致) |

## 7. 并发与时序约束

- 同一 (app, domain) 两步授权并发:先到先得,后到 confirm 撞 `already_exists`(409)。
- preview(5min TTL)与 confirm 之间关闭 Modal:token 留在 Redis 直到 TTL,不产生半持久状态。
- 运行时(M3)消费只读行内 `locked.scope_id` 解 KEK;管理面的写(重捕/吊销)借助唯一键与状态字段与运行侧无锁竞争——重捕获 UPDATE 单行期间运行侧读到旧 wrapped_capture 视为可接受(解密失败仅记日志跳过,见后端 TRD §7)。
