# 当前登录转发出站 PRD

> 状态: 已完成 | 日期: 2026-10-19

## 关联文档

- 需求来源: [当前登录转发出站](../01-需求池/login-state-forward.md)
- TRD: [当前登录转发出站 — 后端](../03-TRD/login-state-forward-backend.md)
- 接口与数据契约: [当前登录转发出站](../05-接口与数据契约/login-state-forward.md)
- 工具执行位置: [Agent Dify 工具桥接](./agent-tool-bridge.md)
- 后置关联需求: [登录态平台盐可轮换](../01-需求池/login-state-salt-rotation.md)

本文档是需求说明，不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

自定义 API 工具今天只有三种鉴权：无、固定请求头、固定查询参数。密钥写在工具配置里，全租户共用。调用发生在服务端：用户发消息之后，Agent 容器再回调工具执行，那次回调没有浏览器 Cookie。

访问者打开本站时，浏览器会带上 Domain 覆盖本站的登录 cookie。目标接口可能就认这套 cookie，也可能要用它换成自己的 token。目标站把 token 写成 Host-Only cookie 时，只要交换请求是服务端发出的，响应里的 `Set-Cookie` 仍然读得到。

这套能力不绑定部署域名，也不绑定京东。京东统一登录只是一份符合声明的 OpenAPI。

信任边界：`servers` 和交换地址由工具作者写在 schema 里。工作区内把工具接进应用，等于接受把访问者的登录送到这些地址。发布出去的网页应用同样如此。`sameSite` 只限制同注册域，挡不住同域下作者控制的子域。本期接受这一边界，不另做目标站审核。

## 2. 目标

1. 工具作者在同一份 OpenAPI schema 里声明：用哪些入站 cookie 和 header 去交换，以及从响应的哪里留下登录态、下次业务请求带到哪里。
2. 登录态只放 Redis，不建登录态表。用 schema 点名的用户 token 和平台盐一起加密，两样同时在场才能解开。Redis 中交换结果的寿命按第 6 节，取捕获凭证剩余时间与配置上限的较小值。
3. 仅在认证失败或可恢复的传输失败时，用当前用户 token 重新交换再试。默认最多重试 3 次。
4. 新站点通过改 schema 接入，不改转发代码。定时任务和 Webhook 不在本需求内。

## 3. 用户故事

- 作为工具作者，我在自定义 API 的 schema 里标出一个交换接口，并写明要留下哪些 cookie、header 或 JSON 字段。业务接口不用再声明这些登录参数。交换接口不会作为模型可调用的工具出现。
- 作为对话用户，我从原登录入口进入本站后直接提问。工具用我这次带来的登录去访问已声明的目标接口。
- 作为对话用户，这次请求里还有可用的用户 token，但目标接口返回认证失败或可恢复的传输失败时，工具会重新交换 token 再试，默认最多 3 次。仍然失败时，我看到的是目标访问失败，而不是堆栈。
- 作为对话用户，这次请求没有带来登录，或用户 token 已经不能用来交换时，工具不重试。我看到的是「请从登录入口重新进入本站」。
- 作为平台管理员，我确认目标站拿不到本站自己的会话 cookie，登录态也不会出现在模型可见的参数里。定时任务和 Webhook 解不开这份登录态。

## 4. OpenAPI 声明

下面的 YAML 只说明声明长什么样。路径、cookie 名、header 名和 JSON 路径都由工具作者写在自己的 schema 里，不写进转发代码。

现有 `ApiBasedToolSchemaParser` 用 YAML/JSON 解析器读入 schema，再按 OpenAPI 取出 `servers`、`paths`、参数和 `operationId`，每个操作成为一个工具。业务接口继续走这套解析。

OpenAPI 的 `securitySchemes`（`apiKey`、`http`、`oauth2`、`openIdConnect`）描述的是调用方自己持有的密钥或 OAuth 客户端。它不描述「把这次访问者带到本站的登录送去交换，再从响应的哪里留下、下次带到哪」。规范留给实现的扩展点是 `x-` 字段。解析器读到操作上的 `x-login-exchange`，或 schema 根上的 `x-login-forward`，就按下面的字段含义执行。字段含义是固定的，每个站点填的值不是。没有这两个字段时，解析和调用都与现在一致。

