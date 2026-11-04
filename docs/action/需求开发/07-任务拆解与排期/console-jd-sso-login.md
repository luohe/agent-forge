> 状态: 进行中 | 日期: 2026-11-04 | 进度: T0~T3 代码完成,T4 V1/V3 已自审,V2 E2E 等用户实测

# 任务拆解与排期:console-jd-sso-login

## 关联文档

- 需求池: [console-jd-sso-login](../01-需求池/console-jd-sso-login.md)
- PRD: [console-jd-sso-login](../02-PRD/console-jd-sso-login.md)
- 后端 TRD: [console-jd-sso-login-backend](../03-TRD/console-jd-sso-login-backend.md)
- 前端 TRD: [console-jd-sso-login-frontend](../03-TRD/console-jd-sso-login-frontend.md)
- 决策记录: [console-jd-sso-login-decisions](../10-决策记录/console-jd-sso-login-decisions.md)(决策 1 / D-2~D-6)
- **接口契约/数据模型**: 不另开 05- 文档(见 backend TRD §3.7 末注——三端点全是 302/400,无 JSON schema)
- **06-交互与流程**: 不另开——登录/续期两幅 ASCII 序列图已在 backend TRD §3.8

---

## 总览

| Phase | 范围 | 预估工期 | 依赖 |
|---|---|---|---|
| **T0** | D-4 实测收口(ReturnUrl state 透传最终判定) | 0.5 个工作日(用户侧 browser 联调) | 公用凭据 test3 + agent-forge.jdtest.net hosts | **✅ 已完成(2026-11-04)**——V0.1.4 实测 query `?state=ABC123` 原样保留,主方案立,TRD §3.9 降级 cookie 方案作为未启用备份保留 |
| **T1** | 后端基础(`AuthConfig` 6 字段 + `libs/jd_sso.py` Gateway + Gateway 单测) | 1 个工作日 | 无 |
| **T2** | 后端业务(`sso.py` controller + `jd_sso_service.py` + `AccountService` 公共化 + refresh guard + controller/service 单测) | 1.5 个工作日 | T1 |
| **T3** | 前端(`jd-sso-auth.tsx` + `normal-form` 组合 + `SystemFeature` 类型 + i18n 全 locale) | 1 个工作日 | T2 契约稳定(`enable_jd_sso_login` 字段落定即可,可与 T2 并行) |
| **T4** | 联调(jdtest 域 E2E + AC-1~AC-14 逐项验收 + 回归邮箱/GitHub OAuth) | 1 个工作日 | T0 已收口 + T1~T3 全过 |

**自编码总预估**: **4.5 个工作日(单人)** / 约 3.5 个工作日(T2 与 T3 并行 1 人前端后入)

**关键路径**: T0 → T1 → T2 → T4。T3 前端在 T2 契约(`SystemFeature.enable_jd_sso_login` 字段保证)稳定后并行启动。

**外部事务(非编码,不在工期表,但需并行追踪)**:
- **X1** JoyID 开放平台 SSO 接入申请(`agent-forge.jd.com`)——**外部阻塞,PRL 前必发单**;开发期用公用凭据绕过,生产上线必须
- **X2** `agent-forge.jd.com` GSLB 挂名接管 + `agent-forge.jdtest.net` 域名注册——**部署侧/应用平台**,同样需要 PRL 前同步走
- **X3** 09 发布运维文档(部署/回滚运行单)——M3 里程碑开始前提

**不做清单**(与 PRD §8 边界 + 决策 1 一致):

- ❌ 每请求在线验票(configcenter 模式)——只 callback + refresh 两次
- ❌ ssa 登出联动(跨系统副作用,风险面大)
- ❌ 非 jd.com 域 `sso_service_ticket` 方案二(本期固定 jd.com 域)
- ❌ OIDC/SAML/OAuth2 标准协议接入(实证不可用)
- ❌ 下线邮箱密码登录(与 sso 并存;纯 sso 账号在开关关闭后需管理员重置密码的备份策略是常态,见 backend TRD §11)
- ❌ 自带 `*.jdtest.net` mock ssa 服务(用 jdtest 真网 + 公用凭据即可)
- ❌ `sso_login_button_label` 等 SystemFeature 扩展字段(D-6 已收敛)
- ❌ `sso_service_ticket` ticket 明文进 Sentry / GET 参数被 logger 记录

