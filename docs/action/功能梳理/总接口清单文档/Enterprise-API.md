# Enterprise API 接口清单（云版/企业版特有）

Blueprint: console（共用 console 蓝图）
路由前缀: /console/api
说明: 云版（Cloud Edition）和企业版特有的接口，包括计费、教育优惠、WebApp 白名单等

## 路由注册方式

- 注册在 `console_ns` namespace 下
- 使用 `@console_ns.route(...)` 装饰器定义路由
- 大部分接口有 `@only_edition_cloud` 装饰器限制，仅云版可用

## 接口列表

### 计费（Billing）

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| Subscription | /console/api/billing/subscription | GET | 获取当前工作空间的订阅计划付款页面 URL | controllers/console/billing/billing.py |
| Invoices | /console/api/billing/invoices | GET | 获取当前工作空间的账单/发票页面 URL | controllers/console/billing/billing.py |
| PartnerTenants | /console/api/billing/partners/\<partner_key\>/tenants | PUT | 同步合作伙伴租户绑定关系 | controllers/console/billing/billing.py |

### 教育优惠（Education）

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| EducationVerifyApi | /console/api/account/education/verify | GET | 获取教育身份验证 token（用于嵌入第三方验证页面） | controllers/console/workspace/account.py |
| EducationApi | /console/api/account/education | POST | 提交教育版激活申请（携带验证 token + 学校信息） | controllers/console/workspace/account.py |
| EducationApi | /console/api/account/education | GET | 获取当前教育优惠状态（是否激活、到期时间等） | controllers/console/workspace/account.py |
| EducationAutoCompleteApi | /console/api/account/education/autocomplete | GET | 学校名称自动补全（输入关键词返回匹配学校列表） | controllers/console/workspace/account.py |

### WebApp 访问控制（企业版）

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| WebappSearchSubjects | /console/api/enterprise/webapp/search-subjects | GET | 搜索 WebApp 白名单候选人（用户/部门/群组） | 企业版私有代码 |
| WebappAuthAccessMode | /console/api/enterprise/webapp-auth/access-mode | GET | 获取 WebApp 访问模式配置（公开/白名单/成员限制） | 企业版私有代码 |

## 补充说明

### 版本限制

| 接口组 | 可用版本 |
|--------|---------|
| Billing | Cloud Edition（`@only_edition_cloud`） |
| Education | Cloud Edition（`@only_edition_cloud` + `@cloud_edition_billing_enabled`） |
| WebApp 访问控制 | Enterprise Edition（私有代码，开源仓库中无实现） |

### 计费接口特点

- 计费接口实质上是代理 Dify Billing Service 的调用
- 返回的是第三方支付/账单页面的 URL（如 Stripe），前端跳转展示
- 需要 tenant owner 或 admin 权限

### 教育优惠流程

1. 前端调用 `GET /account/education/verify` 获取验证 token
2. 用户通过第三方教育身份验证服务（如 SheerID）完成学生认证
3. 前端调用 `POST /account/education` 携带 token + institution 激活教育计划
4. 激活后获得免费额度或折扣

### 响应状态码

| 状态码 | 含义 |
|--------|------|
| 200 | 操作成功 |
| 400 | 参数无效或合作伙伴信息错误 |
| 403 | 非 Cloud Edition 或非 owner/admin 权限 |
| 404 | 资源不存在 |