带 `x-login-exchange` 的操作只供运行时内部调用，不进入模型可见的工具列表，模型不能直接选择或填写其参数。

```yaml
paths:
  /session/exchange:
    post:
      operationId: exchangeLogin
      x-login-exchange:
        userToken:
          in: cookie
          name: thor
        forward: all
        capture:
          - from: set-cookie
            name: "*"
          - from: header
            name: X-Auth-Token
          - from: body
            path: $.access_token
            expiresPath: $.expires_in
            replay:
              in: header
              name: Authorization
              template: "Bearer {value}"
  /orders:
    get:
      operationId: listOrders
servers:
  - url: https://api.example.com
```

### 4.0 userToken：哪一枚是加密用的用户 token

`x-login-exchange.userToken` 必填，只点名一枚入站凭证：

| 字段 | 含义 |
|---|---|
| `in` | `cookie` 或 `header` |
| `name` | cookie 名或 header 名 |

这枚值是 HKDF 的输入密钥材料，也是第 5 节「这次请求的用户 token」。它不是本站会话 cookie，也不是交换后捕获的业务 token。它的作用是**身份绑定**：让 Redis 密文只能被带到同一枚 token 的用户解开，防跨用户、跨会话挪用，不以它充当高熵密钥源——高熵来自平台盐，两样同时在场才推得出钥匙。

请求里没有这枚值，或值为空：不交换、不解密、不重试，按第 8 节提示重新进入。不得用空字符串参与派生。

同域直传只有 `x-login-forward`、没有 `x-login-exchange` 时，不需要 `userToken`，也不写第 7 节的登录态密文键。

### 4.1 forward：这次拿什么去换

| 写法 | 行为 |
|---|---|
| `forward: all` | 带上本次请求的 Cookie（去掉本站会话后），以及白名单内的 Header |
| `forward.cookies` / `forward.headers` | 只带点名的 cookie 和 header，仍先去掉本站会话 |

`forward` 可以不写。不写时按 `all` 处理。

无论哪种写法，出站前必须去掉本站会话相关 cookie，按名字匹配时忽略大小写，并同时匹配不带前缀与 `__Host-` / `__Secure-` 前缀的形式：

- `access_token`
- `refresh_token`
- `csrf_token`
- `webapp_access_token`
- `passport`

无论哪种写法，下列请求头一律不转发：`Host`、`Content-Length`、本站自己的 `Authorization`、`Cookie`（Cookie 只按上面的 cookie 规则组装）、`Connection`、`Transfer-Encoding`、`TE`、`Upgrade`、`Proxy-Authorization`、`Proxy-Authenticate`，以及一切 `X-Forwarded-*`、`Forwarded`。

`forward: all` 时，Header 只允许白名单，默认仅：`Accept`、`Accept-Language`。需要把登录相关 header 送去交换时，必须写在 `forward.headers` 里点名；点名仍受上一段禁止名单约束。

### 4.2 capture：留下什么、下次带到哪

每一项说明从交换响应的哪里取值，以及后续业务请求如何附上。

| from | 含义 | 默认附带方式 |
|---|---|---|
| `set-cookie` | 响应 `Set-Cookie`。`name: "*"` 表示全部，含 Host-Only | 仅向与种下该 cookie 的主机一致的目标放入 `Cookie` |
| `header` | 指定响应头的值 | 下次用同名请求头，仅附到该 schema 内主机与交换响应来源主机一致的业务请求 |
| `body` | JSON 路径。`expiresPath` 可选，表示寿命秒数 | 必须写 `replay`：`in` 为 `cookie` 或 `header`，`name` 为出站名字，`template` 可选；附带范围同上，以交换最终响应主机为准 |

`Set-Cookie` 的 `Max-Age` 或 `Expires` 就是该项的寿命。`expiresPath` 用于 body 里的秒数。

没有 `capture` 时，默认留下全部 `Set-Cookie`，不留下其他响应头。`Content-Type`、`Date` 一类不是登录态。

