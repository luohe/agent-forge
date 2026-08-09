# Dify API 代码模块地图

> 自动扫描生成于 2026-08-08，覆盖 api/ 全部目录、文件、类与公共方法。

---

## 1. controllers/ — HTTP 路由入口层

### 1.1 controllers/console/app/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| advanced_prompt_template.py | AdvancedPromptTemplateList | GET |
| annotation.py | AnnotationReplyActionApi | POST |
| | AppAnnotationSettingDetailApi | GET |
| | AppAnnotationSettingUpdateApi | POST |
| | AnnotationReplyActionStatusApi | GET |
| | AnnotationApi | GET, POST, DELETE |
| | AnnotationExportApi | GET |
| | AnnotationUpdateDeleteApi | POST, DELETE |
| | AnnotationBatchImportApi | POST |
| | AnnotationBatchImportStatusApi | GET |
| | AnnotationHitHistoryListApi | GET |
| app.py | AppListApi | GET, POST |
| | RecentAppListApi | GET |
| | StarredAppListApi | GET |
| | AppStarApi | POST, DELETE |
| | AppApi | GET, PUT, DELETE |
| | AppCopyApi | POST |
| | AppExportApi | GET |
| | AppPublishToCreatorsPlatformApi | POST |
| | AppNameApi | POST |
| | AppIconApi | POST |
| | AppSiteStatus | POST |
| | AppApiStatus | POST |
| | AppTraceApi | GET |
| app_import.py | AppImportApi | POST |
| | AppImportConfirmApi | POST |
| | AppImportCheckDependenciesApi | GET |
| audio.py | ChatMessageAudioApi | POST |
| | ChatMessageTextApi | POST |
| | TextModesApi | GET |
| completion.py | CompletionMessageApi | POST |
| | CompletionMessageStopApi | POST |
| | ChatMessageApi | POST |
| | ChatMessageStopApi | POST |
| conversation.py | CompletionConversationApi | GET |
| | CompletionConversationDetailApi | GET, DELETE |
| | ChatConversationApi | GET |
| | ChatConversationDetailApi | GET, DELETE |
| conversation_variables.py | ConversationVariablesApi | GET |
| mcp_server.py | AppMCPServerController | GET, POST, PUT |
| | AppMCPServerRefreshController | GET |
| message.py | ChatMessageListApi | GET |
| | MessageFeedbackApi | POST |
| | MessageAnnotationCountApi | GET |
| | MessageSuggestedQuestionApi | GET |
| | MessageFeedbackExportApi | GET |
| | MessageApi | GET |
| model_config.py | ModelConfigResource | POST |
| ops_trace.py | TraceAppConfigApi | GET, POST, PATCH, DELETE |
| site.py | AppSite | POST |
| | AppSiteAccessTokenReset | POST |
| statistic.py | DailyMessageStatistic | GET |
| | DailyConversationStatistic | GET |
| | DailyTerminalsStatistic | GET |
| | DailyTokenCostStatistic | GET |
| | AverageSessionInteractionStatistic | GET |
| | UserSatisfactionRateStatistic | GET |
| | AverageResponseTimeStatistic | GET |
| | TokensPerSecondStatistic | GET |

### 1.2 controllers/console/auth/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| activate.py | ActivateCheckApi | GET |
| | ActivateApi | POST |
| data_source_bearer_auth.py | ApiKeyAuthDataSource | GET |
| | ApiKeyAuthDataSourceBinding | POST |
| | ApiKeyAuthDataSourceBindingDelete | DELETE |
| data_source_oauth.py | OAuthDataSource | GET |
| | OAuthDataSourceCallback | GET |
| | OAuthDataSourceBinding | GET |
| | OAuthDataSourceSync | GET |
| email_register.py | EmailRegisterSendEmailApi | POST |
| | EmailRegisterCheckApi | POST |
| | EmailRegisterResetApi | POST |
| forgot_password.py | ForgotPasswordSendEmailApi | POST |
| | ForgotPasswordCheckApi | POST |
| | ForgotPasswordResetApi | POST |
| login.py | LoginApi | POST |
| | LogoutApi | POST |
| | ResetPasswordSendEmailApi | POST |
| | EmailCodeLoginSendEmailApi | POST |
| | EmailCodeLoginApi | POST |
| | RefreshTokenApi | POST |
| oauth.py | OAuthLogin | GET |
| | OAuthCallback | GET |
| oauth_server.py | OAuthServerAppApi | POST |
| | OAuthServerUserAuthorizeApi | POST |
| | OAuthServerUserTokenApi | POST |
| | OAuthServerUserAccountApi | POST |

### 1.3 controllers/console/billing/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| billing.py | Subscription | GET |
| | Invoices | GET |
| | PartnerTenants | PUT |
| compliance.py | ComplianceApi | GET |

