# Console 京东 SSO 登录 — 前端 TRD

> 状态: 草稿 | 日期: 2026-10-31

## 关联文档

- 需求来源: [console-jd-sso-login](../01-需求池/console-jd-sso-login.md)
- PRD: [console-jd-sso-login](../02-PRD/console-jd-sso-login.md)(基线: 7 US / 10 FR / 14 AC,前端条 FR-5/FR-6/FR-7)
- 后端 TRD: [console-jd-sso-login-backend](./console-jd-sso-login-backend.md)(SystemFeature 字段、sso 端点契约)
- 任务拆解: [console-jd-sso-login](../07-任务拆解与排期/console-jd-sso-login.md)
- 决策记录: [console-jd-sso-login-decisions](../10-决策记录/console-jd-sso-login-decisions.md)(D-6: 不加按钮文案配置字段——本文档 i18n 硬编码的依据)
- 参照: [social-auth.tsx](../../../web/app/signin/components/social-auth.tsx)(组件模式)、[normal-form.tsx](../../../web/app/signin/normal-form.tsx)(组合位)

本文档是技术方案,不是当前代码事实。实现前以代码为准。

## 概述

仅 signin 页改造:新增一个「京东 SSO 登录」按钮组件,在 `normal-form.tsx` 按 `SystemFeature.enable_jd_sso_login` 开关渲染。整页 `<a href>` 跳转,不走 axios/fetch;文案 i18n 硬编码;按钮视觉与 `SocialAuth` 的 GitHub/Google 按钮同风格。

**本端范围刻意极小**:登录流程的所有状态都在后端(callback URL 302 链),前端只是触发入口,不维护 sso 相关状态。

## 模块结构

**新增文件:**

| 文件 | 角色 |
|---|---|
| `web/app/signin/components/jd-sso-auth.tsx` | 「京东 SSO 登录」按钮(整页 `<a href>` 跳转) |
| `web/app/signin/components/__tests__/jd-sso-auth.spec.tsx`(若该目录有同模式测试约定) | 组件单测 |

**修改文件:**

| 文件 | 变更 | 原因 |
|---|---|---|
| [web/app/signin/normal-form.tsx](../../../web/app/signin/normal-form.tsx):77-92 | 加 `hasJdSsoLogin` 开关 + 渲染 `{hasJdSsoLogin && <JdSsoAuth />}` + `showORLine` 联并(保留 `&& hasEmailLogin` 语义)+ `noLoginMethodsConfigured` 联并 | PRD FR-6 |
| **`packages/contracts/generated/api/console/system-features/types.gen.ts`** 自动生成,**不手工改** | 重跑 `gen-api-contract`(见 §3.3)后自动多字段 | 后端 SystemFeatureModel 是 source of truth |
| [web/test/console/system-features.ts](../../../web/test/console/system-features.ts) | 手工补 `enable_jd_sso_login: false`——必填类型,漏改 typecheck 失败 | mock fixture 唯一手改点 |
| `web/i18n/*/login.json` 全部 23 个 locale(不是 `.ts`) | 各加 `withJdSso` 键;`find web/i18n -name "login.ts"` 返回 0 实证 | PRD FR-7 / 项目 i18n 规则(新增 key 必须同步全 locale,漏 typecheck 失败) |

**零改动:**

- [social-auth.tsx](../../../web/app/signin/components/social-auth.tsx)(GitHub/Google)、`sso-auth.tsx`(企业版死路,勿动)——JdSsoAuth 是并列新组件,不对它们做任何参数化改造
- **`web/app/(shareLayout)/webapp-signin/normalForm.tsx`(独立入口)**——本期**明确不改**,与 PRD 范围仅 console signin 一致;该文件与 console signin 有同款 `sso_enforced_for_signin` 分支但服务面完全不同(share 页),若未来要支持 sso 登录 webapp(移动 embed)单独开需求
- axios/service 层——sso 登录是整页跳转,无 API 调用面
- 全局 auth context / hooks——sso 登录完成后由后端种 cookie,前端按现有机制消费,无需新 hook

## 核心设计

### 3.1 `jd-sso-auth.tsx`(PRD FR-5)

照搬 `social-auth.tsx` 模板,差别仅在:

