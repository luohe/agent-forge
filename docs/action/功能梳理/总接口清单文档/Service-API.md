# Service API 接口清单

Blueprint: service_api
路由前缀: /v1

---

## 根路由 (index)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| IndexApi | /v1/ | 获取 API 欢迎信息及版本号 | controllers/service_api/index.py |

---

## 应用模块 (app)

### 应用信息

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| AppParameterApi | /v1/parameters | 获取应用输入参数与配置 | controllers/service_api/app/app.py |
| AppMetaApi | /v1/meta | 获取应用元信息（工具图标等） | controllers/service_api/app/app.py |
| AppInfoApi | /v1/info | 获取应用基本信息（名称、描述、标签、模式） | controllers/service_api/app/app.py |
| AppSiteApi | /v1/site | 获取应用 WebApp 站点配置 | controllers/service_api/app/site.py |

### 补全与对话

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| CompletionApi | /v1/completion-messages | 发送补全消息（文本生成应用） | controllers/service_api/app/completion.py |
| CompletionStopApi | /v1/completion-messages/{task_id}/stop | 停止补全消息生成任务 | controllers/service_api/app/completion.py |
| ChatApi | /v1/chat-messages | 发送聊天消息（对话/Agent/高级对话应用） | controllers/service_api/app/completion.py |
| ChatStopApi | /v1/chat-messages/{task_id}/stop | 停止聊天消息生成任务 | controllers/service_api/app/completion.py |

### 会话管理

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| ConversationApi | /v1/conversations | 获取当前用户的会话列表 | controllers/service_api/app/conversation.py |
| ConversationDetailApi | /v1/conversations/{c_id} | 删除指定会话 | controllers/service_api/app/conversation.py |
| ConversationRenameApi | /v1/conversations/{c_id}/name | 重命名会话或自动生成名称 | controllers/service_api/app/conversation.py |
| ConversationVariablesApi | /v1/conversations/{c_id}/variables | 获取会话变量列表 | controllers/service_api/app/conversation.py |
| ConversationVariableDetailApi | /v1/conversations/{c_id}/variables/{variable_id} | 更新会话变量值 | controllers/service_api/app/conversation.py |

### 消息与反馈

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| MessageListApi | /v1/messages | 获取会话历史消息列表 | controllers/service_api/app/message.py |
| MessageFeedbackApi | /v1/messages/{message_id}/feedbacks | 提交消息反馈（点赞/踩） | controllers/service_api/app/message.py |
| AppGetFeedbacksApi | /v1/app/feedbacks | 获取应用全部反馈列表 | controllers/service_api/app/message.py |
| MessageSuggestedApi | /v1/messages/{message_id}/suggested | 获取下一步建议问题 | controllers/service_api/app/message.py |

### 语音

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| AudioApi | /v1/audio-to-text | 语音转文字（ASR） | controllers/service_api/app/audio.py |
| TextApi | /v1/text-to-audio | 文字转语音（TTS） | controllers/service_api/app/audio.py |

### 文件

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| FileApi | /v1/files/upload | 上传文件（用于多模态对话） | controllers/service_api/app/file.py |
| FilePreviewApi | /v1/files/{file_id}/preview | 预览/下载已上传文件 | controllers/service_api/app/file_preview.py |

### 工作流 ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| WorkflowRunApi | /v1/workflows/run | 执行工作流 | ~~controllers/service_api/app/workflow.py~~ |
| WorkflowRunByIdApi | /v1/workflows/{workflow_id}/run | 按指定版本 ID 执行工作流 | ~~controllers/service_api/app/workflow.py~~ |
| WorkflowRunDetailApi | /v1/workflows/run/{workflow_run_id} | 获取工作流运行详情 | ~~controllers/service_api/app/workflow.py~~ |
| WorkflowTaskStopApi | /v1/workflows/tasks/{task_id}/stop | 停止工作流任务 | ~~controllers/service_api/app/workflow.py~~ |
| WorkflowAppLogApi | /v1/workflows/logs | 获取工作流执行日志（分页+过滤） | ~~controllers/service_api/app/workflow.py~~ |
| WorkflowEventsApi | /v1/workflow/{task_id}/events | 流式获取工作流执行事件（SSE 恢复） | ~~controllers/service_api/app/workflow_events.py~~ |