### 1.4 controllers/console/datasets/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| data_source.py | DataSourceApi | GET, PATCH |
| | DataSourceNotionListApi | GET |
| | DataSourceNotionPreviewApi | GET |
| | DataSourceNotionIndexingEstimateApi | POST |
| | DataSourceNotionDatasetSyncApi | GET |
| | DataSourceNotionDocumentSyncApi | GET |
| datasets.py | DatasetListApi | GET, POST |
| | DatasetApi | GET, PATCH, DELETE |
| | DatasetUseCheckApi | GET |
| | DatasetQueryApi | GET |
| | DatasetIndexingEstimateApi | POST |
| | DatasetRelatedAppListApi | GET |
| | DatasetIndexingStatusApi | GET |
| | DatasetApiKeyApi | GET, POST |
| | DatasetApiDeleteApi | DELETE |
| | DatasetEnableApiApi | POST |
| | DatasetApiBaseUrlApi | GET |
| | DatasetRetrievalSettingApi | GET |
| | DatasetRetrievalSettingMockApi | GET |
| | DatasetErrorDocs | GET |
| | DatasetPermissionUserListApi | GET |
| | DatasetAutoDisableLogApi | GET |
| datasets_document.py | GetProcessRuleApi | GET |
| | DatasetDocumentListApi | GET, POST, DELETE |
| | DatasetInitApi | POST |
| | DocumentIndexingEstimateApi | GET |
| | DocumentBatchIndexingEstimateApi | GET |
| | DocumentBatchIndexingStatusApi | GET |
| | DocumentIndexingStatusApi | GET |
| | DocumentApi | GET, DELETE |
| | DocumentDownloadApi | GET |
| | DocumentBatchDownloadZipApi | POST |
| | DocumentProcessingApi | PATCH |
| | DocumentMetadataApi | PUT |
| | DocumentStatusApi | PATCH |
| | DocumentPauseApi | PATCH |
| | DocumentRecoverApi | PATCH |
| | DocumentRetryApi | POST |
| | DocumentRenameApi | POST |
| | WebsiteDocumentSyncApi | GET |
| | DocumentPipelineExecutionLogApi | GET |
| | DocumentGenerateSummaryApi | POST |
| | DocumentSummaryStatusApi | GET |
| datasets_segments.py | DatasetDocumentSegmentListApi | GET, DELETE |
| | DatasetDocumentSegmentApi | PATCH |
| | DatasetDocumentSegmentAddApi | POST |
| | DatasetDocumentSegmentUpdateApi | PATCH, DELETE |
| | DatasetDocumentSegmentBatchImportApi | POST, GET |
| | ChildChunkAddApi | POST, GET, PATCH |
| | ChildChunkUpdateApi | DELETE, PATCH |
| datasource_auth.py | DatasourcePluginOAuthAuthorizationUrl | GET |
| | DatasourceOAuthCallback | GET |
| | DatasourceAuth | POST, GET |
| | DatasourceAuthDeleteApi | POST |
| | DatasourceAuthUpdateApi | POST |
| | DatasourceAuthListApi | GET |
| | DatasourceHardCodeAuthListApi | GET |
| | DatasourceAuthOauthCustomClient | POST, DELETE |
| | DatasourceAuthDefaultApi | POST |
| | DatasourceUpdateProviderNameApi | POST |
| external.py | ExternalApiTemplateListApi | GET, POST |
| | ExternalApiTemplateApi | GET, PATCH, DELETE |
| | ExternalApiUseCheckApi | GET |
| | ExternalDatasetCreateApi | POST |
| | ExternalKnowledgeHitTestingApi | POST |
| | BedrockRetrievalApi | POST |
| hit_testing.py | HitTestingApi | POST |
| metadata.py | DatasetMetadataCreateApi | POST, GET |
| | DatasetMetadataApi | PATCH, DELETE |
| | DatasetMetadataBuiltInFieldApi | GET |
| | DatasetMetadataBuiltInFieldActionApi | POST |
| | DocumentMetadataEditApi | POST |
| website.py | WebsiteCrawlApi | POST |
| | WebsiteCrawlStatusApi | GET |