---

## T0 任务清单 — D-4 实测收口

**目标**: 把 backend TRD §5 的 D-4 实测清单从"部分实证"收起为"全部判定"。

**✅ T0 已完成(2026-11-04)**:V0.1.4 实测 ReturnUrl 回跳 URL 原样含 `?state=ABC123`,**query 零截损,主方案立**;TRD §3.9 降级 cookie 方案保留为未启用备份;三处文档已回写(backend TRD §3.9 / §5 实测清单 / ADR D-4)。

**实测记录**(2026-11-03/04 全部通关):

- ✅ cookie 确认(用户 DevTools 已复制到 ticket 并 curl 通过)
- ✅ verifyTicket 协议三字段完整(实证记录见 memory `ssa-login-protocols`)
- ✅ ReturnUrl query `state=xxx` 保留——ssa.jdtest.net 对嵌套 URL encode/decode 处理正确,无截损

### V0.1 ReturnUrl state 透传最终判定(0.5d,用户执行)

- [x] V0.1.1 hosts 已配 `127.0.0.1 agent-forge.jdtest.net`(2026-11-04)
- [x] V0.1.2 本地 80 端口起 200 占位服务器(`python3 -m http.server 80`)(2026-11-04)
- [x] V0.1.3 浏览器走一遍 `https://ssa.jdtest.net/sso/login?ReturnUrl=https%3A%2F%2Fagent-forge.jdtest.net%2Fcallback%3Fstate%3DABC123`,DevTools → Network 看 302 链(2026-11-04)
- [x] V0.1.4 **判定**:✅ 回跳的 URL 中 `?state=ABC123` 原样保留,**TRD 现方案立**(2026-11-04)

**验收**: ADR D-4 行已标"已收敛(2026-11-04)";TRD §5 实测清单三项全勾;T1 可开工,无需降级代码分支。

---

## T1 任务清单 — 后端基础 ✅(commit `395b94c6`,2026-11-04)

**目标**: 6 个 env 生效 + `libs/jd_sso.py` Gateway 单测全绿。**不触及 controller/service**。

### B1. `AuthConfig` 配置扩展(0.25d)

- [x] B1.1 [api/configs/feature/__init__.py](../../../api/configs/feature/__init__.py) `AuthConfig` 类追加 6 个 `JD_SSO_*` 字段(backend TRD §3.1 字段表)
- [x] B1.2 缺配行为(决策 D-7 优雅降级):`JD_SSO_ENABLED=true` 且 `KEY/TOKEN/APP_URL` 任一空 → **不 raise**,启动时 `logger.warning('JD SSO enabled but missing KEY/TOKEN/APP_URL')`(**不带明文凭证**);`SystemFeature.enable_jd_sso_login` 由四元组判定返 `false`(backend TRD §3.5);sso.py 端点统一 400
- [x] B1.3 `.env.example` 增量 6 键 + 注释(不移除其他)
- [x] B1.4 `docker/.env.example`(若存在)同步增量
- [x] B1.5 **单测落点**:`api/tests/unit_tests/configs/` 下新建或并入既有 config 测试文件:
  - `JD_SSO_ENABLED=true+任一 KEY/TOKEN/APP_URL 空` → 默认值/读取路径**不 raise**,WARN log 一条且不含明文凭证
  - `JD_SSO_ENABLED=false` → 6 字段全默认,零 WARN
  - `JD_SSO_ENABLED=true+四项全配` → 配置正确加载,无 WARN

**验收**: B1.5 单测通过;`uv run --project api python -c "from configs import dify_config; print(dify_config.JD_SSO_ENABLED)"` 缺省 False。

### B2. `libs/jd_sso.py` Gateway(0.75d)