捕获到的名字和值写入出站请求前，去掉 CR、LF 和控制字符。名字或值含这些字符则该项丢弃，不注入请求头。

跟随跳转时：先核对下一跳的协议、主机、端口仍在允许名单内，再跟随。每一跳的 `Set-Cookie` 按同一规则留下，并按该跳的**来源主机**记录归属；跨跳的多项各自只附到其来源主机。`body`/`header` 项以交换的**最终响应主机**为准。下一跳不在名单内，交换失败，不跟随。

### 4.3 业务请求

同一份 schema 里除交换操作以外的接口，运行时自动附上已留下的值。这些接口的 parameters 里不需要重复声明登录字段。

允许访问的地址就是 schema 的 `servers`，加上交换操作的地址。协议、主机、端口都要一致。只允许 `https`。模型拼出的地址或跳转落到名单外，这次调用停止，不发出请求。

交换地址与业务出站**分属两个名单**：交换操作地址**不进业务请求的允许名单**——它只在「发消息/重试时的交换阶段」允许出站，且单独走 SSRF 检查；业务请求的允许名单仅由 `servers` 构成。若把交换地址并入业务名单，等于「工具作者写 schema 即控制出站白名单」（把交换地址写成内网/云元数据主机就会被业务请求触达），构成 SSRF 出口。交换地址本身也必须经 `validate_outbound_url` 与部署级 SSRF 代理检查，不得被 schema 变量诱导到任意 host。

交换与业务出站都走现有 SSRF 代理与检查。`servers` 或交换地址未通过 SSRF 检查时，保存 schema 或调用时失败，不发出请求。出站 SSRF 防线依赖部署级代理（Squid）在连接时拦 DNS rebinding；当 `is_ssrf_proxy_configured()` 为假（未配 `SSRF_PROXY_*`）时，登录工具一律拒绝（`login_forward_denied`），不得退化为直连。

### 4.4 同域直接转发

目标接口和本站在同一注册域，并且认的就是浏览器这次带来的 cookie 时，不写交换接口。在 schema 根上声明 `x-login-forward`：

```yaml
servers:
  - url: https://order.example.com
paths:
  /orders:
    get:
      operationId: listOrders
x-login-forward:
  sameSite: true
  cookies: all
```

`sameSite: true` 表示只对与本站注册域相同的 `servers` 转发。注册域用公共后缀表（Public Suffix List）计算，不得用「最后两段」近似。`order.example.com` 与 `dify.example.com` 同属 `example.com`；`a.co.uk` 与 `b.co.uk` 不算同站。注册域不同的地址不附带这些 cookie。

`cookies: all` 表示把这次请求的 Cookie 原样作为目标站的 Cookie。本站会话 cookie 仍按 4.1 去掉。只带某几枚时写成名单：

```yaml
x-login-forward:
  sameSite: true
  cookies: [session_id, user_pin]
```

同域直传不写入活到 cookie 过期的登录态键。浏览器每次发消息都会再带上这些 cookie。工具回调是另一次请求，本身没有浏览器 Cookie，所以只把这次请求里的 Cookie 放进本次运行的短期缓存，出站时放进目标请求的 `Cookie` 头，运行结束即删。没有交换步骤。业务请求失败时不重新交换，直接把失败告诉用户。同一份 schema 里如果另外标了 `x-login-exchange`，仅在第 5 节定义的可重试失败下再交换并重试。

## 5. 在线调用

同一次运行里的工具调用拿得到这次发消息的请求态。浏览器 Cookie 在发消息的那次请求上。Agent 稍后通过容器回调 `/internal/tool-call` 执行工具，那次回调来自容器，不是浏览器，头里没有这些 Cookie。发消息时把请求态绑到这次运行上，同一次运行里的每一次工具调用都读这份绑定。运行结束即删。下一轮发消息会再带上新的 Cookie。

发消息入口（Flask/api 请求）与工具回调（aiohttp Node 进程）是两个进程（协议面），所以「本次运行」运行绑定必须存 Redis 跨进程键，不能沿用 `_SESSION_ACTOR_KEY` 那种进程内 dict 作为介质。