### 人工输入表单 ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| WorkflowHumanInputFormApi | /v1/form/human_input/{form_token} | GET: 获取暂停的人工输入表单；POST: 提交表单 | ~~controllers/service_api/app/human_input_form.py~~ |

### 标注

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| AnnotationReplyActionApi | /v1/apps/annotation-reply/{action} | 启用/禁用标注回复功能 | controllers/service_api/app/annotation.py |
| AnnotationReplyActionStatusApi | /v1/apps/annotation-reply/{action}/status/{job_id} | 获取标注回复配置任务状态 | controllers/service_api/app/annotation.py |
| AnnotationListApi | /v1/apps/annotations | GET: 获取标注列表；POST: 创建标注 | controllers/service_api/app/annotation.py |
| AnnotationUpdateDeleteApi | /v1/apps/annotations/{annotation_id} | PUT: 更新标注；DELETE: 删除标注 | controllers/service_api/app/annotation.py |

---

## 知识库模块 (dataset)

### 知识库 CRUD

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| DatasetListApi | /v1/datasets | GET: 分页获取知识库列表；POST: 创建空知识库 | controllers/service_api/dataset/dataset.py |
| DatasetApi | /v1/datasets/{dataset_id} | GET: 获取知识库详情；PATCH: 更新知识库；DELETE: 删除知识库 | controllers/service_api/dataset/dataset.py |

### 文档状态批量操作

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| DocumentStatusApi | /v1/datasets/{dataset_id}/documents/status/{action} | 批量启用/禁用/归档/取消归档文档 | controllers/service_api/dataset/dataset.py |

### 知识库标签

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| DatasetTagsApi | /v1/datasets/tags | GET: 列出所有标签；POST: 创建标签；PATCH: 更新标签；DELETE: 删除标签 | controllers/service_api/dataset/dataset.py |
| DatasetTagBindingApi | /v1/datasets/tags/binding | POST: 绑定标签到知识库 | controllers/service_api/dataset/dataset.py |
| DatasetTagUnbindingApi | /v1/datasets/tags/unbinding | POST: 解绑标签 | controllers/service_api/dataset/dataset.py |
| DatasetTagsBindingStatusApi | /v1/datasets/{dataset_id}/tags | GET: 获取指定知识库的绑定标签列表 | controllers/service_api/dataset/dataset.py |

### 文档管理

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| DocumentAddByTextApi | /v1/datasets/{dataset_id}/document/create-by-text | 通过文本内容创建文档 | controllers/service_api/dataset/document.py |
| DeprecatedDocumentAddByTextApi | /v1/datasets/{dataset_id}/document/create_by_text | [已废弃] 通过文本创建文档（下划线路由） | controllers/service_api/dataset/document.py |
| DocumentUpdateByTextApi | /v1/datasets/{dataset_id}/documents/{document_id}/update-by-text | 通过文本内容更新文档 | controllers/service_api/dataset/document.py |
| DeprecatedDocumentUpdateByTextApi | /v1/datasets/{dataset_id}/documents/{document_id}/update_by_text | [已废弃] 通过文本更新文档（下划线路由） | controllers/service_api/dataset/document.py |
| DocumentAddByFileApi | /v1/datasets/{dataset_id}/document/create-by-file | 通过上传文件创建文档 | controllers/service_api/dataset/document.py |
| DeprecatedDocumentUpdateByFileApi | /v1/datasets/{dataset_id}/documents/{document_id}/update-by-file | 通过上传文件更新文档 | controllers/service_api/dataset/document.py |
| DocumentListApi | /v1/datasets/{dataset_id}/documents | GET: 获取文档列表（分页+过滤） | controllers/service_api/dataset/document.py |
| DocumentBatchDownloadZipApi | /v1/datasets/{dataset_id}/documents/download-zip | 批量下载文档为 ZIP 压缩包 | controllers/service_api/dataset/document.py |
| DocumentIndexingStatusApi | /v1/datasets/{dataset_id}/documents/{batch}/indexing-status | 查询文档批次索引进度 | controllers/service_api/dataset/document.py |
| DocumentDownloadApi | /v1/datasets/{dataset_id}/documents/{document_id}/download | 获取文档原始文件下载 URL | controllers/service_api/dataset/document.py |
| DocumentApi | /v1/datasets/{dataset_id}/documents/{document_id} | GET: 获取文档详情；PATCH: 更新文档（文件）；DELETE: 删除文档 | controllers/service_api/dataset/document.py |