- [x] B2.1 新建 [api/libs/jd_sso.py](../../../api/libs/jd_sso.py):`JdSsoUserInfo`(dataclass,3 字段)+ `SsoTicketInvalidError` / `SsoServiceError` 两个异常类
- [x] B2.2 新建 `verify_ticket(ticket: str, request_url: str) -> JdSsoUserInfo`,httpx 独立 client(connect=3s / read=10s,**不**与 libs/oauth.py `_http_client` 共享)
- [x] B2.3 签名:`sign = md5((JD_SSO_TOKEN + str(int(time.time()*1000)) + ticket).encode()).hexdigest()`(小写 hex)
- [x] B2.4 本机内网 IPv4:新增 `_get_local_ip()`(socket based,单测可注入 fake)
- [x] B2.5 错误映射:REQ_FLAG=false → `SsoTicketInvalidError`;HTTP ≥4xx / httpx.RequestError / timeout → `SsoServiceError`
- [x] B2.6 **单测**(TDD 先写失败):
  - `test_sign_matches_node_implementation`:与 Node 版 `crypto.createHash('md5').update(token+time+ticket).digest('hex')` 同 fixture 字节一致——**fixture 用固定字符串**(如 `token='347c6161e79f4b6a8873202dd5fe7e8f'` `time_ms='1793719363000'` `ticket='BJ.DUMMY'`),在测试 docstring 内写出由 Node one-liner 重算的期望 sign(`node -e "const c=require('crypto');console.log(c.createHash('md5').update('TOKEN'+'TIME'+'TICKET').digest('hex'))"`),不引用"2026-11-03 实测那组"这种不可读回的历史 tuple
  - `test_verify_ticket_success`:mock httpx `GET` 返回 `{"REQ_FLAG":true,"REQ_DATA":{username,email,fullname}}` → 返回 dataclass
  - `test_verify_ticket_invalid`:REQ_FLAG=false → raise `SsoTicketInvalidError`
  - `test_verify_ticket_network_error`:httpx.ConnectError → raise `SsoServiceError`
  - `test_verify_ticket_timeout`:httpx.Timeout 配置生效(注入 clock)
- [x] B2.7 **安全不变量**:全程不出现 ticket/token 明文 print(单测断言 `caplog` 记录数为 0)

**验收**: B2.6/B2.7 单测全绿;`uv run --project api pytest api/tests/unit_tests/libs/test_jd_sso.py -v` 全过。

---

## T2 任务清单 — 后端业务 ✅(commit `2e9d9d92`,2026-11-04)

**目标**: `sso.py` 两端点可登录,refresh guard 三分支正确。**依赖 B2 Gateway 可用**。

### B3. `jd_sso_service.py`(0.5d)

- [x] B3.1 新建 [api/services/jd_sso_service.py](../../../api/services/jd_sso_service.py):
  - `to_oauth_user_info(sso_user: JdSsoUserInfo) -> OAuthUserInfo` — `username.lower()` 强制小写,`fullname` 作 name,`email` 直传
  - `is_jd_sso_bound(account_id: str, session: Session) -> bool` — COUNT query `AccountIntegrate(provider="jd_sso")`
  - `assert_refresh_ticket_valid(refresh_token: str, request: Request) -> None` — backend TRD §3.4 逻辑
- [x] B3.2 **单测**(TDD):
  - `to_oauth_user_info`:大写 username `"BJCHYA"` → 输出 id `"bjchya"`
  - `is_jd_sso_bound`:有/无 binding 两路径
  - `assert_refresh_ticket_valid` 四分支: 绑定+有效 ticket → PASS;绑定+无效 → `SsoRefreshRejectedError`;绑定+ssa 网络异常 → PASS(fail-open)+ WARN log;无绑定 → 直接 PASS(不打 ssa)

**验收**: 单测四分支全绿。

### B4. `AccountService.get_account_id_by_refresh_token` 公共化(0.1d)

- [x] B4.1 [api/services/account_service.py](../../../api/services/account_service.py) 新增 `@staticmethod`:
  ```python
  def get_account_id_by_refresh_token(refresh_token: str) -> str | None:
      key = AccountService._get_refresh_token_key(refresh_token)
      value = redis_client.get(key)
      return value.decode("utf-8") if value else None  # redis 返回 bytes;与主链路 account_service.py:663/685 同形态
  ```
