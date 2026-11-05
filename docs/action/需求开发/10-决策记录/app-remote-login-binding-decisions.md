# App 远程一键登录态授权 — 设计决策记录

> 状态: 已确认 | 日期: 2026-11-04

## 关联文档

- 需求来源: [app-remote-login-binding](../01-需求池/app-remote-login-binding.md)
- 前置(本需求缺失的远程通路本体): [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md) v2 决策 7/9
- 前置(信任边界前置): [agent-service-api-decisions](./agent-service-api-decisions.md)(决策 2)

本文件记录 [app-remote-login-binding](../01-需求池/app-remote-login-binding.md) 的 11 项决策。决策按编号排列,后出决策在冲突时优先。

**特别说明**(压测记录保留):本方案经 design-pressure-test 6 轮收敛(Round 1 G1~G6 → Round 2 G1'/G4'/G6'/Q1 重申 → Round 3 G2 扩展 → Round 4 路1细化),用户每轮回答原文与理由均在下文保留,作为后续 writing-plans 与实现的**约束来源**。

---

## 决策 1【定稿,2026-11-04,路3 Q1】:凭证形态——`ApiTokenType.OFFLINE_LOGIN_BINDING` 新枚举,`olb-` 前缀

**核心议题:** 远程调用方拿什么凭证调远程一键授权端点?

**用户回答原文(2026-11-04,压测 Round 3 Q2 扩展):** 「默认使用选择好的配置的意思和这个按钮一样」(意味着 key 的授权能力**显式**而非泛用)

**最终选项对比:**

| 方案 | 凭证含义 | 优点 | 缺点 |
|---|---|---|---|
| A. 复用 `ApiToken(type='app')`(纯复用) | 全 port 调用面 | 零工作量 | "API 密钥 = 什么都能调"权限过宽;type 无法区分 |
| B. `ApiToken(type='app')` 加 scope 列 | per-key scope 切片 | 精细 | 引入 grants 表 + scope 注册表,1 端点用不着的复杂度 |
| **C. `ApiTokenType.OFFLINE_LOGIN_BINDING` 新枚举** | **type 即 scope,1 type = 1 端点** | 零 migration,语义硬,decorator 一刀切 | 未来新远程端点要新加 type 值(schema 演化成本极低) |

**选择: C**

**理由:**

1. **v 端点 = v type**:本期只有 1 个远程管理端点,1 type = 1 端点 直接成立,不必要引入 scope 层(grants 表 / 注册表)。当第二个远程管理端点出现时**才**压 scope 层。
2. **type 语义硬,不依赖 UI 约束**:同一 App 的 `ApiToken(type='app')` 调远程端点会被 401 `forbidden_token_type` 拦截,不存在"error 绕过"路径。
3. **token 演进路径统一**:`olb-` 前缀沿袭 `app-` / `ds-` 惯例,一目了然。
4. **拒绝 A**:复用 type='app' 不新增授权范围表述,远程管理动作和 chat / workflow 这类运行态调用混在同一 type,"分不清"会成为运营心智难题。
5. **拒绝 B(说明保留)**:scope 层很快乐,但对 1 端点是打蚊子用大炮。当第二个远程管理动作出现时,**先**扩展 scope 层比硬加 type 更轻。这是**暂缓**不是永久否决。

**后果:**

- `libs/enums.py::ApiTokenType` 加 `OFFLINE_LOGIN_BINDING = 'offline_login_binding'`。
- `ApiToken` 表不变,无 migration。
- 调用时调用方 token type 必须严格等于 'offline_login_binding',type 不匹配 → 401 `forbidden_token_type`。
- 生成 token 用 `ApiToken.generate_api_key('olb-', 24, session)`。
- 未来第二个远程管理端点出现时,需要新加 type 值 — schema 演化成本极低。

**反向需求的统一(原文保留)**:用户压测期间明确避开的 3 个备选方案,均因语义错位或权限维宽被否:
- 用 `Site.code` 做凭证:这些 WebApp token 是**终端用户公开 URL 标识**,泄露面极大,跨权力复用
- 复用 `ApiToken(type='app')` 不带 scope:"API 密钥"=全 port 调用面,本地管理动作混入对外服务运行域
- 加 scope 层但对这 1 端点过度设计

---

## 决策 2【定稿,2026-11-04,路3 Q2 (c)]:cookies 携带方式 = Request `Cookie:` header

**核心议题:** 远程调用方怎样把 cookies 传给远程端点?

**用户回答原文(2026-11-04,压测 Round 1 Q2):** 「Q2 使用 c 要求语义明确,符合下游格式要求」

**最终选项对比:**

| 方案 | body 字段形状 | 语义 | 缺点 |
|---|---|---|---|
| A. body.cookies 是 header-style string | `{"cookies": "session=abc; csrf=xyz"}` | 显式但抽象 | body 字段名与 HTTP 原生机制重复 |
| B. body.cookies 是 dict | `{"cookies": {"session": "abc"}}` | 易构造 | 丢 path/domain/expires 元数据 |
| **C. 复用 HTTP `Cookie:` header** | request.cookies,不 body | **完全复用 HTTP 原生机制** | 中间代理/CDN 可能改写;与调用方自己的 cookie 混淆 |

**选择: C**

**理由:**

1. **语义最纯**:cookies 本来就是 HTTP 请求的 Cookie header,不改造传输形态。
2. **下游格式直接一致**:`capture_forward` 内部调目标站时,cookies 只有原文 header 字符串一个形态 — 远程端点收到的就是 caller 直接打给目标站的 cookie header,**无需转译**。
3. **controller 复用**:`request.cookies`(Flask)现成的 dict 解析,B3 完全复用 v2 console 的 `_request_cookies_dict()`。
4. **响应不回显**(B5.6 同类红线):cookies 只在调用栈内存活,绝不入 log / 不进响应 body / 不落持久层,与 v2 决策 7/8 红线一致。

**风险与缓解:**

- **中间代理剥 Cookie**:生产环境在反向代理后,有可能 import_raw_pass cookie / 头部清洗等安全设置拦截。**缓解**:在发布运维文档明确地方出"远程调用链路必须允许 `Cookie:` header 穿过";added 状态标头检查(后续运维文档承载,不在本需求核心)。
- **调用方携带自己的 cookie**:caller 如果在浏览器 / 同一 HTTP client 里调这个端点,自己的 cookie 会混进去。**缓解**:body 名不叫 cookies 但调用路径设置标准("caller 必须显式构造要带走的 cookies,不是 client 的 session cookie")。契约文档显式记录。

**后果:**

- Service 端点 controller:`cookies = _request_cookies_dict()`(复用 console v2 同形工具)。
- `OfflineLoginBindingService.bulk_authorize(...)` service 端点签名零变化(`cookies: Mapping[str, str]` 已就位)。
- cookies 只在本请求调用栈存活;response 不回显任何 cookie 名 / 值。

---

## 决策 3【定稿,2026-11-04,路3 Q3 (c)】:端点 = `POST /v1/login-bindings/manage/bulk-authorize`

**核心议题:** 端点 path 怎么命名?

**用户回答原文(2026-11-04,压测 Round 1 Q3):** 「Q3:使用 c」

**最终选项对比:**

| 方案 | 含义 |
|---|---|
| A. `/v1/manage/offline-login-bindings/bulk-authorize` | "manage"前缀作为未来远程管理动作的 namespace |
| B. `/v1/offline-login-bindings/bulk-authorize` | 不加前缀,靠 token type 区隔 |
| **C. `/v1/login-bindings/manage/bulk-authorize`** | 资源域在前,`manage` 作为动作类别 |

**选择: C**

**理由:**

1. **资源域优先级高于操作类别**:REST 惯例让资源名(`login-bindings`)作为 path 段主体,`manage` 是子 segment(path verbs)。如果未来加其他远程管理动作,type/C 两者一起定位。
2. **图标/domain 术语对齐**:本需求与 trigger-login-binding / service-api-login-binding / app-bulk-login-binding 三个需求的术语领域一致(`login-bindings` 服务域),alignment 生在 path 层。
3. **Service API 老习惯对齐**:老 `/v1/chat-messages` / `/v1/workflows/run` 都是"复数资源+动词",不设 API token 携带的 app_id 到 path — C 与之全以。

**后果:**

- Service API 文件路径:`api/controllers/service_api/app/offline_login_bindings.py`(新文件);namespace 使用 `service_api_ns.route('/login-bindings/manage/bulk-authorize')`。
- OpenAPI / Swagger 文档自动归类在 `Applications` tag 下;tag 下补描述"管理动作 (Mgmt)"。

---

## 决策 4【定稿,2026-11-04,路3 Q4 (b)]:空 items 语义 = 400 invalid_param

**核心议题:** 远程端点请求体 `items: []`(空数组)是什么状态?

**用户回答原文(2026-11-04,压测 Round 1 Q4 追问后):** 「Q4:再解释一下,没明白意思」→ 经说明"脚本主动构造空 items 几乎必然是 bug"后接受推荐 (b)

**最终选项对比:**

| 方案 | 行为 | 含义 |
|---|---|---|
| A. 空 items → 200 total_rows=0 | 严格瞙console v2 语义 | 老习惯的日泎一致,不解决"沉默的成功" |
| **B. 空 items → 400 invalid_param** | **版型严格,caller 至少 1 项** | 在 caller 侧拦截 bug |

**选择: B**

**理由:**

1. **caller 是脚本,不是人**:console v2 是 UI 场景,空 items 是"用户还没勾选任何行"的默认状态,是正常操作。remote 调用方是脚本,主动构造 `items=[]` 几乎必然意味着过滤逻辑误写。
2. **杜绝"成功但没起作用"**:这是自动化链路里最毒的状态 — 运维拿到一个 200 响应以为是成功,实际什么都没做;cookies 示例依然 401。
3. **强制 caller 显式表达意图**:`items` 必须有至少 1 项,让 caller 在实现时必须显式列出授权对象,不能享受"什么都不传"的默认自由。

**后果:**

- Pydantic schema:`items: list[OfflineLoginBindingBulkAuthorizeItemPayload] = Field(..., min_length=1)`。
- 400 响应 message:`"items must contain at least 1 row"`。
- console v2 端点**不动**(保持空 items 200 语义不变)。

---

## 决策 5【定稿,2026-11-04,压测 Round 2 Q5 = "已删除采纳更简化"]:删除 `enabled_remote` 开关,**密钥的颁发即开启,删除即关闭**

**核心议题:** `enabled_remote` 开关需不需要?要不要"开关 / toggle"的语义?

**用户回答原文(2026-11-04,压测 Round 2 Q5):** 「Q5:是否可以删掉,没有配置端点,就是关闭的语义」,「1. 同意把整个 Q5 标记为"已删除,采纳更简化"」

**初版选项(提出面板):**

| 方案 | 含义 |
|---|---|
| (a) toggle 直接开关,无 confirm | 老 v2 已规划形态 |
| (b) 首次开启 modal confirm | 闭环教育 + 责任委托 |
| **(c) 删除开关,密钥 = 开关** | **简化,零状态打开** |

**选择: c**

**理由(用户原话+设计逻辑):**

1. **"没有配置端点,就是关闭的语义"** — 调用端点 401/403 都是错误入口,不需要"某公司可以合启但还没启"的中间状态。
2. **简化语义:** App 干得"能不能被远程送权"= `App` 是不是有有效 `olb-` token。一个变量够了,不需要两个指标。
3. **UI 走位简化**:BulkLoginBinding 卡片的「远程通路」段 = **密钥列表**(没有 toggle),发 key = 启用,删除所有 key = 关闭。行为买与运维直觉一致。
4. **上下层联动**:v2 `enabled_remote` 字段**不删**(后续清理),代码层不再读。

> **销账(2026-11-06)**:该字段已随 `AppLoginBindingBulkConfig` model 由 commit `3604d938`(v3.5 selections 链路下线)一并删除;两个 bulk_config migration 从未推送,生产从未建表。代码层亦无任何读取残留(仅 `service.py` docstring 一处措辞,已一并修正)。详见 [login-binding-cookie-is-session-removal](../01-需求池/login-binding-cookie-is-session-removal.md)。

**后果:**

- v2 `app_login_binding_bulk_config.enabled_remote` 字段**不再被任何代码路径读取**;原字段保留为 DDL 占位,二期清理。
- 远程端点 第一道 **AuthN/type 检查**后**不**查 `enabled_remote`,直接进入业务逻辑。
- "关闭" = 用户删完所有有效 `olb-` token;删除后老 key 调用 → 401(`ApiTokenCache` 已 invalid)。
- **同期删除 v2 决策 9 依赖性**:不再设"`enabled_remote=True` 调用时开启",仅保 decisions 外记录本意。

---

## 决策 6【定稿,2026-11-04,压测 Round 3 Q9 = "选C"]:策略权威源 — `selection` 存 override + 运行时 fallback 到 `binding`

**核心议题:** ⚙ 弹窗里改过期策略,写入 selection 还是洗写 binding?运行时从哪读?

**用户回答原文(2026-11-04,压测 Round 4 Q9′):** 「选C」

**三个选项(输 Q9):**

| 方案 | selection 职责 | binding 职责 | ⚙ 能改 policy |
|---|---|---|---|
| (a) 洗写式 | 权威 | 被 selection 同步洗写 | ✅ |
| (b) 仅选择 | 只记 selected | 权威 | ❌ 不能用 |
| **(c) override+fallback** | **存"用户最近一次 override"** | **存"真正被授权时用的策略"** | ✅ |

**选择: c**

**理由:**

1. **领域边界清晰**:selection 表 = "⚙ 每次弹窗用户最后一次说了什么",binding 表 = "这行**真正被授权时**用的是什么策略" — 两个 store 职责南辕北辙。
2. **不消灭 v2 决策 8 的能力**:v2 ⚙ 弹窗就是让用户"就这一次顺手改下某些行的过期策略"。(b) 等于把这个能力删掉。
3. **单行授权不被污染**:单行授权走 binding,不读 selection;两个写入方的逻辑互不干扰。
4. **"最近一次意图"的 UX 自然**:selection 里改了 policy 是"上一次的意图记账",下次打开 ⚙ 会看到上次的选择。

**后果:**

- 运行时 policy resolution 调序:`selection.policy ?? binding.policy`(selection 行存在,且 policy 不是 NULL)。
- console ⚙ 弹窗显示 selection 中的 policy/custom_days(如果 selection 有 NULL,显示 binding 默认策略 + 按 "覆盖" 才写)。
- selection 里 `policy=NULL` 不等于 "没选" — 表示**"用户本次一键授权授权带默认"**。
- 服务函数 `bulk_authorize(...)` 入参签名不变(收 items),items 由 controller 从 selection 展开。

---

## 决策 7【定稿,2026-11-04,压测 Round 3 Q9 = "改票到 (b)" + Round 4 Q7′ 确认】:selection 字段落点 = 扩展 `app_login_binding_bulk_config` 加 `selections: JSONB`(不新建独立表)

**核心议题:** selection 数据存哪?新独立表,还是老表用 JSONB?

**用户回答原文(2026-11-04,压测 Round 4 Q7′):** 「帮忙再确认下,是否必须新建表?」,回应改票为 (b)

**最终选项对比:**

| 方案 | schema 变更 | 查询模式 | 并发 |
|---|---|---|---|
| A. 新独立表 `app_login_binding_bulk_selection` | 1 表 + UNIQUE + Index | 行级 SELECT | 行级 move |
| **B. `app_login_binding_bulk_config.selections: JSONB NULL`** | **1 列** | **整批 App 读**(隐藏 index 价值) | 整块乐观锁 |

**选择: B**

**理由:**

1. **真实查询模式决定 schema**:selection 数据**永远是"按 App 一次读全部"**,没有行级查询诉求("哪些行选了 30 天"这类 debug query 极少用)。单一 JSONB blob 完全能够。
2. **行级审计价值低**:没有人关心"openweather 这行的 policy 是 Alice 还是 Bob 改的",只关心"这次 ⚙ 整体最近变更人/时间" — config 表已有 `updated_by / updated_at` 即可表达。
3. **并发冲突解决**:console UI 只能是"⚙ 弹窗内整体保存" — 用户保存后是整包 POST 覆盖,不产生"两人同时改不同行"的 scene;JSONB 整块乐观锁足够可靠。
4. **(v2 决策 8 冻结列说明)**:`app_login_binding_bulk_config` 在 v2 已被留作 bulk 的 App 级配置容器,v3 重用它的逻辑语境一致,不需要新建 "similar 表"。
5. **v2 `default_expires_policy/custom_days/enabled` 狧子字段保持 frozen 状态不变**(它们与历史的 selections 无关)。

**后果:**

- Migration:`ALTER TABLE app_login_binding_bulk_config ADD COLUMN selections JSONB NULL`。
- Pydantic schema (`SelectionSettings`):`version: 1` + `items: list[RowSelection]`;`RowSelection` = `{scope_type, scope_id, tool_id, registered_domain, declaration_type, selected, user_expires_policy|None, custom_days|None}`。
- server GET/PUT 在 console 端点 `POST/PUT /console/api/apps/<app_id>/login-binding-bulk-config` 上加 body 字段 `selections`(v2 决策 9 PUT payload 此时需要扩为 `{selections}` 单字段载荷;原有 `{enabled_remote}` 不再写。
- `selections=NULL` 表示**从未选择过**;远程端点调用 → 404 `bulk_selection_not_found`。

---

## 决策 8【定稿,2026-11-04,压测 Round 4 Q8′ (b)]:删除 localStorage 的 settings-store,server 是完整权威

**核心议题:** v2.2 的 `settings-store.ts`(localStorage 行级设置)还能不能保留?

**用户回答原文(2026-11-04,压测 Round 4 Q8′):** 「其他明确的, Q9 没太明白」 → Q9 澄清后接受 (c), Q8′ 照推荐 (b)

**最终选项:**

| 方案 | 行为 | 缺点 |
|---|---|---|
| A. 保留 localStorage 为缓存 | 读先 localStorage 再 server | 双写 stale 风险 |
| **B. 删 localStorage,全走 server** | "跨设备同步",读写唯一权威 | shift 第一次需重载 fetch() |
| C. localStorage 作为冷启动 fallback | 仅离线缓存加速首 rendering | 还是会 stale |

**选择: B**

**理由:**

1. **写逻辑自动单一**:console ⚙ 的「保存」行为现在大家内唯一的 stream:(1) PUT `/login-binding-bulk-config`,(2) server 落 JSONB。无 localStorage 双写,没有"两写并变"的漏洞。
2. **跨设备同步是优点**:同一个 App 的行级选择本来就该能被同事/同事的另一台设备看到,localStorage 隔离只是一种假象。
3. **跨浏览器 stale 状态中共赢**(双写产生灾难)的防止前提**不在真实空间** — 首个可能的角度统一为 "两套权威 = 0 套权威",全删才能真实单一。
4. **Remote 调用方本来不体内 localStorage**:route 1 从起嘛 son que 只读 server,localStorage 残留对于它来说也是 dead meat。

**后果:**

- `settings-store.ts` 文件删除,`useBulkAuthorizeSettings` / `useSaveBulkAuthorizeSettings` hook 全部删除。
- BulkAuthorizeButton(localStorage)从"读 localStorage 设置"改为"自动 fetch server `/login-binding-bulk-config` 取 selections"。
- 首次加载布道验证:App 0 状态 → ⚙ 设置弹窗处理,保存后 stored selections 才全部充实。
- `enum authorize-settings` 命名为整个 App + 整个 selection 层级。

---

## 决策 9【定稿,2026-11-04,压测 Round 4 Q10′ (b)]:selection 为空时的远程端点行为 = 404 `bulk_selection_not_found`

**核心议题:** App 从未在 console 的 ⚙ 弹窗里保存过行选择 (`selections: NULL`),远程 caller 调 remote endpoint 应该是什么响应?

**最终选项:**

| 方案 | HTTP / code |
|---|---|
| A. 400 `invalid_param` | 报错但 type 不对 |
| **B. 404 `bulk_selection_not_found`** | **语义准确:"决择式的时候还没到",与 401/403 形成递进** |
| C. 200 `total_rows=0` | "沉默的成功" |

**选择: B**

**理由:**

1. **错误递进层次**:
   - 401 `forbidden_token_type`:你根本没供 ApiToken 凭证
   - 403 :你的 token 不在 mrb(状态远端 permit all policy)
   - **404 `bulk_selection_not_found`:你钥匙是对的,但你没这个 App 的 bulk 授权策略,需要管理员 console 设置**
   - 400 `invalid_param`: items 协议面填错了
2. **caller Runbook 能直接看图**:`bulk_selection_not_found` size 告诉 calling "你要找管理员去看看你的 console + ⚙ 弹窗内设设",没有任何拧形。
3. **与 200 的区别**:200 是 "successfully 干了一座山",而 `total_rows=0` 是 "山干了但没送诸" — 1 次 status 差异找回调用方明确选择。

**后果:**

- HTTP 404 wire code:`bulk_selection_not_found`。
- ErrorMessage: `"Bulk selection not configured for this app. Please ask an admin to configure via console."`
- controller 层 `selection` 为 NULL 时人为短路 raise,不进 bulk_authorize。

---

## 决策 10【定稿,2026-11-04,压测 Round 2 G6 补(c) + Round 3 Q6 (c) 确认】:olb- token 上限 max_keys = 2

**核心议题:** 每 App 允许发多少把 `olb-` 类型 API token?

**用户回答原文(2026-11-04,压测 Round 3 Q6):** 「(c) olb- 上限 2(更严格)」

**最终选项:**

| 方案 | 上限 | 含义 |
|---|---|---|
| A. 共享 App max_keys=10 | 10 不分类型 | 发展期可能挤满 |
| B. type 独立 5 | app-/ds-/olb- 各 5 | 偶尔过多 |
| **C. olb- 上限 2** | 极为严格 | **"老在用 + 新在轮换上线"完美模型** |

**选择: C**

**理由:**

1. **权限面**:远程管理 key 是"重写登录态"的权力,发得越多风险面越大。2 是"支持运维轮换"最紧的额度。
2. **轮换语义饱和**:轮换的标准流程是"老 key 在跑、新 key 上线、流量迁移、删老 key"——2 把恰好允许 in-flight 切换,再多则会纵容"死了也不删"的习惯。
3. **与 app- 上限独立**:`olb-` token 不占用 App 的共享 `max_keys=10` 额度(`ApiTokenCache` 互不干扰)。

**后果:**

- POST `/console/api/apps/<app_id>/api-keys` 可加校验:创建 `type='offline_login_binding'` 时、`ApiToken.count(where_app_id, type='olb')` ≥ 2 → 400 `max_keys_exceeded`。
- 装设 UI 应明示上限("最多 2 把,支持轮换.")。

---

## 决策 11【定稿,2026-11-04,压测 Round 3 Q1 (a)】:`bulk_authorize` 的 `account: Account` 参数 = key 颁发者(需要在 ApiToken 上记 `created_by`)

**核心议题:** 远程调用方没有 console Account,`bulk_authorize(account, ...)` 里的"授权人"塞谁?(写入每条新捕获 `offline_login_bindings.account_id` 的 audit anchor)

**用户回答原文(2026-11-04,压测 Round 3 Q1):** 「Q1 a」

**最终选项:**

| 方案 | 授权人 | 改动量 |
|---|---|---|
| **A. key 颁发者的 Account** | `api_token.created_by` 反查 Account | **需在 `ApiToken` 加 `created_by` 列** + console POST 创建时落 `current_account.id` |
| B. 系统 bot 账号 | `offline_login_binding_automation@bot.local` | binding 表全部记 bot,丢失个体责任 |
| C. impersonated_account_id | 颁发时 operator 指名 | schema+ UI 改动大 |

**选择: A**

**理由:**

1. **与 console v2 同形**:`account=current_account` 的 audit anchor 语义保持不变,key = 一个 Named 的代理执行人。
2. **最小惊讶**:Binding 表的"授权人"列显示 `Alice` 是一个真实存在的人,不是一个 bot 名、不会被误读。
3. **责任归属**:key 永久绑定 Alice 的身份。Alice 离职后其 key 应被删除,但历史 binding 行的审计锚点仍是 Alice——这是正确的历史语义。

**后果:**

- Migration:`ALTER TABLE api_tokens ADD COLUMN created_by UUID NULL`。
- Console POST `/apps/<id>/api-keys`:创建时 `api_token.created_by = current_account.id`。
- 远程 controller:`account = session.get(Account, api_token.created_by)`;`if account is None → 403 forbidden_operator("key owner missing")`(key owner 被删除)。
- ApiToken cache key shape 不动。

---

## 决策 12【定稿,2026-11-05,方案调整】:一键授权改为**按 scope 粒度**,⚙ 设置弹窗与 `selections` 持久化链路整体下线

**核心议题:** v3 把一键授权设计成"全部 eligibility 行一键授权 + ⚙ 设置弹窗选行 + selections 存进新表"。实现后发现用户在操作现场无法判断"这次点按钮授了哪些",且需要在 console 与远程两条入口各维护一套配置语义。

**用户回答原文(2026-11-05):** 「现在授权是一键授权全部的,我希望改为 后端服务 API 一个一键授权、触发器一个独立的一键授权,不用单独搞设置,按钮在各自操作入口上,语义更明确」/「新的一键授权,也要有远程授权的端点」/「因为改变了方案,把冗余的代码都删了」

**最终形态:**

| 维度 | v3 | v3.5 |
|---|---|---|
| 按钮粒度 | 1 个全局按钮 | Service API 卡片 1 个 + Trigger 卡片 1 个 |
| 配置载体 | `app_login_binding_bulk_config.selections` JSONB | 无(scope 即选择) |
| console 端点 | `POST .../bulk-authorize`(items body)+ `GET/PUT .../login-binding-bulk-config` | `POST .../bulk-authorize/service-api` + `POST .../bulk-authorize/triggers`(均无 body) |
| 远程端点 | `POST /v1/login-bindings/manage/bulk-authorize` | `POST /v1/login-bindings/manage/service-api/bulk-authorize` + `.../triggers/bulk-authorize` |
| 行的 user_expires_policy | 来自 selections | 有 binding 沿用原策略;无 binding → `follow_cookie` |

**理由:**

1. **入口即语义**:按钮挂在操作对象(卡片)上,不需要用户理解"设置"和"执行"是两件事。
2. **去掉一个聚合根**:`selections` 表只为一个按钮服务,却带来跨设备同步、并发首配置、空选择等一整套边界;把选择收敛成 scope 后整表消失。
3. **两条入口天然一致**:console 与远程都走 `scope_bulk_items.build_scope_bulk_items` 同一条展开路径,不存在"console 按 selections 展开、远程按另一些规则展开"的漂移。

**后果:**

- 删除:`app_login_binding_bulk_config` model + 两条未推送 migration + `bulk_config_service.py` + `remote_bulk_service.py` + `login_binding_bulk_config.py` 端点 + 全部专属测试(净约 −1700 行)。
- `validate_policy_consistency` / `BulkConfigInvalidPolicyError` 迁入 `services/offline_login_binding/service.py`。
- 新增 `services/offline_login_binding/scope_bulk_items.py`。
- **空展开两端点一致返回 400 `invalid_param`**(v2/v3 远程端点的空 400 语义扩展到 console)。
- `bulk_authorize` 服务签名零变化,仅调用方组装 items 的方式改变。

---

## Sticky 红线(B5.6 / v2 决策 7/8 红线 referred)

这些记录从 v2 / 前置需求继承不变重述:

- **cookies 只在本请求调用栈生存**,绝不进 log / body / PG / Redis
- **空展开 → 400**(v3.5 决策 12:console 与远程两端点一致,不再保留 console 空 200)
- **`bulk_authorize` 服务函数签名零变化**(决策关 7 v2 的透统设计兑现)
- **未来 caller 主动感知 401 后自动回调** = 独立需求,不在本通路 (v4)