### 分段/Chunk 管理

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| SegmentApi | /v1/datasets/{dataset_id}/documents/{document_id}/segments | POST: 创建分段；GET: 获取分段列表 | controllers/service_api/dataset/segment.py |
| DatasetSegmentApi | /v1/datasets/{dataset_id}/documents/{document_id}/segments/{segment_id} | POST: 更新分段；DELETE: 删除分段 | controllers/service_api/dataset/segment.py |
| ChildChunkApi | /v1/datasets/{dataset_id}/documents/{document_id}/segments/{segment_id}/child_chunks | POST: 创建子分段；GET: 获取子分段列表 | controllers/service_api/dataset/segment.py |
| DatasetChildChunkApi | /v1/datasets/{dataset_id}/documents/{document_id}/segments/{segment_id}/child_chunks/{child_chunk_id} | DELETE: 删除子分段；PATCH: 更新子分段 | controllers/service_api/dataset/segment.py |

### 检索测试

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| HitTestingApi | /v1/datasets/{dataset_id}/hit-testing, /v1/datasets/{dataset_id}/retrieve | 知识库检索测试/语义搜索 | controllers/service_api/dataset/hit_testing.py |

### 元数据管理

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| DatasetMetadataCreateServiceApi | /v1/datasets/{dataset_id}/metadata | POST: 创建自定义元数据字段；GET: 获取元数据字段列表 | controllers/service_api/dataset/metadata.py |
| DatasetMetadataServiceApi | /v1/datasets/{dataset_id}/metadata/{metadata_id} | PATCH: 更新元数据字段名；DELETE: 删除元数据字段 | controllers/service_api/dataset/metadata.py |
| DatasetMetadataBuiltInFieldServiceApi | /v1/datasets/{dataset_id}/metadata/built-in | GET: 获取系统内置元数据字段列表 | controllers/service_api/dataset/metadata.py |
| DatasetMetadataBuiltInFieldActionServiceApi | /v1/datasets/{dataset_id}/metadata/built-in/{action} | POST: 启用/禁用内置元数据字段 | controllers/service_api/dataset/metadata.py |
| DocumentMetadataEditServiceApi | /v1/datasets/{dataset_id}/documents/metadata | POST: 批量更新文档元数据 | controllers/service_api/dataset/metadata.py |

### RAG Pipeline（知识管道） ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| DatasourcePluginsApi | /v1/datasets/{dataset_id}/pipeline/datasource-plugins | GET: 列出管道中配置的数据源插件节点 | ~~controllers/service_api/dataset/rag_pipeline/rag_pipeline_workflow.py~~ |
| DatasourceNodeRunApi | /v1/datasets/{dataset_id}/pipeline/datasource/nodes/{node_id}/run | POST: 运行单个数据源节点 | ~~controllers/service_api/dataset/rag_pipeline/rag_pipeline_workflow.py~~ |
| PipelineRunApi | /v1/datasets/{dataset_id}/pipeline/run | POST: 执行完整知识管道 | ~~controllers/service_api/dataset/rag_pipeline/rag_pipeline_workflow.py~~ |
| KnowledgebasePipelineFileUploadApi | /v1/datasets/pipeline/file-upload | POST: 上传文件供知识管道使用 | ~~controllers/service_api/dataset/rag_pipeline/rag_pipeline_workflow.py~~ |

---

## 终端用户模块 (end_user)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| EndUserApi | /v1/end-users/{end_user_id} | GET: 根据 ID 获取终端用户详情 | controllers/service_api/end_user/end_user.py |

---

## 工作空间模块 (workspace)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| ModelProviderAvailableModelApi | /v1/workspaces/current/models/model-types/{model_type} | GET: 获取指定类型的可用模型列表 | controllers/service_api/workspace/models.py |