- [x] B4.2 **不动** `refresh_token` 主链路;`_get_refresh_token_key` 保持私有
- [x] B4.3 **单测落点**:[api/tests/unit_tests/services/test_account_service.py](../../../api/tests/unit_tests/services/test_account_service.py) 增补两路径——存在(str)/不存在(None),assert 返回类型分别为 `str` / `None`(防 decode 漏写)

**验收**: 既有 refresh 流程单测零变化(B4.1 只新增方法,不改既有方法);B4.3 单测通过。

### B5. `sso.py` Thin Adapter(0.5d)

- [x] B5.1 新建 [api/controllers/console/auth/sso.py](../../../api/controllers/console/auth/sso.py):`GET /console/api/sso/login` + `GET /console/api/sso/callback`
- [x] B5.2 **login 端点**(backend TRD §3.3.1):
  - `JD_SSO_ENABLED=false` → 400
  - `invite_token/timezone/language` → `encode_oauth_state`(复用 libs/oauth.py:72,**零改动**)
  - callback_url = `dify_config.CONSOLE_API_URL + "/console/api/sso/callback" + (f"?state={state}" if state else "")`
  - 302 到 `JD_SSO_LOGIN_URL + "?ReturnUrl=" + urllib.parse.quote(callback_url)`
- [x] B5.3 **callback 端点**(backend TRD §3.3.2):
  - `JD_SSO_ENABLED=false` → 400
  - 无 cookie `sso.jd.com` → 302 `/signin?message=SSO 登录失败,请重试`
  - `verify_ticket` → `to_oauth_user_info` → `_generate_account`(oauth.py 模块级 import,**零改动**)
  - invite 分支 / register 开关关闭分支 / banned 分支 → 与 `OAuthCallback.get()` 完全同款 302 message
  - `_redirect_with_console_session`(oauth.py 复用)
- [x] B5.4 [api/controllers/console/__init__.py](../../../api/controllers/console/__init__.py):76 `from .auth import (...)` 列表加 `sso`(按字母序)
- [x] B5.5 **单测**(controller,TDD):
  - 开关 false → 400(双端点)
  - login:invite_token 透传到 state(query 里 base64url)
  - callback:mock `verify_ticket` → 新账号创建(调用 `RegisterService.register`)+ AccountIntegrate 绑定 `'jd_sso'`
  - callback:email 匹配既有账号 → 同账号绑定,不新建
  - callback:`is_allow_register=false` 新用户 → 302 `message=Invalid email or password`(沿用 OAuth 语义)
  - callback:account banned → 302 `message=Account is banned.`
- [x] B5.6 **零泄漏断言**:任何 exception 路径下 `ticket` 不出现在 response body / log records

**验收**: B5.5 单测全绿;`Github/Google OAuth` 既有测试零回归。

### B6. `RefreshTokenApi` guard 集成(0.4d)

- [x] B6.1 [api/controllers/console/auth/login.py](../../../api/controllers/console/auth/login.py) `RefreshTokenApi.post()` 在 `AccountService.refresh_token(refresh_token, ...)` **之前**插 2~4 行:
  ```python
  try:
      jd_sso_service.assert_refresh_ticket_valid(refresh_token, request)
  except SsoRefreshRejectedError as e:
      return SimpleResultMessageResponse(result="fail", message=str(e)).model_dump(mode="json"), 401
  ```
- [x] B6.2 **不引入**新异常类型到 controller 边界(D-2 收敛)
- [x] B6.3 **单测落点**:[api/tests/unit_tests/controllers/console/auth/test_token_refresh.py](../../../api/tests/unit_tests/controllers/console/auth/test_token_refresh.py)(既有 refresh 用例之家,自然合入)
- [x] B6.4 **mock 形态**:`jd_sso.py` 模块级 httpx client 用 `httpx.MockTransport`(repo 先例 `api/tests/unit_tests/core/helper/test_ssrf_proxy.py`)或 `monkeypatch.setattr("libs.jd_sso.verify_ticket", fake_fn)` 注入 fake;**禁用 respx**(repo 未用)
- [x] B6.5 用例:
  - 邮箱账号 refresh:`monkeypatch.setattr` 替换 verify_ticket 为 spy-fn(assert 0 次调用)——防误打
  - jd_sso 绑定用户 cookie 有效 → 200 + 新 token
  - jd_sso 绑定用户 cookie 无效/missing → 401 + message 精确等于 `SSO 登录已过期,请重新登录`(与 ADR D-3 字符串逐字一致)
  - jd_sso 绑定用户 ssa 网络异常(`MockTransport` 抛 ConnectError)→ **200**(fail-open)+ `caplog` 断言 WARN 日志一条且不包含明文 ticket
  - `JD_SSO_ENABLED=false` → 任何用户 refresh 行为与上游逐字节一致(**关键回归用例**)

