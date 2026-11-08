# WebApp 访问鉴权迁移决策记录

> 状态: 已完成 | 日期: 2026-11-08

## 关联文档

- 需求来源: [webapp-access-auth](../01-需求池/webapp-access-auth.md)
- PRD: [webapp-access-auth](../02-PRD/webapp-access-auth.md)
- TRD: [webapp-access-auth-backend](../03-TRD/webapp-access-auth-backend.md) / [webapp-access-auth-frontend](../03-TRD/webapp-access-auth-frontend.md)

---

## 决策 1: 路径甲 — 权限层本地化,不依赖已删除的企业插件

### 背景

老 Dify 的 webapp 访问鉴权三层结构:

| 层 | 老 Dify 实现 | 现状 |
|---|---|---|
| ① 账户身份 | 本地 `accounts` + `account_integrates` | **仍在,零改动复用** |
| ② 访问权限 | 企业插件 Go 服务 `dify-enterprise`(`/webapp/access-mode`、`/webapp/permission`) | **已不可用**:该服务不在 monorepo,独立 EE 组件,docker env 无 `ENTERPRISE_API_URL` |
| ③ 访客会话 | 本地 `end_users` + passport | **仍在,加登录分支复用** |

`git show c578bb32`(后端下架)与 `064dd7ca`(前端下架)删除了第②层在 monorepo 里的**调用方代码**(`webapp_auth_service.py`、`web/login.py`、`web/forgot_password.py`、`enterprise_service.WebAppAuth` 等),但被调用的**权限服务本体**从不在仓库里——它一直是独立部署的企业插件,不是被误删。

### 决策

- **权限层本地化(路径甲)**:`access_mode` 与"指定成员"白名单直接落到本地数据库,不通过企业插件。
- **账户层零改动复用**(`accounts`、`account_integrates`、`AccountService`、`RegisterService`)。
- **会话层复用**(`end_users` + `PassportService`)并在 `/passport` 恢复登录分支。

### 后果

- 正面:权限判定不再有外部服务强依赖,单机可跑通。
- 负面:丧失企业插件已有的 workspace 群组/RBAC 组概念;本地白名单只支持 account 级(见决策 4)。

---

## 决策 2: SSO 后身份 — 复用 console Account(占席位)

### 背景

webapp 访客与平台账户是两层:访客 = `EndUser`(无邮箱密码),登录身份 = `Account`。SSO 登录后身份落到哪一层,有三条候选:

| 候选 | 说明 |
|---|---|
| A. 复用 console Account(选定) | 走 `_generate_account` + `AccountIntegrate(provider="jd_sso")`,与 console 京东 SSO 同一条管道,账号进租户、占 license 席位 |
| B. 只做 EndUser 标记 | 不建 Account,只给访客打 sso 标记,无法做指定成员/组织全员校验 |
| C. 独立 webapp 账号体系 | 与 console 账号割裂,重复建设 |

### 决策

**选 A**。webapp SSO 回调复用 `controllers/console/auth/oauth._generate_account` + `services/jd_sso_service.to_oauth_user_info`,`provider=jd_sso`,与 console 登录完全同源、同表、同席位语义。邮箱密码/验证码登录复用 `webapp_auth_service.authenticate`,同样落到 Account。

### 后果

- 正面:身份唯一,access_mode 的"指定成员/组织全员"才能落到真实账户;无需新建身份体系。
- 负面:SSO 登录会触发建号/建工作区/占席位,受 `ALLOW_REGISTER`、`ALLOW_CREATE_WORKSPACE`、license 配额约束(与 console 一致)。

---

## 决策 3: access_mode 数据落 `sites` 表

### 决策

`access_mode`(枚举 `public/private/private_all/sso_verified`)作为一列加到 `sites` 表,默认 `public`,保证存量已发布 Agent 行为不变(当前全匿名)。

- `sites` 与 `apps` 是 1:1,且访问点页 UI 本就围绕 `site`;权限是 webapp 站点属性,不放到 app 主表。
- ~~`enable_sso` 是 SSO 能力开关(控制 `/sso/*` 端点可用性与登录页 SSO 入口);`access_mode` 是访问策略。二者正交。~~(决策 8 收敛:`enable_sso` 概念整体删除,SSO 可用性由 `access_mode != public` 直接判定)

### 后果

- 正面:与访问点页现有 `site` 读写链路对齐,最小迁移。
- 负面:access_mode 语义从"全局系统特征 + 企业插件"收敛为"站点属性",不再有全局开关。

---

## 决策 4: 指定成员白名单 — 本地表,仅 account 级

### 背景

老 Dify 的"指定成员"(`private`)与"组织全员"(`private_all`)白名单/群组语义由企业插件 `/webapp/permission` 提供,含 `GROUP`/`ACCOUNT` 两种 subject。本地已无群组概念(群组随企业插件 RBAC 一并移除)。

