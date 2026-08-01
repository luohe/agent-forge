# Marketplace API 接口清单

外部服务: Marketplace（独立于 Dify 后端的插件市场服务）
说明: 前端直接调用 Marketplace 服务获取插件/模板信息，Dify 后端不代理这些请求

## 路由说明

- 该组接口由 Marketplace 独立服务提供，前端通过配置的 Marketplace Base URL 直接调用
- 不经过 Dify 后端路由注册，无 Blueprint
- 认证方式由 Marketplace 服务自行管理

## 接口列表

| 接口路径 | HTTP 方法 | 功能概述 |
|----------|-----------|----------|
| /collections | GET | 获取市场插件集合列表 |
| /collections/{collectionId}/plugins | POST | 获取某集合下的插件列表（支持分页/筛选） |
| /plugins/search/advanced | POST | 高级搜索插件 |
| /bundles/search/advanced | POST | 高级搜索 Bundle |
| /plugins/identifier | GET | 通过 identifier 获取插件清单信息 |
| /plugins/{org}/{name} | GET | 获取插件详细信息（描述、版本、下载量等） |
| /bundles/{org}/{name}/{version} | GET | 获取 Bundle 依赖信息 |
| /plugins/{pluginId}/versions | GET | 获取插件历史版本列表 |
| /plugins/{pluginUID} | GET | 通过 UID 获取插件 manifest 信息 |
| /plugins/identifier/batch | POST | 批量获取插件信息 |
| /plugins/versions/batch | POST | 批量按版本获取插件信息 |
| /plugins/{organization}/{pluginName}/{version}/download | GET | 下载插件包（.difypkg） |
| /templates/{templateId} | GET | 获取 Marketplace 模板详情 |
| /templates/{templateId}/dsl | GET | 获取模板 DSL 内容 |

## 补充说明

### 前端调用方式

前端通过 `NEXT_PUBLIC_MARKETPLACE_URL` 环境变量配置 Marketplace 服务地址，请求均带 `X-Marketplace-Token` 头用于认证。

### 与 Console API 的关系

Console API 中的 `/workspaces/current/plugin/install/marketplace` 等接口是 Dify 后端侧的安装操作，安装前的浏览/搜索/详情查看由前端直接调用 Marketplace 服务完成。