今天的 API 工具回调尚未做会话用户核对；但 Node 侧已有现成的会话操作者记录机制（`_record_session_actor` / `_session_actor`，发消息 / run / events 入口已记录 actor，知识检索工具回调已用它反查 caller）。本需求复用这套机制，不重复发明 actor store，新增工作只有两处：

- 容器→Node 的 `tool-call` 回调 payload 目前只带 `instance_id` / `generation`（`node_dify_tool_invoker`），需补透传 `session_id`；
- API 工具回调分支（`_tool_call`）当前 `user_id` 硬编码为空、不做核对，需接 `_session_actor` 反查并核对会话操作者，核对通过后才出站。

核对失败则工具失败，不解密、不转发。

1. 控制台预览和网页会话收到消息时，若该应用使用了带 `x-login-exchange` 或 `x-login-forward` 的工具，按声明读取入站凭证。有 `userToken` 时取出该值；缺失或为空则不进入交换。
2. Redis 中该用户、该工具的在线登录态未过期，且这次请求的用户 token 能解开它：不重复交换，也不把到期时间往后延。
3. 没有、已过期，或用户 token 已对不上，且这次请求带得上 `forward` 要求的凭证与非空 `userToken`：调用交换操作，按 `capture` 重新写入。
4. 只有 `x-login-forward`、没有交换结果时：不写第 7 节的登录态密文键。把这次请求的 Cookie 放进本次运行的短期缓存，运行结束即删。
5. 发消息时把用户 token（及同域直传所需 Cookie）放进这次运行的短期缓存，运行结束即删。工具回调带上 `session_id`，用会话操作者核对用户，再用这份用户 token 和平台盐解开登录态，只向允许名单内的地址出站。

可重试的业务失败仅限：

- HTTP 401、403
- 连接失败、超时、对端重置等传输层失败

下列情况不重新交换、不计入重试：HTTP 4xx（除 401/403）、业务 2xx/3xx 以外的明确拒绝、地址不在允许名单、SSRF 拒绝、没有用户 token。可重试时，用本次运行里仍在的用户 token 重新交换，覆盖 Redis，再发一次业务请求。默认最多重试 3 次。三次之后仍失败，对话里说明目标访问失败。

同一用户、同一工具的登录态键后写覆盖先写。两个会话并发时，以最后一次成功交换为准；不在本期做跨会话合并。

回调对不上会话用户、或 Redis 没有可用登录态且本次也换不成，工具失败，对话里提示：请从登录入口重新进入本站后再试。

## 6. 寿命

交换结果写入 Redis 时，按下面顺序为每一项捕获值确定绝对到期时间，取到即停；整键 TTL 取各项中最早的到期时间，且不得超过工具配置中的上限：

1. 该项 `Set-Cookie` 的 `Max-Age` 或 `Expires`
2. `expiresPath` 给出的秒数
3. 凭证是 JWT 时，用 `exp`
4. 都没有时，工具配置中的默认有效期；从这次写入起算

目标第 2 条中的「寿命」指上述 Redis 密文键的寿命，不是用户 token cookie 本身的寿命。用户 token 只在本次运行的短期缓存里；它一变，旧密文往往解不开，下次带上新 token 时按第 5 节重新交换。

写入时保存用户 token 的哈希。下次请求带来的用户 token 与哈希不一致，视为新登录：删除旧键，重新交换，按新捕获结果计算到期时间。用户退出本站时删除该用户的登录态键。对方登录中心单独退出时，键保留到原来的到期时间。

Redis 被清空后，用户再发一条消息会重新写入。

## 7. Redis 与加密

不建登录态表。平台盐本期由 `SECRET_KEY` 经 HKDF 派生出的**独立、稳定的 32 字节盐**充当，作为唯一的高熵、长期、平台级密钥材料；它不可版本化，真轮换后置（见关联需求 [login-state-salt-rotation](../01-需求池/login-state-salt-rotation.md)）。这里的用户 token 是 `userToken` 点名的那一枚入站凭证，不是本站自己的会话，也不是交换后的业务 token。

平台盐派生的确定性契约（单一实现，不许二选一）：