- **URL**:`${API_PREFIX}/sso/login`(后端契约,见 backend TRD §3.7);`API_PREFIX` 复用 social-auth 同款 import
- **query 透传**:`invite_token`/`timezone`/`language` 三项照抄 social-auth 的 `getOAuthLink` 构造方式
- **文案**:`t(($) => $.withJdSso, { ns: 'login' })`
- **图标**:无 GitHub/Google 那种品牌 SVG 资产,用 `RiDoorLockLine`(react-icons,项目内已有依赖)或纯文案;避免为 sso 新建 icon 资产
- **跳转方式**:整页 `<a href>`,**不走 axios/fetch**——sso 登录是浏览器级跳转流(302 链),不是 XHR API 调用,这是有意为之而非偷懒

示意(照抄 `social-auth.tsx:20-31` 的 `getOAuthLink` 形态——**searchParams 全量透传**,invite_token 自动携带,**不需要**单独从 store 取):

```tsx
const JdSsoAuth = () => {
  const { t } = useTranslation()
  const searchParams = useSearchParams()
  // 与 social-auth 一致:全量透传 searchParams(invite_token 顺路),再 set timezone/language
  const params = new URLSearchParams(searchParams.toString())
  params.set('timezone', Intl.DateTimeFormat().resolvedOptions().timeZone)
  params.set('language', getCurrentLanguage())
  const link = `${API_PREFIX}/sso/login?${params.toString()}`
  return (
    <a href={link}>
      <Button className="w-full">
        <RiDoorLockLine className="mr-2" />
        {t(($) => $.withJdSso, { ns: 'login' })}
      </Button>
    </a>
  )
}
```

### 3.2 `normal-form.tsx` 组合(PRD FR-6)

- **开关位置**(现有 flag 并列,第 82 行附近):

```ts
const hasJdSsoLogin = Boolean(systemFeatures.enable_jd_sso_login)
// 现实版式(源码确认):showORLine 需保留 `&& hasEmailLogin` 尾部语义;同时 jd-sso
// 必须联并进 noLoginMethodsConfigured,否则"仅 jd-sso 单一登录方式"的部署会被
// allMethodsAreDisabled 误判为"无任何登录方式"而整页不渲染
const showORLine = (hasSocialLogin || hasSsoLogin || hasJdSsoLogin) && hasEmailLogin
const noLoginMethodsConfigured = !hasEmailLogin && !hasSocialLogin && !hasSsoLogin && !hasJdSsoLogin
```

- **渲染位置**:放 `SocialAuth` 之后、`SSOAuth`(企业版)之前——优先级秩序是「邮箱 > 社交 > 京东内部 SSO > 企业 SSO」。京东内网部署上实际只有 jd-sso 这一项会显(social/企业 SSO 未配),视觉顺序不影响功能但需要可预期
- **不引入条件渲染外的状态**:按钮无 loading/disabled 态——整页跳转本身就是 loading
- **联并点参照**:[normal-form.tsx:89-91](../../../web/app/signin/normal-form.tsx) `showORLine / noLoginMethodsConfigured` 是两条独立派生 flag,**两处都要把 `hasJdSsoLogin` 加进去**——只改一处会造成行为回归

### 3.3 SystemFeature 类型同步

后端(backend TRD §3.5)在 `SystemFeatureModel` 加 `enable_jd_sso_login`,前端类型不是手写——是**自动生成物**:

1. **TS 类型落点**:`packages/contracts/generated/api/console/system-features/types.gen.ts`(由 `gen-api-contract` 脚本从后端 schema 生成)
2. **流程**:backend `SystemFeatureModel` 加字段 → 跑一次 `packages/contracts` 下的 `gen-api-contract`(见 `packages/contracts/package.json`)→ TS 类型自动重生成
3. **mock fixture**:[web/test/console/system-features.ts](../../../web/test/console/system-features.ts) 手工补 `enable_jd_sso_login: false`——frontend TRD 类型是必填,漏改会 typecheck 失败(这是好事;在任务里点名)
4. **消费侧**(`web/features/system-features/client.ts` 等)**不改**——透传对象已自动扩充

**零手工改动 TS 生成文件**(下一跑 gen-api-contract 会覆盖);**唯一手改点是 mock fixture**。

### 3.4 i18n(PRD FR-7 / 项目 i18n 规则)