### 1.5 controllers/console/workspace/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| account.py | AccountInitApi | POST |
| | AccountProfileApi | GET |
| | AccountNameApi | POST |
| | AccountAvatarApi | GET, POST |
| | AccountInterfaceLanguageApi | POST |
| | AccountInterfaceThemeApi | POST |
| | AccountTimezoneApi | POST |
| | AccountPasswordApi | POST |
| | AccountIntegrateApi | GET |
| | AccountDeleteVerifyApi | GET |
| | AccountDeleteApi | POST |
| | ChangeEmailSendEmailApi | POST |
| | ChangeEmailCheckApi | POST |
| | ChangeEmailResetApi | POST |
| endpoint.py | EndpointCollectionApi | POST |
| | EndpointListApi | GET |
| | EndpointItemApi | DELETE, PATCH |
| | EndpointEnableApi | POST |
| | EndpointDisableApi | POST |
| members.py | MemberListApi | GET |
| | MemberInviteEmailApi | POST |
| | MemberCancelInviteApi | DELETE |
| | MemberUpdateRoleApi | PUT |
| | DatasetOperatorMemberListApi | GET |
| | SendOwnerTransferEmailApi | POST |
| | OwnerTransferCheckApi | POST |
| | OwnerTransfer | POST |
| model_providers.py | ModelProviderListApi | GET |
| | ModelProviderCredentialApi | GET, POST, PUT, DELETE |
| | ModelProviderCredentialSwitchApi | POST |
| | ModelProviderValidateApi | POST |
| | ModelProviderIconApi | GET |
| | PreferredProviderTypeUpdateApi | POST |
| models.py | DefaultModelApi | GET, POST |
| | ModelProviderModelApi | GET, POST, DELETE |
| | ModelProviderModelCredentialApi | GET, POST, PUT, DELETE |
| | ModelProviderModelCredentialSwitchApi | POST |
| | ModelProviderModelEnableApi | PATCH |
| | ModelProviderModelDisableApi | PATCH |
| | ModelProviderModelValidateApi | POST |
| | ModelProviderModelParameterRuleApi | GET |
| | ModelProviderAvailableModelApi | GET |
| plugin.py | PluginListApi | GET |
| | PluginUploadFromPkgApi | POST |
| | PluginInstallFromMarketplaceApi | POST |
| | PluginUninstallApi | POST |
| | PluginChangePermissionApi | POST |
| | PluginFetchPermissionApi | GET |
| | (+ 20 更多插件管理路由) | |
| rbac.py | RBACWorkspaceCatalogApi | GET |
| | RBACRolesApi | GET, POST |
| | RBACRoleItemApi | GET, PUT, DELETE |
| | RBACAccessPoliciesApi | GET, POST |
| | RBACAccessPolicyItemApi | GET, PUT, DELETE |
| | RBACMyPermissionsApi | GET |
| | (+ 20 更多 RBAC 路由) | |
| tool_providers.py | ToolProviderListApi | GET |
| | ToolBuiltinProviderListToolsApi | GET |
| | ToolApiProviderAddApi | POST |
| | ToolMCPListAllApi | GET |
| | ToolProviderMCPApi | POST, PUT, DELETE |
| | (+ 25 更多工具管理路由) | |
| trigger_providers.py | TriggerProviderListApi | GET |
| | TriggerSubscriptionListApi | GET |
| | TriggerSubscriptionBuilderCreateApi | POST |
| | TriggerSubscriptionBuilderBuildApi | POST |
| | TriggerSubscriptionDeleteApi | POST |
| | (+ 10 更多触发器路由) | |
| workspace.py | TenantListApi | GET |
| | WorkspaceListApi | GET |
| | TenantApi | POST |
| | SwitchWorkspaceApi | POST |

### 1.6 controllers/console/ (根级文件)

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| apikey.py | AppApiKeyListResource | GET, POST |
| | AppApiKeyResource | DELETE |
| | DatasetApiKeyListResource | GET, POST |
| | DatasetApiKeyResource | DELETE |
| extension.py | CodeBasedExtensionAPI | GET |
| | APIBasedExtensionAPI | GET, POST |
| | APIBasedExtensionDetailAPI | GET, POST, DELETE |
| feature.py | FeatureApi | GET |
| | SystemFeatureApi | GET |
| files.py | FileApi | GET, POST |
| | FilePreviewApi | GET |
| notification.py | NotificationApi | GET |
| | NotificationDismissApi | POST |

### 1.7 controllers/service_api/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| app/completion.py | CompletionApi | POST |
| | CompletionStopApi | POST |
| | ChatApi | POST |
| | ChatStopApi | POST |
| app/conversation.py | ConversationApi | GET |
| | ConversationDetailApi | DELETE |
| | ConversationRenameApi | POST |
| | ConversationVariablesApi | GET |
| app/message.py | MessageListApi | GET |
| | MessageFeedbackApi | POST |
| | MessageSuggestedApi | GET |
| app/file.py | FileApi | POST |
| app/audio.py | AudioApi | POST |
| | TextApi | POST |
| dataset/dataset.py | DatasetListApi | GET, POST |
| | DatasetApi | GET, PATCH, DELETE |
| dataset/document.py | DocumentAddByTextApi | POST |
| | DocumentAddByFileApi | POST |
| | DocumentListApi | GET |
| | DocumentApi | GET, PATCH, DELETE |
| dataset/segment.py | SegmentApi | POST, GET |
| | DatasetSegmentApi | DELETE, POST, GET |
| | ChildChunkApi | POST, GET |