- `salt = HKDF-SHA256(ikm=SECRET_KEY, salt=None, info="login-state-salt-derive-v1")`，专用派生 info，与下面登录态密钥的 info 严格不同字面量。
- 平台盐是派生值，**不是 `SECRET_KEY` 原值直用**；单测必须断言「盐 ≠ SECRET_KEY 原值」且「盐派生 info ≠ 登录态密钥 info」。

登录态用「用户 token 派生值」与平台盐一起加密，算法为 AES-256-GCM。32 字节钥匙不单独存放，解密时现算：

- `user_token_digest = HMAC-SHA256(key=userToken, msg=(tenant, user, tool))`（身份绑定、非高熵密钥源；仅用于把登录态约束到带同 token 的用户）。
- `key = HKDF-SHA256(ikm=user_token_digest, salt=平台盐, info="login-state-salt-v0")`（`info` 预埋 `salts-version` 占位字段，本期恒为固定值，为将来盐轮换预留）。

只有用户 token、或只有平台盐，都推不出这把钥匙。关联数据带上租户、用户和工具，密文不能挪到别人名下。

Nonce 不从用户 token 或平台盐推导。每次写入用密码学随机数生成 12 字节 Nonce，和密文、认证标签、盐版本头一起放进该 Redis 值（版本头本期恒 0）。Nonce 不是秘密。解密时读这份值里的 Nonce。重新交换并覆盖时另生成一个 Nonce。同一把钥匙重复使用同一个 Nonce 会让 AES-GCM 失效；覆盖重写的跨调用「新 Nonce ≠ 旧 Nonce」必须是单测锁定的不变量。

| 键 | 值 | 何时写入 | 寿命 |
|---|---|---|---|
| 租户、用户、工具 | 交换得到的 `capture` 结果，用 `user_token_digest` + 平台盐加密。键内**只存 `user_token_digest` 哈希，不存 userToken 原文**，供第 6 节比对与现场推钥 | 发消息并完成交换时；可重试失败时覆盖 | 第 6 节算出的剩余时间 |
| 本次运行：租户、session（run 级短命强归属键） | 本次运行的用户 token 原文 + （同域直传时）这次请求的 Cookie。**仅单次 run 短暂明文存在，绝不进容器、绝不进 login_state 长期键** | 发消息时 | 每次 tool-call 结束时由回调进程主动删 + 运行结束删 + 绝对上限 TTL（取单次 run 合理上界，不超过 15 分钟）三路兜底 |

运行键持有解密钥匙的输入材料（用户 token 原文），读到即等于能推导登录态钥匙。约束：

1. 必须 Redis 跨进程键，但为 **run 级短命键**：键名含 `instance_id`/`generation` 归属，命中时必须比对「session + run 实例」一致，杜绝持 runner token 伪造 session_id 跨会话读取（api-tenant-boundary：运行键命中后的引用从可信 run 状态重建，不信任回调 body 的 session_id）。
2. 除运行结束删除外，必须有上限 TTL，且**每次 tool-call 结束时由回调进程主动 DEL**；不得写入日志或模型可见字段。
3. userToken 原文**不进入 Agent SDK 容器进程**（容器是攻击面最大的节点：文件系统/模型/工具执行），明文只在本站后端侧短命流转。

## 8. 提示文案

| 情况 | 用户看到的说明 |
|---|---|
| 没有可用登录态，或 `userToken` 缺失/为空 | 请从登录入口重新进入本站后再试 |
| 地址不在允许名单中，或未通过 SSRF / 非 https | 指出工具名和被拒绝的地址 |
| 交换响应里没有 `capture` 约定的值 | 说出目标名称，请检查交换声明 |
| 业务请求在可重试失败下重试 3 次后仍失败 | 说出目标名称，并说明已经重新交换后仍然失败 |

不向用户展示堆栈。登录态的值、用户 token、Nonce 与平台盐不进入模型可见参数，不写入日志。

## 9. 验收标准