**验收**: B6.3~B6.5 单测全绿;`JD_SSO_ENABLED=false` 时既有 refresh 用例零差异(D-5 关键回归)。

---

## T3 任务清单 — 前端 ✅(commit `abd8514b`,2026-11-04)

**目标**: signin 页出现「京东 SSO 登录」按钮,开关 gating 正确。**可与 T2 并行启动**(契约稳定点是后端的 `SystemFeature.enable_jd_sso_login` 字段)。

### F1. `jd-sso-auth.tsx` 组件(0.5d)

- [x] F1.1 新建 [web/app/signin/components/jd-sso-auth.tsx](../../../web/app/signin/components/jd-sso-auth.tsx)(照搬 `social-auth.tsx` 模板)
- [x] F1.2 整页 `<a href={API_PREFIX + '/sso/login?' + ...}>` 跳转,**不走 axios**——sso 是浏览器 redirect 链不是 XHR
- [x] F1.3 query 透传 `invite_token / timezone / language`(与 social-auth 同)
- [x] F1.4 按钮文案 `t(($) => $.withJdSso, { ns: 'login' })`
- [x] F1.5 图标用 `RiDoorLockLine`(react-icons 已有),**不**为 sso 新建 icon codework
- [x] F1.6 **单测**(若 signin 有 `__tests__` 同模式):渲染正确、URL 拼接含 invite_token、不匹配 i18n 时 fallback en

**验收**: F1.6 单测通过;`<Button>` 视觉对比 GitHub/Google 按钮同风格。

### F2. `normal-form.tsx` 组合 + SystemFeature 类型(0.25d)

- [x] F2.1 [web/app/signin/normal-form.tsx](../../../web/app/signin/normal-form.tsx) 加(参照 frontend TRD §3.2 修改版 snippet,**保留 `&& hasEmailLogin` 尾部**):
  - `const hasJdSsoLogin = Boolean(systemFeatures.enable_jd_sso_login)`
  - `const showORLine = (hasSocialLogin || hasSsoLogin || hasJdSsoLogin) && hasEmailLogin`(**两 flag 都联并**)
  - `const noLoginMethodsConfigured = !hasEmailLogin && !hasSocialLogin && !hasSsoLogin && !hasJdSsoLogin`
  - 渲染条件 `{hasJdSsoLogin && <JdSsoAuth />}` 放 SocialAuth 之后、SSOAuth 之前
- [x] F2.2 **TS 类型**:跑 `pnpm --filter @dify/contracts gen-api-contract`(见 packages/contracts/package.json)重新生成 `packages/contracts/generated/api/console/system-features/types.gen.ts`;**不手工改生成文件**
- [x] F2.3 **mock fixture**:[web/test/console/system-features.ts](../../../web/test/console/system-features.ts) 手工补 `enable_jd_sso_login: false`——必填类型,否则 typecheck 立刻失败(预期中的编译错误,补回即恢复)
- [x] F2.4 **单测**:`enable_jd_sso_login=true` / `false` / `false 但其他 flag 均无(noLoginMethodsConfigured=true)` 三种 fixture 下渲染差异;后一种只 jd-sso 开启场景单独覆盖(否则会漏 S2 问题)

**验收**: F2.4 单测全绿 + `pnpm --filter @dify/contracts gen-api-contract` 回归一次;`enable_jd_sso_login=false` 时 signin 与上游零差异。

### F3. i18n 全 locale(0.25d)