### 1.8 controllers/web/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| app.py | AppParameterApi | GET |
| | AppMeta | GET |
| | AppAccessMode | GET |
| audio.py | AudioApi | POST |
| | TextApi | POST |
| completion.py | CompletionApi / ChatApi | POST |
| | CompletionStopApi / ChatStopApi | POST |
| conversation.py | ConversationListApi | GET |
| | ConversationApi | DELETE |
| | ConversationRenameApi | POST |
| | ConversationPinApi / UnPinApi | PATCH |
| message.py | MessageListApi | GET |
| | MessageFeedbackApi | POST |
| | MessageSuggestedQuestionApi | GET |
| passport.py | PassportResource | GET |
| login.py | LoginApi | POST |
| | LogoutApi | POST |
| saved_message.py | SavedMessageListApi | GET, POST |
| | SavedMessageApi | DELETE |

### 1.9 controllers/openapi/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| account.py | AccountApi | GET |
| | AccountSessionsApi | GET |
| | AccountSessionByIdApi | DELETE |
| app_dsl.py | AppDslImportApi | POST |
| | AppDslExportApi | GET |
| app_run.py | AppRunApi | POST |
| | AppRunTaskStopApi | POST |
| apps.py | AppDescribeApi | GET |
| | AppListApi | GET |
| files.py | AppFileUploadApi | POST |
| oauth_device.py | OAuthDeviceCodeApi | POST |
| | OAuthDeviceTokenApi | POST |
| | DeviceApproveApi / DeviceDenyApi | POST |
| workspaces.py | WorkspacesApi | GET |
| | WorkspaceMembersApi | GET, POST |
| | WorkspaceMemberApi | DELETE, PATCH |

### 1.10 controllers/inner_api/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| mail.py | BaseMail / EnterpriseMail / BillingMail | POST |
| plugin/plugin.py | PluginInvokeLLMApi | POST |
| | PluginInvokeToolApi | POST |
| | PluginInvokeTextEmbeddingApi | POST |
| | (+ 12 更多插件调用路由) | |
| knowledge/retrieval.py | InnerKnowledgeRetrieveApi | POST |
| app/dsl.py | EnterpriseAppDSLImport | POST |
| | EnterpriseAppDSLExport | GET |

### 1.11 controllers/mcp/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| mcp.py | MCPAppApi | POST |

### 1.12 controllers/trigger/

| 文件 | 函数 | 说明 |
|------|------|------|
| trigger.py | trigger_endpoint() | 触发器调度入口 |
| webhook.py | handle_webhook() | Webhook 处理 |
| | handle_webhook_debug() | Webhook 调试 |

### 1.13 controllers/files/

| 文件 | 类 | HTTP 方法 |
|------|-----|-----------|
| image_preview.py | ImagePreviewApi | GET |
| | FilePreviewApi | GET |
| | WorkspaceWebappLogoApi | GET |
| tool_files.py | ToolFileApi | GET |
| upload.py | PluginUploadFileApi | POST |

---

## 2. services/ — 业务编排服务层

### 2.1 核心服务文件

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| account_service.py | AccountService | authenticate, create_account, login, logout, refresh_token, update_account, delete_account, send_reset_password_email |
| | TenantService | create_tenant, get_tenant_members, switch_tenant, remove_member_from_tenant, update_member_role |
| | RegisterService | setup, register, invite_new_member |
| app_service.py | AppService | create_app, get_app, update_app, delete_app, get_paginate_apps, star_app |
| app_generate_service.py | AppGenerateService | generate, generate_single_iteration, generate_single_loop |
| app_dsl_service.py | AppDslService | import_app, confirm_import, export_dsl, check_dependencies |
| dataset_service.py | DatasetService | create_empty_dataset, get_dataset, update_dataset, delete_dataset |
| | DocumentService | get_document, save_document_with_dataset_id, delete_document, pause_document, retry_document |
| | SegmentService | create_segment, update_segment, delete_segment, create_child_chunk |
| conversation_service.py | ConversationService | pagination_by_last_id, rename, auto_generate_name, delete |
| message_service.py | MessageService | pagination_by_first_id, pagination_by_last_id, create_feedback, get_suggested_questions_after_answer |
| model_provider_service.py | ModelProviderService | get_provider_list, create_provider_credential, validate_provider_credentials, get_models_by_model_type, update_default_model_of_model_type |
| billing_service.py | BillingService | get_info, get_subscription, quota_reserve, quota_commit, quota_release |
| file_service.py | FileService | upload_file, get_file_preview, delete_file |
| annotation_service.py | AppAnnotationService | enable_app_annotation, insert_app_annotation_directly, batch_import_app_annotations |
| hit_testing_service.py | HitTestingService | retrieve, external_retrieve |
| knowledge_service.py | ExternalDatasetTestService | knowledge_retrieval |
| tag_service.py | TagService | get_tags, save_tags, delete_tag |
| vector_service.py | VectorService | create_segments_vector, update_segment_vector |
| workspace_service.py | WorkspaceService | get_tenant_info |
| feature_service.py | FeatureService | get_features, get_system_features |
| ops_service.py | OpsService | get_tracing_app_config, create_tracing_app_config |
| quota_service.py | QuotaService | consume, reserve, check, release |
| webapp_auth_service.py | WebAppAuthService | authenticate, login |