1. 一份带 `x-login-exchange` 的 schema 保存后，业务接口调用会自动附上 `capture` 约定的 cookie 或 header；该交换操作不出现在模型可见工具列表中。
2. `userToken` 必填；缺失或为空时不交换、不解密，并提示重新进入。
3. `name: "*"` 能留下交换响应中的全部 `Set-Cookie`，包括没有 `Domain` 的项，并仅在下次请求该主机时送出。
4. `forward: all` 会去掉 4.1 列出的本站会话 cookie（含 `__Host-` / `__Secure-` 形式）及禁止转发的头；Header 仅白名单，点名 header 仍受禁止名单约束。
5. 目标地址不在 `servers` 中、非 https、或未通过 SSRF 时，调用失败且不发出请求。跳转先核对再跟随。
6. 在线登录态只用用户 token 或只用平台盐都解不开；平台盐是 SECRET_KEY 的 HKDF 派生值（非原值直用），盐派生 info 与登录态密钥 info 不同。TTL 不超过第 6 节算出的到期时间，重复访问不会把到期时间推迟。用户 token 哈希变化会删除旧键并重新交换。覆盖重写的跨调用 Nonce 不重复。
7. 对话请求结束后，容器回调仍能凭这次运行里的用户 token 解开登录态并完成出站；回调必须按 `session_id` 核对会话操作者，且运行键命中比对「session + run 实例（`instance_id`/`generation`）」一致——持 runner token 伪造 session_id 跨会话读取必被拒绝。每次 tool-call 结束由回调进程主动删运行键，运行结束或达到上限 TTL 兜底。
8. 仅 401/403 与传输层失败会重新交换再请求，默认最多 3 次。其他 4xx、名单/SSRF 拒绝、无用户 token 时不重试。
9. 不使用 `x-login-exchange` 或 `x-login-forward` 的现有自定义 API 工具行为不变。
10. `x-login-forward.sameSite: true` 且 `cookies: all` 时，用公共后缀表判断同注册域；同域目标收到的是这次请求的 Cookie，其中不含本站会话。不同注册域不附带。只有这份声明时，不写入登录态密文键，业务失败不重试。
11. 捕获值中的 CR/LF 不会进入出站请求头；`forward` 透传的 cookie/header 值同样经过清洗，出站前统一 sanitize 所有进入出站 header/cookie 的值。
12. 定时任务和 Webhook 不能解开这份登录态，也不会为它们写入另一份密文，**也不为它们写运行键**（触发路径无「本次对话 userToken」，天然解不开；实现须显式禁止触发路径触碰登录态/运行键）。
13. `userToken` 原文不进 Agent SDK 容器进程、不进 login_state 长期密文键；登录态值、用户 token、Nonce 与平台盐不出现在 ToolInvoke 入参序列化与日志。`session_id` 由服务端随机生成，不可由模型或工具参数指定。
14. `is_ssrf_proxy_configured()` 为假（未配 `SSRF_PROXY_*`）时，登录工具一律拒绝；交换地址不进业务出站允许名单。

## 10. 本期不做

- 为单个域名写死 cookie 名或主机后缀。
- 把登录态写入数据库。
- 在浏览器里用 localStorage 保存 token。
- 让模型选择或填写登录态，或把交换操作暴露给模型。
- 交换响应和跳转里都没有约定值、必须打开目标站页面才能种下 cookie 的站点。
- 对工具作者填写的 `servers` / 交换地址做平台侧信誉审核或二次确认。
- 运行键除平台盐外的二次加密（本期明文 + 短 TTL；若后续收紧再单独立项）。
- 平台盐的多版本存储与轮换流程（本期由 `SECRET_KEY` 派生、`info` 预埋 `salts-version` 字段；真轮换见关联需求 [login-state-salt-rotation](../01-需求池/login-state-salt-rotation.md)）。
- 同一用户多会话下登录态键的合并或加锁。
- 定时任务和 Webhook。登录未到期也不能调用，因为解开登录态还要这次对话里的用户 token。以后若单独做触发器登录态，再考虑用触发器自己的 token 加密。

## 11. 本期范围

schema 声明（含 `userToken`）、发消息时写入 Redis 与运行绑定、工具回调按会话核对后用登录态出站、仅认证/传输失败时重新交换并默认重试 3 次、对话中的失败提示。