### 决策

新建本地表 `webapp_access_controls(app_id, account_id)`,唯一约束 `(app_id, account_id)`,`subject_type` 恒为 account:

| access_mode | 判定 |
|---|---|
| `public` | 无需登录,匿名 passport(现状) |
| `private` | 必须登录,且 `account_id` 在白名单 |
| `private_all` | 必须登录,且 account 属于 app 所在租户成员 |
| `sso_verified` | 必须登录,且 account 绑定 `jd_sso`(SSO 验证) |

### 后果

- 正面:可落地、可校验,不引入伪造的群组抽象。
- 负面:失去"按群组授权",如未来需要群组需另行设计(本地群组或复用租户角色)。

---

## 决策 5: 登录方式 — 全套恢复,前端当前只开放 SSO

### 决策

后端恢复三种登录方式(SSO + 邮箱密码 + 邮箱验证码)与忘记密码;登录页**当前唯一入口为京东 SSO**(邮箱密码/验证码表单后端可达、入口隐藏,决策 8 后无 `enable_sso` 开关参与判定)。这与 console `D-9` 决策("SSO 唯一入口")保持一致。

### 后果

- 正面:老 Dify 登录能力完整恢复,后续按配置放开邮箱入口即可。
- 负面:当前若 SSO 配错,访客无法走邮箱自服务(运维可走 console 链路恢复)。

---

## 决策 6: 去掉系统级 `webapp_auth.enabled` 门控,改为 per-app 判定

### 决策

老 Dify 以 `FeatureService.get_system_features().webapp_auth.enabled`(企业 license 特征)为总开关。本地化后无 license 门控,改为直接读 `site.access_mode`:`access_mode != public` 即进入鉴权链路,`public` 走匿名。删除对 `FeatureService.webapp_auth` 的依赖。

### 后果

- 正面:去掉外部 license 依赖,判定路径单一。
- 负面:失去"平台级一键关闭 webapp 鉴权"的开关(可按需再加系统特征,本期不做)。

---

## 决策 7: SSO 协议 — 用 JD ssa,非旧企业 SSO

### 决策

老 webapp SSO(`sso-auth.tsx`/`external-member-sso-auth.tsx`)走企业插件的 SAML/OIDC/OAuth2(`fetchMembers*SSOUrl` → `/enterprise/sso/*`),不可恢复。本需求 SSO 用**京东 ssa**,复用 console 已验证的 `libs/jd_sso.py` + `jd_sso_service.py`,新增 webapp 侧薄控制器 `web/sso.py`(`/sso/login` 302 + `/sso/callback`),认证身份落到 Account(决策 2)。这是"老 Dify 没有、需自研"的部分。

### 后果

- 正面:与 console 登录同一 ssa 集成、同一验票语义、同一降级策略,已 E2E 实证。
- 负面:不支持 SAML/OIDC/OAuth2 第三方 IdP;如将来需要再扩展。

---

## 决策 8: 撤下 SSO 开关 —— `enable_sso` 概念整体删除

### 背景

E2E 验证期间在访问控制弹窗上发现组合坑:登录入口唯一(京东 SSO,决策 5)的现实下,
四模式 × 开关两态共 8 个组合中——「任何人」下开关无意义(匿名直达,不出登录页),
其余三种模式下开关唯一有效值为「开」(关掉即"配得出但没人进得来"的死配置:
登录页只渲染 SSO 按钮,而后端 `/sso/login` 又被 `enable_sso=false` 拒掉)。
唯一合法取值的开关不是开关,是死配置制造机。

### 决策

**删除,不推导。**

- 数据模型:`sites.enable_sso` 列移除(migration 尚未推送远端,直接改干净,不留 add-then-drop)。
- 后端:`/sso/login` 站点门禁由 `site.enable_sso` 改为 `site.access_mode != public`
  (public 匿名可达、无需登录;非 public 即 SSO 可用)。console site 契约同步移除该字段,
  契约包重新生成。
- 前端:访问控制弹窗撤下「已启用 SSO」整行,保存只提交 `access_mode`;
  SettingsModal 的 `enable_sso` 透传、相关 i18n key(23 locale)、单测一并清理。
- 未来邮箱密码/验证码入口真正开放时,如需「强制 SSO / 允许邮箱自服务」的企业管控语义,
  再以「登录方式」区块重新设计(决策 5 的负向注记仍有效)。

### 后果

- 正面:「访问受保护 ⇒ SSO 可用」成为数据模型层面的事实,死配置组合不可构造;
  UI 少一个无有效自由度的控件;前后端代码净减。
- 负面:失去「受保护应用临时关闭 SSO 登录通道」的运维旋钮(需要时由运维改 `access_mode` 或平台配置)。