**文件形态是 `login.json` 不是 `login.ts`**——`find web/i18n -name "login.ts"` 命中 0,`-name "login.json"` 命中 23(项目 locale 总数 = 23)。

- [x] F3.1 [web/i18n/zh-Hans/login.json](../../../web/i18n/zh-Hans/login.json)(参照现 withGitHub/withSSO 100-102 行添加同款): `"withJdSso": "京东 SSO 登录"`
- [x] F3.2 `web/i18n/zh-Hant/login.json`: `"withJdSso": "京東 SSO 登入"`
- [x] F3.3 `web/i18n/en-US/login.json`: `"withJdSso": "Login with JD SSO"`
- [x] F3.4 `web/i18n/ja-JP/login.json`: `"withJdSso": "JD SSO でログイン"`
- [x] F3.5 **其他 19 个 locale**(ar/de/es/...):统一 fallback 同 en-US `"Login with JD SSO"`(项目规则:新增 key 必须同步全 locale)
- [x] F3.6 `pnpm run type-check`(或 `pnpm --filter web type-check`)全过——漏 locale 即编译期失败
- [x] F3.7 `jq -r '.withJdSso' web/i18n/*/login.json | sort -u | wc -l` 应等于 4(三主语言 + en 回落为一组)

**验收**: F3.6 编译过 + F3.7 grep 全部 23 个 locale 命中 `withJdSso`。

---

## T4 任务清单 — 联调与验收

**目标**: AC-1~AC-14 逐条验收 + 回归既有登录链路。**依赖 T0/T1/T2/T3 全部完成**。

### V1. T0 残留收口(0.1d)✅

- [x] V1.1 若 V0.1.4 返回"query 被剥" → 按 TRD 降级改为 cookie state 方案(**未触发**,V0.1.4 透传成功)
- [x] V1.2 若"透传成功" → 无代码变更,直接勾掉 V0.1.4(**2026-11-04 已勾**)

### V2. jdtest 域 E2E(0.5d)⏸ 用户手动验收

> **代码侧已就绪**(2026-11-04):T0~T3 全部 commit。V2.1~V2.3 与 V2.4 浏览器实测为用户侧工作,不在 agent 编码工期。
> V2.4 单测层:`JD_SSO_ENABLED=false` 下 `test_token_refresh.py` 12/12 通过(含 3 条 JdSsoRefreshGuard,与上游零差异)。

- [ ] V2.1 本地起 `dev/start-api` + `dev/start-web`,env 里:
  ```
  JD_SSO_ENABLED=true
  JD_SSO_KEY=test3
  JD_SSO_TOKEN=347c6161e79f4b6a8873202dd5fe7e8f
  JD_SSO_APP_URL=https://ssa.jdtest.net/
  JD_SSO_LOGIN_URL=https://ssa.jdtest.net/sso/login
  CONSOLE_API_URL=https://agent-forge.jdtest.net:5001     # 或当前 dev/start-api 的实际接口
  CONSOLE_WEB_URL=https://agent-forge.jdtest.net:3000    # 同上
  ```
- [ ] V2.2 hosts: `127.0.0.1 agent-forge.jdtest.net`
- [ ] V2.3 **AC 逐项手测**(标的每 AC 在 [PRD §7](../02-PRD/console-jd-sso-login.md) 找到验收 User Story):
  - AC-1 老 ssa 用户首次 SSO 登录 → DB `account_integrates` 出现 `(account_id, 'jd_sso', username.lower())`
  - AC-2 全新用户 → `accounts + account_integrates + owner tenant` 三行新增;`is_allow_register=false` 时 302 register denied
  - AC-3 既有邮箱账号 email 匹配 → 绑定在同账号,`password` 不清空
  - AC-4 `JD_SSO_ENABLED=true` 但缺 KEY/TOKEN/APP_URL 任一项 → 服务启动正常,GET `/sso/login` / `/sso/callback` 均 400;`systemFeatures.enable_jd_sso_login === false`;前端按钮不出现;启动日志 WARN 一条(`JD SSO enabled but missing ...`,不带明文凭证)
  - AC-5 `JD_SSO_ENABLED=false` → 所有 sso 端点 400,零差异
  - AC-6 invite_token → invite-settings 流转(V1 若有降级按降级流程)
  - AC-7 伪造 ticket → 后端 WARN 一行无明文 + 302 message
  - AC-8 account banned → `/signin?message=Account is banned.`
  - AC-9 ERP username 大写(测 Facebook/`BJCHYA` 风格)→ openid 存小写,唯一账号
  - AC-10 verify_ticket 超时 → 不长时间挂起(TRD 3s/10s 生效)
  - AC-11 邮箱 + sso 交替登录同一账号 → 都能成功
  - AC-12 verify_ticket 签名 Node 对照 → 单测 B2.6.(1) 已过,本处仅目视比对
  - AC-13 绑定账号 refresh:
    - sso cookie 有效 → 200
    - cookie 缺失/无效 → 401 + message `SSO 登录已过期,请重新登录`
    - mock ssa 网络异常 → 200(fail-open)+ 后端 WARN log 一行
  - AC-14 邮箱账号 refresh(无 jd_sso 绑定)→ 与 v1.9.0 上游逐字节一致(回归)