### 2.2 services/plugin/

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| endpoint_service.py | EndpointService | create_endpoint, list_endpoints, update_endpoint, delete_endpoint |
| plugin_permission_service.py | PluginPermissionService | get_permission, change_permission |
| plugin_auto_upgrade_service.py | PluginAutoUpgradeService | get_strategy, change_strategy |
| dependencies_analysis.py | DependenciesAnalysisService | analyze_tool_dependency, get_leaked_dependencies |

### 2.3 services/tools/

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| api_tools_manage_service.py | ApiToolManageService | create_api_tool_provider, update_api_tool_provider, delete_api_tool_provider, list_api_tools |
| builtin_tools_manage_service.py | BuiltinToolManageService | add_builtin_tool_provider, update_builtin_tool_provider, delete_builtin_tool_provider, list_builtin_tools |
| mcp_tools_manage_service.py | MCPToolManageService | create_provider, update_provider, delete_provider, list_providers, list_provider_tools |
| tools_manage_service.py | ToolCommonService | list_tool_providers |

### 2.4 services/trigger/

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| trigger_provider_service.py | TriggerProviderService | list_trigger_providers, add_trigger_subscription, delete_trigger_provider |
| schedule_service.py | ScheduleService | create_schedule, update_schedule, delete_schedule |
| webhook_service.py | WebhookService | extract_and_validate_webhook_data, trigger_workflow_execution |
| trigger_subscription_builder_service.py | TriggerSubscriptionBuilderService | create_trigger_subscription_builder, verify_trigger_subscription_builder |

### 2.5 services/retention/

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| conversation/messages_clean_service.py | MessagesCleanService | run |
| conversation/message_export_service.py | AppMessageExportService | run, iter_records |
| workflow_run/archive_paid_plan_workflow_run.py | WorkflowRunArchiver | run |
| workflow_run/clear_free_plan_expired_workflow_run_logs.py | WorkflowRunCleanup | run |

### 2.6 services/data_migration/

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| export_service.py | MigrationExportService | export |
| import_service.py | MigrationImportService | import_package |
| package_service.py | MigrationPackageService | load_package, save_package |

---

## 3. core/ — 领域逻辑内核

### 3.1 core/app/ — 应用运行时

| 文件/目录 | 类 | 关键方法 |
|-----------|-----|----------|
| apps/base_app_generator.py | BaseAppGenerator | convert_to_event_stream |
| apps/base_app_runner.py | AppRunner | recalc_llm_max_tokens, organize_prompt_messages, moderation_for_inputs, query_app_annotations_to_reply |
| apps/base_app_queue_manager.py | AppQueueManager | listen, publish, publish_error, stop_listen, set_stop_flag |
| apps/message_based_app_generator.py | MessageBasedAppGenerator | get_response_topic, retrieve_events |
| task_pipeline/easy_ui_based_generate_task_pipeline.py | EasyUIBasedGenerateTaskPipeline | process |
| task_pipeline/message_cycle_manager.py | MessageCycleManager | generate_conversation_name, handle_annotation_reply, handle_retriever_resources |
| features/annotation_reply/ | AnnotationReplyFeature | query |
| features/rate_limiting/ | RateLimit | enter, exit, generate |
| workflow/file_runtime.py | DifyWorkflowFileRuntime | multimodal_send_format, load_file_bytes, resolve_file_url |
| llm/model_access.py | DifyModelFactory | init_model_instance |
| layers/suspend_layer.py | SuspendLayer | on_graph_start, on_event, on_graph_end, is_paused |
| layers/pause_state_persist_layer.py | PauseStatePersistenceLayer | on_graph_start, on_event, on_graph_end |

### 3.2 core/rag/ — RAG 管线

