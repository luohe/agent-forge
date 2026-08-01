# 第三方集成代理 API 接口清单

Blueprint: console（共用 console 蓝图）
路由前缀: /console/api
说明: Dify 后端代理第三方数据源操作（Notion、网站爬取等），为前端知识库导入提供统一接口

## 路由注册方式

- 注册在 `console_ns` namespace 下
- 使用 `@console_ns.route(...)` 装饰器定义路由
- 实际访问路径前缀为 `/console/api`

## 接口列表

### Notion 数据源

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| DataSourceNotionListApi | /console/api/notion/pre-import/pages | GET | 获取已授权 Notion 工作空间的页面列表，用于选择导入目标 | controllers/console/datasets/data_source.py |
| DataSourceNotionPagePreview | /console/api/notion/pages/\<page_id\>/\<page_type\>/preview | GET | 预览 Notion 页面内容（在导入前查看） | controllers/console/datasets/data_source.py |
| DatasetNotionIndexingEstimate | /console/api/datasets/notion-indexing-estimate | POST | 估算 Notion 页面导入后的索引分段数和 token 消耗 | controllers/console/datasets/data_source.py |
| DatasetNotionSync | /console/api/datasets/\<dataset_id\>/notion/sync | GET | 同步整个知识库中所有 Notion 来源文档 | controllers/console/datasets/data_source.py |
| DocumentNotionSync | /console/api/datasets/\<dataset_id\>/documents/\<document_id\>/notion/sync | GET | 同步单个 Notion 来源文档 | controllers/console/datasets/data_source.py |

### 网站爬取

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| WebsiteCrawlApi | /console/api/website/crawl | POST | 创建网站爬取任务，支持 firecrawl/watercrawl/jinareader 三种 provider | controllers/console/datasets/website.py |
| WebsiteCrawlStatusApi | /console/api/website/crawl/status/\<job_id\> | GET | 查询爬取任务执行状态和结果 | controllers/console/datasets/website.py |

## 补充说明

### Notion 集成流程

1. 用户通过 OAuth 授权 Notion（见 OAuth-SSO-API.md 中的数据源 OAuth 端点）
2. 前端调用 `/notion/pre-import/pages` 获取已授权页面列表
3. 用户选择页面后，通过知识库创建/导入流程将页面内容索引
4. 后续可通过 sync 接口手动同步 Notion 内容更新

### 网站爬取 Provider

| Provider | 说明 |
|----------|------|
| firecrawl | Firecrawl 服务（自托管或 SaaS） |
| watercrawl | WaterCrawl 服务 |
| jinareader | Jina Reader API |

### 网站爬取请求参数

```json
{
  "provider": "firecrawl",
  "url": "https://example.com",
  "options": {
    "crawl_sub_pages": true,
    "limit": 10,
    "max_depth": 2
  }
}
```

### 依赖关系

- Notion 接口依赖 `langgenius/notion_datasource` 插件提供底层能力
- 网站爬取依赖 `services.website_service.WebsiteService` 封装各 provider 的调用逻辑
- 所有接口需要登录 + 账号初始化完成