- [ ] V2.4 回归既有 login:`dev/start-api` `JD_SSO_ENABLED=false` 状态下跑上游 GitHub OAuth + 邮箱登录 E2E——零差异(US-6 验收)

### V3. 安全审计 checklist(0.4d)✅(2026-11-04)

- [x] V3.1 代码不改 oauth.py 一行——`git diff main...HEAD -- api/controllers/console/auth/oauth.py` 输出为空 ✅
- [x] V3.2 `JD_SSO_TOKEN` 全 repo grep 只命中 docs(PRD/TRD/拆解/需求池)/`.env.example`/服务实现/配置文件/测试,前端 `web/` 零命中,SSR/runtime 链路不外泄 ✅
- [x] V3.7 **FR-10 演进约束 grep**:`grep -rn 'agent-forge\.' api/controllers/console/auth/sso.py web/app/signin/components/jd-sso-auth.tsx` → **0 命中** ✅
- [x] V3.3 `verify_ticket` URL/params 不明文打印——`api/libs/jd_sso.py` 零 log(B2.7 安全不变量,测试断言 caplog 记录为 0)✅
- [x] V3.4 6 个 env 全部有 `.env.example` 帮助注释(B1.3 完成)✅
- [x] V3.5 sso cookie 明文不返前端——sso.py 302 链上 set-cookie 只来自 `libs/token.py` 的 access/refresh/csrf 三件套;callback 不写新 cookie ✅
- [ ] V3.6 前端 `localStorage`/`sessionStorage` 里 `sso.jd.com` 的明文不出现(DevTools → Application → Local Storage 检查)——**待用户 E2E 实测时手动确认**

**验收**: V1、V3.1~V3.5、V3.7 自审通过;V2 全部 + V3.6 在用户 E2E 阶段人工验收。`dev/reformat` 132 既有 error 零新增涉及 JD SSO 文件;`web pnpm tsslint 4433/4433 pass`、`web vitest 18/18 pass`(social-auth + jd-sso-auth + normal-form 三个 spec 文件)、`uv run pytest ... test_token_refresh.py 12/12 pass`。

---

## T5(= M3) — 生产部署(**不在本编码工期**,独立走 09 流程)

- JoyID 审批通过 → 平台找到生产 AppKey/AppToken
- `agent-forge.jd.com` GSLB 接管完成
- 生产注入 `JD_SSO_*` 环境变量(DUCC 或部署平台)
- 回滚预案:`JD_SSO_ENABLED=false` 即回退(backend TRD §11)

---

## 状态收尾约定

- **每个 T 完成后**:本文档对应 Phase 状态从 `草稿` 升 `进行中` → `已完成`;PRD §11 里程碑 (M1 = T1+T2 / M2 = T3 / M3 = 生产) 同步
- **每个 commit 单独提交**(本仓库规范);允许 T1/T2/T3 各自一个或多个 commit,**不 push(无用户明确指示)**
- **TRD 跟随代码演进**:实现中若发现 TRD 描述的某处偏离代码事实,**先改 TRD** 再改代码