| 文件/目录 | 类 | 关键方法 |
|-----------|-----|----------|
| datasource/retrieval_service.py | RetrievalService | retrieve, external_retrieve, keyword_search, embedding_search, full_text_index_search |
| datasource/vdb/vector_factory.py | Vector | create, add_texts, search_by_vector, search_by_full_text, delete |
| datasource/keyword/keyword_factory.py | Keyword | create, add_texts, search, delete |
| embedding/cached_embedding.py | CacheEmbedding | embed_documents, embed_query |
| extractor/extract_processor.py | ExtractProcessor | load_from_upload_file, load_from_url, extract |
| index_processor/index_processor.py | IndexProcessor | format_preview, index_and_clean |
| retrieval/dataset_retrieval.py | DatasetRetrieval | knowledge_retrieval, retrieve, single_retrieve, multiple_retrieve |
| rerank/rerank_model.py | RerankModelRunner | run, fetch_text_rerank |
| splitter/fixed_text_splitter.py | FixedRecursiveCharacterTextSplitter | split_text, recursive_split_text |
| cleaner/clean_processor.py | CleanProcessor | clean, filter_string |
| docstore/dataset_docstore.py | DatasetDocumentStore | add_documents, get_document, delete_document |
| summary_index/summary_index.py | SummaryIndex | generate_and_vectorize_summary |

### 3.3 core/plugin/ — 插件运行时

| 文件/目录 | 类 | 关键方法 |
|-----------|-----|----------|
| plugin_service.py | PluginService | list, fetch_plugin_model_providers, get_debugging_key |
| backwards_invocation/model.py | PluginModelBackwardsInvocation | invoke_llm, invoke_text_embedding, invoke_rerank, invoke_tts |
| backwards_invocation/tool.py | PluginToolBackwardsInvocation | invoke_tool |
| backwards_invocation/app.py | PluginAppBackwardsInvocation | invoke_app, invoke_chat_app, invoke_workflow_app |
| impl/model.py | PluginModelClient | fetch_model_providers, validate_provider_credentials, invoke_llm |
| impl/tool.py | PluginToolManager | fetch_tool_providers, invoke, validate_provider_credentials |
| impl/trigger.py | PluginTriggerClient | fetch_trigger_providers, subscribe, unsubscribe, refresh |
| impl/datasource.py | PluginDatasourceManager | fetch_datasource_providers, validate_provider_credentials |

### 3.4 core/tools/ — 工具系统

| 文件/目录 | 类 | 关键方法 |
|-----------|-----|----------|
| tool_manager.py | ToolManager | get_tool_runtime, get_agent_tool_runtime, list_builtin_providers, list_plugin_providers |
| tool_engine.py | ToolEngine | agent_invoke, generic_invoke |
| __base/tool.py | Tool (ABC) | invoke, fork_tool_runtime, get_runtime_parameters |
| custom_tool/tool.py | ApiTool | validate_credentials, assembling_request, do_http_request |
| mcp_tool/tool.py | MCPTool | invoke_remote_mcp_tool |
| tool_file_manager.py | ToolFileManager | sign_file, create_file_by_raw, create_file_by_url |

### 3.5 core/mcp/ — MCP 协议核心

| 文件/目录 | 类 | 关键方法 |
|-----------|-----|----------|
| mcp_client.py | MCPClient | connect_server, list_tools, invoke_tool, cleanup |
| auth_client.py | MCPClientWithAuthRetry | list_tools, invoke_tool |
| session/client_session.py | ClientSession | initialize, call_tool, list_tools, list_resources |
| client/sse_client.py | SSETransport | connect, sse_reader, post_writer |
| client/streamable_client.py | StreamableHTTPTransport | handle_get_stream, post_writer |

### 3.6 core/workflow/ — 工作流（保留部分）

| 文件/目录 | 类 | 关键方法 |
|-----------|-----|----------|
| nodes/knowledge_retrieval/ | KnowledgeRetrievalNode | version |
| nodes/knowledge_index/ | KnowledgeIndexNode | version |
| nodes/human_input/ | DifyHITLCallback, SessionBinding | issue_session_id_for_form |
| system_variables.py | SystemVariableKey (StrEnum) | — |

### 3.7 core/prompt/ — Prompt 模板

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| advanced_prompt_transform.py | AdvancedPromptTransform | get_prompt |
| simple_prompt_transform.py | SimplePromptTransform | get_prompt, get_prompt_template |
| agent_history_prompt_transform.py | AgentHistoryPromptTransform | get_prompt |

### 3.8 core/memory/ — 上下文记忆

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| token_buffer_memory.py | TokenBufferMemory | (token-based memory window) |

### 3.9 core/moderation/ — 内容审核

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| base.py | Moderation | moderation_for_inputs, moderation_for_outputs |
| factory.py | ModerationFactory | validate_config, create |
| input_moderation.py | InputModeration | check |
| output_moderation.py | OutputModeration | should_direct_output, get_final_output |

### 3.10 core/llm_generator/ — LLM 调用封装

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| llm_generator.py | LLMGenerator | generate_conversation_name, generate_suggested_questions_after_answer, generate_qa_document, generate_structured_output |

### 3.11 core/trigger/ — 触发器核心

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| trigger_manager.py | TriggerManager | (fail-fast stub) |
| provider.py | PluginTriggerProviderController | — |

### 3.12 core/rbac/ — 权限控制

