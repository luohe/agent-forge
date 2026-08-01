# Inner API 接口清单

Blueprint: inner_api
路由前缀: /inner/api

## 模块概览

Inner API 是 Dify 平台的内部接口层，供企业版 admin-api 服务、计费系统、插件守护进程（plugin daemon）及 dify-agent 后端调用。所有接口通过 `X-Inner-Api-Key` 请求头进行身份验证，按调用方分为三类鉴权：enterprise（企业管理）、billing（计费）、plugin（插件/Agent 反向调用）。

---

## 1. App 子模块 — DSL 导入导出

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| EnterpriseAppDSLImport | POST `/inner/api/enterprise/workspaces/<workspace_id>/dsl/import` | 企业管理后台向指定工作空间导入 YAML DSL 应用配置，需指定创建者邮箱以归属应用 | controllers/inner_api/app/dsl.py |
| EnterpriseAppDSLExport | GET `/inner/api/enterprise/apps/<app_id>/dsl` | 导出指定应用的 DSL 为 YAML 格式，支持 include_secret 参数控制是否包含密钥 | controllers/inner_api/app/dsl.py |

## 2. Knowledge 子模块 — 知识检索

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| InnerKnowledgeRetrieveApi | POST `/inner/api/knowledge/retrieve` | 插件/Agent 通过内部可信通道，从租户的一个或多个知识库中检索知识，返回工作流格式的来源列表 | controllers/inner_api/knowledge/retrieval.py |

## 3. Mail 子模块 — 内部邮件发送

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| EnterpriseMail | POST `/inner/api/enterprise/mail` | 企业版内部邮件发送，通过异步任务队列投递邮件（企业级通知与沟通） | controllers/inner_api/mail.py |
| BillingMail | POST `/inner/api/billing/mail` | 计费系统内部邮件发送，通过异步任务队列投递计费相关通知邮件 | controllers/inner_api/mail.py |

## 4. Plugin 子模块 — 插件反向调用

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| PluginInvokeLLMApi | POST `/inner/api/invoke/llm` | 插件反向调用 LLM 模型推理，返回流式响应 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeLLMWithStructuredOutputApi | POST `/inner/api/invoke/llm/structured-output` | 插件反向调用 LLM 并要求结构化输出，返回流式响应 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeTextEmbeddingApi | POST `/inner/api/invoke/text-embedding` | 插件反向调用文本嵌入模型生成向量 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeRerankApi | POST `/inner/api/invoke/rerank` | 插件反向调用重排序模型对文档进行相关性排序 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeTTSApi | POST `/inner/api/invoke/tts` | 插件反向调用文本转语音模型，返回流式音频响应 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeSpeech2TextApi | POST `/inner/api/invoke/speech2text` | 插件反向调用语音转文本模型 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeModerationApi | POST `/inner/api/invoke/moderation` | 插件反向调用内容审核模型进行文本安全检测 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeToolApi | POST `/inner/api/invoke/tool` | 插件反向调用工具（内置/自定义），返回流式响应 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeParameterExtractorNodeApi | POST `/inner/api/invoke/parameter-extractor` | 插件反向调用参数提取器节点，从查询中提取结构化参数 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeQuestionClassifierNodeApi | POST `/inner/api/invoke/question-classifier` | 插件反向调用问题分类器节点，对用户查询进行意图分类 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeAppApi | POST `/inner/api/invoke/app` | 插件反向调用 Dify 应用（对话/补全），返回流式响应 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeEncryptApi | POST `/inner/api/invoke/encrypt` | 插件反向调用加密/解密服务处理租户级敏感数据 | controllers/inner_api/plugin/plugin.py |
| PluginInvokeSummaryApi | POST `/inner/api/invoke/summary` | 插件反向调用摘要生成功能 | controllers/inner_api/plugin/plugin.py |
| PluginUploadFileRequestApi | POST `/inner/api/upload/file/request` | 插件请求文件上传签名 URL，用于将文件上传到平台存储 | controllers/inner_api/plugin/plugin.py |
| PluginDownloadFileRequestApi | POST `/inner/api/download/file/request` | 插件请求文件下载签名 URL，解析文件元数据（文件名、类型、大小）及签名下载地址 | controllers/inner_api/plugin/plugin.py |
| PluginFetchAppInfoApi | POST `/inner/api/fetch/app/info` | 插件获取指定应用的基本信息（名称、模式等） | controllers/inner_api/plugin/plugin.py |

## 5. Workspace 子模块 — 工作空间管理

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| EnterpriseWorkspace | POST `/inner/api/enterprise/workspace` | 企业管理后台创建新工作空间并指定 owner 账号（通过邮箱匹配） | controllers/inner_api/workspace/workspace.py |
| EnterpriseWorkspaceNoOwnerEmail | POST `/inner/api/enterprise/workspace/ownerless` | 企业管理后台创建无 owner 的工作空间（后续可单独分配） | controllers/inner_api/workspace/workspace.py |
| EnterprisePluginModelProvidersCacheInvalidate | POST `/inner/api/enterprise/workspace/plugin-model-providers/invalidate` | 批量清除指定工作空间的插件模型提供者缓存，用于配置变更后强制刷新 | controllers/inner_api/workspace/plugin_model_providers.py |

## 6. Runtime Credentials — 运行时凭据解析

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|---------|---------|---------|
| EnterpriseRuntimeCredentialsResolve | POST `/inner/api/enterprise/credentials/resolve` | 企业运行时批量解析模型/工具凭据，返回解密后的凭据值供 AppRunner 内存使用 | controllers/inner_api/runtime_credentials.py |

---

## 鉴权方式汇总

| 鉴权装饰器 | 验证机制 | 适用范围 |
|-----------|---------|---------|
| `enterprise_inner_api_only` | `X-Inner-Api-Key` == `INNER_API_KEY` | 企业管理后台接口 |
| `billing_inner_api_only` | 同上（别名） | 计费系统接口 |
| `plugin_inner_api_only` | `X-Inner-Api-Key` == `INNER_API_KEY_FOR_PLUGIN` | 插件守护进程反向调用接口 |
| `agent_inner_api_only` | 同 plugin（别名） | Agent 后端反向调用接口 |

## 接口统计

| 子模块 | 接口数量 |
|-------|---------|
| App (DSL) | 2 |
| Knowledge | 1 |
| Mail | 2 |
| Plugin (反向调用) | 16 |
| Workspace | 3 |
| Runtime Credentials | 1 |
| **合计** | **25** |