i18n 文件形态是 **`login.json` 而非 `login.ts`**(仓库 23 个 locale 全部如此,`find web/i18n -name "login.ts"` 命中 0)。23 个 locale 的 `web/i18n/*/login.json` 都加 `withJdSso` 键,主三语言手动翻译,其余回落 en:

| locale | 值 |
|---|---|
| zh-Hans | `"withJdSso": "京东 SSO 登录"` |
| zh-Hant | `"withJdSso": "京東 SSO 登入"` |
| en-US | `"withJdSso": "Login with JD SSO"` |
| ja-JP | `"withJdSso": "JD SSO でログイン"` |
| 其他 19 个 locale | 同 en-US 回落 |

(键名 `withJdSso` 遵循 `withGitHub`/`withGoogle`/`withSSO` 同款命名,见 [web/i18n/zh-Hans/login.json](../../../web/i18n/zh-Hans/login.json) 现有 100-102 行;漏 locale typecheck 即失败。)

### 3.5 状态流转(前端视角)

```
signin 页加载
  ├ systemFeatures.enable_jd_sso_login === false → 不渲染按钮(零差异,US-6)
  └ true → 渲染按钮
                │
                ▼ 用户点击
       <a href> 整页跳转到 /console/api/sso/login → 302 ssa → ... → 302 回 /apps
                │
                ▼
       前端无感知(callback 在后端,cookie 由后端种,落地页由后端 302 决定)
```

失败路径全部走后端 302 → `/signin?message=...` → 现有 message banner 机制统一渲染,**前端零新逻辑**。

## 配置变更

前端**零环境变量变更**。仅消费后端下发的 `systemFeatures.enable_jd_sso_login`(由后端 `JD_SSO_ENABLED` + 凭证完整性联合决定,backend TRD §3.5)。

## 验证方式

### 前端单测(若 signin 有 `__tests__` 同模式)

| 用例 | 断言 |
|---|---|
| `enable_jd_sso_login=false` | 按钮不渲染 |
| `enable_jd_sso_login=true` | 按钮渲染,文案 = i18n `withJdSso` |
| URL 拼接 | `<a href>` 含 `/sso/login?`,含 invite_token/timezone/language 透传 |
| normal-form 组合 | `hasJdSsoLogin` 联并 `showORLine`(独立 sso 时也显分隔线) |

### 手动验证(实现 PR 验收)

- [ ] `enable_jd_sso_login=false`(默认)→ signin 页与上游逐字节零差异
- [ ] `enable_jd_sso_login=true` → 出现按钮,位置在 SocialAuth 后、SSOAuth 前
- [ ] 点击按钮 → 302 链走完,success 落到 `/apps`,无 console 报错
- [ ] callback 失败场景(后端 mock 制造)→ signin 页 banner 显示 `SSO 登录失败,请重试`
- [ ] 邀请链接 `?invite_token=...` 下点 sso 登录 → invite-settings 流转正确

### 回归

- i18n 全 locale typecheck(`web/` i18n 类型强制全 key 同步,编译即失败检出)
- 现有 signin E2E(邮箱/GitHub 链路)零回归

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 漏配 locale key → 编译期漏现 | 运维态按钮无文案 | web i18n 是类型强约束,补 locale 是机械工作;按项目规则"新增 key 必须同步全 locale"上检查清单 |
| 图标选择偏离品牌一致性 | 视觉违和 | `RiDoorLockLine` 是身份/门锁通用 icon,不模仿京东 logo(版权/品牌边界);与 SocialAuth 按钮并列视觉对比人工 review |
| 按钮误渲染在不允许的部署形态 | 引导点失败 | gating 在**后端**(JD_SSO_ENABLED + 凭证完整),前端只信 systemFeatures——前端 bug 只可能不显按钮,不可能多显 |

## 相关决策

- [D-6: SystemFeature 不加按钮文案等扩展字段](../10-决策记录/console-jd-sso-login-decisions.md)——i18n 硬编码 `withJdSso` 的依据
- [决策 1: ssa 验票频率](../10-决策记录/console-jd-sso-login-decisions.md#决策-1-ssa-验票频率--callback-一次--refresh-续期第二次不做每请求验票)——续期 guard 在后端,前端 refresh 失败时按现有 401 → `/signin?message=...` 机制处理,无前端特化