| 文件 | 类 | 说明 |
|------|-----|------|
| entities.py | RBACResourceScope, RBACPermission | 权限枚举和实体 |

### 3.13 core/ops/ — 可观测性

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| ops_trace_manager.py | OpsTraceManager | encrypt_tracing_config, get_ops_trace_instance |
| | TraceTask | execute, conversation_trace, workflow_trace |

### 3.14 core/datasource/ — 数据源

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| datasource_manager.py | DatasourceManager | get_datasource_plugin_provider, get_datasource_runtime, stream_online_results |
| datasource_file_manager.py | DatasourceFileManager | sign_file, create_file_by_raw, get_file_binary |

### 3.15 core/helper/ — 工具辅助

| 文件 | 类 | 关键方法 |
|------|-----|----------|
| ssrf_proxy.py | SSRFProxy | get, post, put, delete |
| code_executor/code_executor.py | CodeExecutor | execute_code, execute_workflow_code_template |
| provider_encryption.py | ProviderConfigEncrypter | encrypt, decrypt, mask_credentials |

---

## 4. models/ — ORM 数据模型

### 4.1 核心模型文件

| 文件 | 模型类 | 关键字段 |
|------|--------|----------|
| account.py | Account | id, name, email, password, status, last_login_at |
| | Tenant | id, name, plan, status, encrypt_public_key |
| | TenantAccountJoin | tenant_id, account_id, role |
| | TenantPluginPermission | tenant_id, install_permission |
| model.py | App | id, tenant_id, name, mode, workflow_id, status |
| | Conversation | id, app_id, mode, name, status, from_account_id |
| | Message | id, conversation_id, query, answer, tokens, status |
| | MessageFeedback | id, message_id, rating |
| | MessageAnnotation | id, app_id, question, content |
| | EndUser | id, tenant_id, app_id, type, external_user_id |
| | Site | id, app_id, title, status |
| | ApiToken | id, app_id, tenant_id, token |
| | UploadFile | id, tenant_id, key, name, size, mime_type |
| | Tag / TagBinding | 标签与绑定 |
| dataset.py | Dataset | id, tenant_id, name, indexing_technique, embedding_model |
| | Document | id, dataset_id, name, indexing_status, word_count |
| | DocumentSegment | id, document_id, content, index_node_id, status |
| | ChildChunk | id, segment_id, content, index_node_id |
| | DatasetPermission | id, dataset_id, account_id |
| | Pipeline | id, tenant_id, name, workflow_id |
| workflow.py | Workflow | id, tenant_id, app_id, type, graph, features |
| | WorkflowRun | id, workflow_id, status, inputs, outputs, total_tokens |
| | WorkflowNodeExecutionModel | id, workflow_run_id, node_id, node_type, status |
| | ConversationVariable | (会话变量) |
| provider.py | Provider | id, tenant_id, provider_name, provider_type |
| | ProviderModel | id, provider_name, model_name, model_type |
| | ProviderCredential | (凭据存储) |
| | LoadBalancingModelConfig | (负载均衡) |
| tools.py | BuiltinToolProvider | id, tenant_id, provider, encrypted_credentials |
| | ApiToolProvider | id, tenant_id, name, schema |
| | MCPToolProvider | (MCP 工具) |
| agent.py | Agent | tenant_id, name, agent_kind, scope, status |
| | AgentConfigSnapshot | (配置快照) |
| trigger.py | TriggerSubscription | (触发器订阅) |
| | WorkflowWebhookTrigger | (Webhook 触发器) |
| | WorkflowSchedulePlan | (定时计划) |

---

## 5. tasks/ — Celery 异步任务

### 5.1 知识库/索引任务

| 文件 | 任务函数 | 说明 |
|------|----------|------|
| document_indexing_task.py | document_indexing_task | 文档索引主任务 |
| document_indexing_update_task.py | document_indexing_update_task | 更新文档索引 |
| batch_create_segment_to_index_task.py | batch_create_segment_to_index_task | 批量创建片段索引 |
| create_segment_to_index_task.py | create_segment_to_index_task | 创建单片段索引 |
| delete_segment_from_index_task.py | delete_segment_from_index_task | 删除片段索引 |
| clean_dataset_task.py | clean_dataset_task | 清理数据集 |
| clean_document_task.py | clean_document_task | 清理文档 |
| remove_document_from_index_task.py | remove_document_from_index_task | 移除文档索引 |
| generate_summary_index_task.py | generate_summary_index_task | 生成摘要索引 |

### 5.2 标注任务 (annotation/)

| 文件 | 任务函数 | 说明 |
|------|----------|------|
| add_annotation_to_index_task.py | add_annotation_to_index_task | 添加标注索引 |
| batch_import_annotations_task.py | batch_import_annotations_task | 批量导入标注 |
| enable_annotation_reply_task.py | enable_annotation_reply_task | 启用标注回复 |
| disable_annotation_reply_task.py | disable_annotation_reply_task | 禁用标注回复 |

### 5.3 账户/应用任务

| 文件 | 任务函数 | 说明 |
|------|----------|------|
| delete_account_task.py | delete_account_task | 删除账号 |
| remove_app_and_related_data_task.py | remove_app_and_related_data_task | 删除应用及关联数据 |
| delete_conversation_task.py | delete_conversation_related_data | 删除会话数据 |

### 5.4 邮件任务

| 文件 | 任务函数 | 说明 |
|------|----------|------|
| mail_reset_password_task.py | send_reset_password_mail_task | 重置密码邮件 |
| mail_invite_member_task.py | send_invite_member_mail_task | 邀请成员邮件 |
| mail_register_task.py | send_email_register_mail_task | 注册验证邮件 |
| mail_email_code_login.py | send_email_code_login_mail_task | 验证码登录邮件 |

### 5.5 触发器/插件任务

| 文件 | 任务函数 | 说明 |
|------|----------|------|
| trigger_processing_tasks.py | dispatch_triggered_workflows_async | 异步分发触发工作流 |
| trigger_subscription_refresh_tasks.py | trigger_subscription_refresh | 刷新触发器订阅 |
| install_default_plugins_task.py | install_default_plugins_task | 安装默认插件 |

---

## 6. 其他目录

### 6.1 commands/ — Flask CLI

| 文件 | 命令 | 说明 |
|------|------|------|
| account.py | reset-password, create-tenant | 账号管理 |
| plugin.py | setup-system-tool-oauth-client, migrate-data-for-plugin | 插件设置 |
| rbac.py | migrate-member-roles-to-rbac | RBAC 迁移 |
| system.py | upgrade-db, convert-to-agent-apps | 系统维护 |
| vector.py | vdb-migrate | 向量库迁移 |
| storage.py | migrate-oss, clear-orphaned-file-records | 存储管理 |

### 6.2 schedule/ — Celery Beat 定时

| 文件 | 任务函数 | 说明 |
|------|----------|------|
| clean_embedding_cache_task.py | clean_embedding_cache_task | 清理嵌入缓存 |
| clean_unused_datasets_task.py | clean_unused_datasets_task | 清理未使用数据集 |
| clean_workflow_runs_task.py | clean_workflow_runs_task | 清理工作流运行记录 |
| queue_monitor_task.py | queue_monitor_task | 队列监控 |
| trigger_provider_refresh_task.py | trigger_provider_refresh | 触发器刷新 |
| workflow_schedule_task.py | poll_workflow_schedules | 轮询到期计划任务 |
| check_upgradable_plugin_task.py | check_upgradable_plugin_task | 检查可升级插件 |

### 6.3 configs/ — 配置体系

| 目录 | 关键配置类 |
|------|-----------|
| feature/ | SecurityConfig, AppExecutionConfig, PluginConfig, MarketplaceConfig, FileUploadConfig, BillingConfig, AuthConfig, DataSetConfig, WorkflowConfig |
| middleware/ | DatabaseConfig, CeleryConfig, RedisConfig, StorageConfig, VectorStoreConfig |
| middleware/vdb/ | 28 种向量库配置（Milvus, Qdrant, PGVector, Elasticsearch, ...） |
| middleware/storage/ | 12 种存储后端配置（S3, Aliyun OSS, Azure, GCS, ...） |
| deploy/ | DeploymentConfig |
| observability/ | OTelConfig |

### 6.4 extensions/ — Flask 扩展

| 模块 | 说明 |
|------|------|
| ext_database | 数据库初始化 |
| ext_redis | Redis 连接 |
| ext_celery | Celery 初始化 |
| ext_storage | 文件存储（12 种后端） |
| ext_otel | OpenTelemetry |
| ext_mail | 邮件发送 |
| ext_login | 登录管理 |
| ext_logstore | 日志存储（阿里云 SLS / PG） |
| ext_blueprints | Blueprint 注册 |
| ext_migrate | 数据库迁移 |

---

## 统计概要

| 目录 | 文件数 | 类/资源数 | 说明 |
|------|--------|-----------|------|
| controllers/ | ~80 | ~280 Resource | HTTP 路由 |
| services/ | ~100 | ~60 Service | 业务编排 |
| core/ | ~200 | ~150 Class | 领域内核 |
| models/ | ~20 | ~80 Model | ORM 定义 |
| tasks/ | ~45 | ~45 Task | 异步任务 |
| commands/ | ~8 | ~20 Command | CLI 命令 |
| schedule/ | ~12 | ~12 Job | 定时任务 |
| configs/ | ~50 | ~80 Config | 配置类 |
| extensions/ | ~30 | ~30 Ext | Flask 扩展 |
