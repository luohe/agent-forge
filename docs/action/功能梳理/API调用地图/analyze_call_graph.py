"""
AST-based static call graph analyzer for the Dify API codebase.
Extracts class.method → class.method call relationships.
Outputs JSON for visualization.
"""

import ast
import json
import os
import sys
from collections import defaultdict
from pathlib import Path


class CallGraphExtractor(ast.NodeVisitor):
    """Extract method-level call relationships from Python source files."""

    def __init__(self, module_path: str, base_dir: str):
        self.module_path = module_path  # e.g. "services/app_service.py"
        self.base_dir = base_dir
        self.current_class = None
        self.current_method = None
        # {caller_fqn: set(callee_fqn)}
        self.calls = defaultdict(set)
        # {fqn: {"file": ..., "line": ..., "layer": ...}}
        self.nodes = {}
        # Track imports: {alias: full_module_path}
        self.imports = {}
        # Track from-imports: {name: (module, name)}
        self.from_imports = {}
        # Track class-level attribute assignments for type inference
        self.class_attrs = {}

    def _layer_from_path(self, path: str) -> str:
        """Determine architecture layer from file path."""
        if path.startswith("controllers/"):
            return "controller"
        elif path.startswith("services/"):
            return "service"
        elif path.startswith("core/"):
            return "core"
        elif path.startswith("models/"):
            return "model"
        elif path.startswith("tasks/"):
            return "task"
        elif path.startswith("extensions/"):
            return "infra"
        else:
            return "other"

    def _fqn(self, class_name: str, method_name: str) -> str:
        """Build fully qualified name."""
        if class_name:
            return f"{class_name}.{method_name}"
        return method_name

    def _register_node(self, fqn: str, line: int):
        """Register a node (class.method) with metadata."""
        if fqn not in self.nodes:
            self.nodes[fqn] = {
                "file": self.module_path,
                "line": line,
                "layer": self._layer_from_path(self.module_path),
            }

    def visit_Import(self, node):
        for alias in node.names:
            name = alias.asname or alias.name
            self.imports[name] = alias.name
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        module = node.module or ""
        for alias in node.names:
            name = alias.asname or alias.name
            self.from_imports[name] = (module, alias.name)
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        prev_class = self.current_class
        self.current_class = node.name
        self.generic_visit(node)
        self.current_class = prev_class

    def visit_FunctionDef(self, node):
        if self.current_class:
            fqn = self._fqn(self.current_class, node.name)
            self._register_node(fqn, node.lineno)
            prev_method = self.current_method
            self.current_method = fqn
            self.generic_visit(node)
            self.current_method = prev_method
        else:
            # Top-level function
            fqn = node.name
            self._register_node(fqn, node.lineno)
            prev_method = self.current_method
            self.current_method = fqn
            self.generic_visit(node)
            self.current_method = prev_method

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        if not self.current_method:
            self.generic_visit(node)
            return

        callee = self._resolve_call(node)
        if callee:
            self.calls[self.current_method].add(callee)

        self.generic_visit(node)

    def _resolve_call(self, node) -> str | None:
        """Try to resolve a call node to a class.method string."""
        func = node.func

        # obj.method() pattern
        if isinstance(func, ast.Attribute):
            method_name = func.attr
            # self.xxx() → CurrentClass.xxx
            if isinstance(func.value, ast.Name) and func.value.id == "self":
                return self._fqn(self.current_class, method_name)
            # SomeClass.method() or instance.method()
            if isinstance(func.value, ast.Name):
                obj_name = func.value.id
                # Check if it's an imported class
                if obj_name in self.from_imports:
                    _, real_name = self.from_imports[obj_name]
                    return f"{real_name}.{method_name}"
                # Assume it's a class or instance
                return f"{obj_name}.{method_name}"
            return None

        # direct_function() or ClassName() pattern
        if isinstance(func, ast.Name):
            name = func.id
            if name in self.from_imports:
                _, real_name = self.from_imports[name]
                return real_name
            return name

        return None


def scan_directory(base_dir: str, target_dir: str) -> dict:
    """Scan all .py files and build the call graph."""
    all_calls = defaultdict(set)
    all_nodes = {}

    scan_path = os.path.join(base_dir, target_dir)

    for root, dirs, files in os.walk(scan_path):
        # Skip hidden dirs, __pycache__, .venv, tests
        dirs[:] = [
            d for d in dirs
            if not d.startswith(".") and d != "__pycache__" and d != ".venv" and d != "tests"
        ]

        for filename in files:
            if not filename.endswith(".py") or filename == "__init__.py":
                continue

            filepath = os.path.join(root, filename)
            rel_path = os.path.relpath(filepath, base_dir)

            try:
                source = Path(filepath).read_text(encoding="utf-8", errors="ignore")
                tree = ast.parse(source, filename=filepath)
            except (SyntaxError, UnicodeDecodeError):
                continue

            extractor = CallGraphExtractor(rel_path, base_dir)
            extractor.visit(tree)

            # Merge results
            for caller, callees in extractor.calls.items():
                all_calls[caller].update(callees)
            all_nodes.update(extractor.nodes)

    return {
        "nodes": all_nodes,
        "edges": {k: list(v) for k, v in all_calls.items()},
    }


def filter_cross_layer_calls(data: dict) -> dict:
    """Keep only calls that cross architectural layers (the interesting ones)."""
    nodes = data["nodes"]
    edges = data["edges"]

    filtered_edges = {}
    relevant_nodes = set()

    for caller, callees in edges.items():
        caller_layer = nodes.get(caller, {}).get("layer", "unknown")
        cross_calls = []
        for callee in callees:
            callee_layer = nodes.get(callee, {}).get("layer", "unknown")
            # Keep cross-layer calls or calls within core (interesting internal structure)
            if caller_layer != callee_layer or caller_layer == "core":
                cross_calls.append(callee)
                relevant_nodes.add(caller)
                relevant_nodes.add(callee)

        if cross_calls:
            filtered_edges[caller] = cross_calls

    filtered_nodes = {k: v for k, v in nodes.items() if k in relevant_nodes}

    return {"nodes": filtered_nodes, "edges": filtered_edges}


def extract_chain(data: dict, entry_points: list[str], max_depth: int = 6) -> dict:
    """Extract a call chain starting from specific entry points (BFS)."""
    nodes = data["nodes"]
    edges = data["edges"]

    visited = set()
    chain_nodes = {}
    chain_edges = {}
    queue = [(ep, 0) for ep in entry_points]

    while queue:
        current, depth = queue.pop(0)
        if current in visited or depth > max_depth:
            continue
        visited.add(current)

        if current in nodes:
            chain_nodes[current] = nodes[current]

        if current in edges:
            callees = edges[current]
            chain_edges[current] = callees
            for callee in callees:
                if callee not in visited:
                    queue.append((callee, depth + 1))
                    if callee in nodes:
                        chain_nodes[callee] = nodes[callee]

    return {"nodes": chain_nodes, "edges": chain_edges}


# Predefined business chains to trace — full coverage of all controller surfaces
BUSINESS_CHAINS = {
    # =========================================================================
    # 应用运行 (App Runtime)
    # =========================================================================
    "chat_completion": {
        "name": "Chat/Completion 对话生成",
        "entry_points": ["ChatMessageApi.post", "ChatApi.post", "CompletionMessageApi.post", "CompletionApi.post", "ChatMessageStopApi.post", "CompletionMessageStopApi.post", "ChatStopApi.post", "CompletionStopApi.post"],
    },
    "app_management": {
        "name": "应用 CRUD 管理",
        "entry_points": ["AppListApi.post", "AppListApi.get", "AppApi.put", "AppApi.delete", "AppCopyApi.post", "AppNameApi.post", "AppIconApi.post", "AppStarApi.post", "RecentAppListApi.get", "StarredAppListApi.get", "AppService.create_app", "AppService.delete_app"],
    },
    "app_dsl_import_export": {
        "name": "应用 DSL 导入导出",
        "entry_points": ["AppImportApi.post", "AppImportConfirmApi.post", "AppImportCheckDependenciesApi.post", "AppExportApi.get", "AppDslImportApi.post", "AppDslExportApi.get", "AppDslCheckDependenciesApi.post", "AppDslImportConfirmApi.post", "EnterpriseAppDSLImport.post", "EnterpriseAppDSLExport.get", "AppDslService.import_app", "AppDslService.export_dsl"],
    },
    "conversation_management": {
        "name": "对话/消息管理",
        "entry_points": ["ChatConversationApi.get", "ChatConversationDetailApi.get", "CompletionConversationApi.get", "CompletionConversationDetailApi.get", "ChatMessageListApi.get", "MessageApi.get", "MessageFeedbackApi.post", "MessageSuggestedQuestionApi.get", "ConversationService.pagination_by_last_id", "MessageService.pagination_by_last_id"],
    },
    "app_config": {
        "name": "应用模型/Prompt配置",
        "entry_points": ["ModelConfigResource.post", "AdvancedPromptTemplateList.get"],
    },
    "app_site": {
        "name": "应用站点管理",
        "entry_points": ["AppSite.post", "AppSiteStatus.post", "AppSiteAccessTokenReset.post", "AppApiStatus.post", "AppPublishToCreatorsPlatformApi.post"],
    },
    "app_statistic": {
        "name": "应用统计分析",
        "entry_points": ["DailyConversationStatistic.get", "DailyMessageStatistic.get", "DailyTerminalsStatistic.get", "DailyTokenCostStatistic.get", "AverageResponseTimeStatistic.get", "AverageSessionInteractionStatistic.get", "TokensPerSecondStatistic.get", "UserSatisfactionRateStatistic.get"],
    },
    "conversation_variables": {
        "name": "对话变量管理",
        "entry_points": ["ConversationVariablesApi.get", "ConversationVariablesApi.post", "ConversationVariableDetailApi.get"],
    },
    "audio_tts": {
        "name": "语音转文字/TTS",
        "entry_points": ["ChatMessageAudioApi.post", "ChatMessageTextApi.post", "TextModesApi.get", "AudioApi.post", "TextApi.post", "ChatAudioApi.post", "ChatTextApi.post"],
    },
    "saved_message": {
        "name": "收藏消息",
        "entry_points": ["SavedMessageListApi.get", "SavedMessageApi.post", "SavedMessageApi.delete"],
    },

    # =========================================================================
    # 知识库 (Knowledge/Dataset)
    # =========================================================================
    "knowledge_indexing": {
        "name": "知识库文档索引",
        "entry_points": ["DatasetDocumentListApi.post", "DatasetDocumentListApi.get", "DocumentIndexingStatusApi.get", "DocumentBatchIndexingStatusApi.get", "DocumentService.save_document_with_dataset_id"],
    },
    "knowledge_retrieval": {
        "name": "知识库检索",
        "entry_points": ["HitTestingApi.post", "InnerKnowledgeRetrieveApi.post", "HitTestingService.retrieve", "RetrievalService.retrieve"],
    },
    "dataset_management": {
        "name": "知识库 CRUD",
        "entry_points": ["DatasetListApi.post", "DatasetListApi.get", "DatasetApi.patch", "DatasetApi.delete", "DatasetQueryApi.get", "DatasetRelatedAppListApi.get", "DatasetRetrievalSettingApi.get", "DatasetIndexingEstimateApi.post", "DatasetPermissionUserListApi.get", "DatasetService.create_empty_dataset"],
    },
    "segment_management": {
        "name": "文档段落/子块管理",
        "entry_points": ["DatasetDocumentSegmentAddApi.post", "DatasetDocumentSegmentApi.patch", "DatasetDocumentSegmentListApi.get", "DatasetDocumentSegmentBatchImportApi.post", "ChildChunkAddApi.post", "ChildChunkUpdateApi.patch", "SegmentService.create_segment", "SegmentService.update_segment"],
    },
    "document_operations": {
        "name": "文档操作(暂停/恢复/重试/下载)",
        "entry_points": ["DocumentPauseApi.post", "DocumentRecoverApi.post", "DocumentRetryApi.post", "DocumentDownloadApi.get", "DocumentBatchDownloadZipApi.get", "DocumentRenameApi.post", "DocumentMetadataApi.get", "DocumentGenerateSummaryApi.post", "GetProcessRuleApi.get"],
    },
    "datasource_notion": {
        "name": "Notion 数据源同步",
        "entry_points": ["DataSourceNotionListApi.get", "DataSourceNotionPreviewApi.get", "DataSourceNotionIndexingEstimateApi.post", "DataSourceNotionDatasetSyncApi.get", "DataSourceNotionDocumentSyncApi.get", "DataSourceApi.post"],
    },
    "external_knowledge": {
        "name": "外部知识库(AWS Bedrock等)",
        "entry_points": ["ExternalDatasetCreateApi.post", "ExternalKnowledgeHitTestingApi.post", "BedrockRetrievalApi.post", "ExternalApiTemplateListApi.get", "ExternalApiTemplateApi.post", "ExternalApiUseCheckApi.get"],
    },
    "dataset_metadata": {
        "name": "知识库元数据管理",
        "entry_points": ["DatasetMetadataApi.get", "DatasetMetadataCreateApi.post", "DatasetMetadataBuiltInFieldApi.get", "DatasetMetadataBuiltInFieldActionApi.post", "DocumentMetadataEditApi.post"],
    },
    "website_crawl": {
        "name": "网站爬虫数据源",
        "entry_points": ["WebsiteCrawlApi.post", "WebsiteCrawlStatusApi.get", "WebsiteDocumentSyncApi.get"],
    },
    "datasource_auth": {
        "name": "数据源授权管理",
        "entry_points": ["DatasourceAuth.get", "DatasourceAuthListApi.get", "DatasourceAuthDefaultApi.post", "DatasourceAuthUpdateApi.put", "DatasourceAuthDeleteApi.delete", "DatasourceOAuthCallback.get", "DatasourcePluginOAuthAuthorizationUrl.get", "DatasourceAuthOauthCustomClient.post"],
    },

    # =========================================================================
    # 工具/MCP (Tools & MCP)
    # =========================================================================
    "tool_invocation": {
        "name": "工具调用执行",
        "entry_points": ["ToolEngine.agent_invoke", "ToolEngine.generic_invoke"],
    },
    "tool_provider_management": {
        "name": "工具供应商管理",
        "entry_points": ["ToolProviderListApi.get", "ToolApiProviderAddApi.post", "ToolApiProviderUpdateApi.post", "ToolApiProviderDeleteApi.post", "ToolApiProviderGetApi.get", "ToolApiListApi.get", "ToolApiProviderListToolsApi.get", "ToolApiProviderSchemaApi.post", "ToolApiProviderGetRemoteSchemaApi.get", "ToolApiProviderPreviousTestApi.post"],
    },
    "tool_builtin_provider": {
        "name": "内置工具供应商",
        "entry_points": ["ToolBuiltinListApi.get", "ToolBuiltinProviderAddApi.post", "ToolBuiltinProviderUpdateApi.post", "ToolBuiltinProviderDeleteApi.post", "ToolBuiltinProviderInfoApi.get", "ToolBuiltinProviderListToolsApi.get", "ToolBuiltinProviderCredentialsSchemaApi.get", "ToolBuiltinProviderGetCredentialsApi.get", "ToolBuiltinProviderSetDefaultApi.post", "ToolLabelsApi.get"],
    },
    "mcp_connection": {
        "name": "MCP 协议连接管理",
        "entry_points": ["ToolProviderMCPApi.post", "ToolMCPListAllApi.get", "ToolMCPDetailApi.get", "ToolMCPUpdateApi.post", "ToolMCPAuthApi.get", "ToolMCPCallbackApi.get"],
    },
    "tool_oauth": {
        "name": "工具 OAuth 授权",
        "entry_points": ["ToolOAuthCallback.get", "ToolOAuthCustomClient.post", "ToolPluginOAuthApi.get"],
    },
    "mcp_server_expose": {
        "name": "应用 MCP Server 暴露",
        "entry_points": ["AppMCPServerController.get", "AppMCPServerController.post", "AppMCPServerRefreshController.post", "MCPAppApi.get"],
    },

    # =========================================================================
    # 插件 (Plugins)
    # =========================================================================
    "plugin_install": {
        "name": "插件安装",
        "entry_points": ["PluginInstallFromMarketplaceApi.post", "PluginInstallFromGithubApi.post", "PluginInstallFromPkgApi.post", "PluginUploadFromPkgApi.post", "PluginUploadFromGithubApi.post", "PluginUploadFromBundleApi.post"],
    },
    "plugin_uninstall": {
        "name": "插件卸载",
        "entry_points": ["PluginUninstallApi.post"],
    },
    "plugin_upgrade": {
        "name": "插件升级",
        "entry_points": ["PluginUpgradeFromMarketplaceApi.post", "PluginUpgradeFromGithubApi.post", "PluginChangeAutoUpgradeApi.post", "PluginFetchAutoUpgradeApi.get", "PluginAutoUpgradeExcludePluginApi.post"],
    },
    "plugin_invocation": {
        "name": "插件后向调用 (LLM/Tool/App)",
        "entry_points": ["PluginInvokeLLMApi.post", "PluginInvokeLLMWithStructuredOutputApi.post", "PluginInvokeToolApi.post", "PluginInvokeAppApi.post", "PluginInvokeRerankApi.post", "PluginInvokeTextEmbeddingApi.post", "PluginInvokeSpeech2TextApi.post", "PluginInvokeTTSApi.post", "PluginInvokeModerationApi.post", "PluginInvokeSummaryApi.post", "PluginInvokeEncryptApi.post", "PluginInvokeParameterExtractorNodeApi.post", "PluginInvokeQuestionClassifierNodeApi.post"],
    },
    "plugin_management": {
        "name": "插件列表/Manifest/调试",
        "entry_points": ["PluginListApi.get", "PluginListInstallationsFromIdsApi.post", "PluginListLatestVersionsApi.post", "PluginFetchManifestApi.get", "PluginFetchMarketplacePkgApi.post", "PluginReadmeApi.get", "PluginDebuggingKeyApi.get", "PluginCategoryListApi.get", "PluginAssetApi.get", "PluginIconApi.get"],
    },
    "plugin_install_task": {
        "name": "插件安装任务管理",
        "entry_points": ["PluginFetchInstallTasksApi.get", "PluginFetchInstallTaskApi.get", "PluginDeleteInstallTaskApi.post", "PluginDeleteInstallTaskItemApi.post", "PluginDeleteAllInstallTaskItemsApi.post"],
    },
    "plugin_permission": {
        "name": "插件权限控制",
        "entry_points": ["PluginChangePermissionApi.post", "PluginFetchPermissionApi.get", "PluginFetchDynamicSelectOptionsApi.post", "PluginFetchDynamicSelectOptionsWithCredentialsApi.post"],
    },
    "endpoint_management": {
        "name": "插件 Endpoint 管理",
        "entry_points": ["EndpointListApi.get", "EndpointItemApi.get", "EndpointItemApi.post", "EndpointEnableApi.post", "EndpointDisableApi.post", "EndpointCollectionApi.get", "EndpointListForSinglePluginApi.get", "DeprecatedEndpointCreateApi.post", "DeprecatedEndpointUpdateApi.post", "DeprecatedEndpointDeleteApi.post"],
    },

    # =========================================================================
    # 模型 (Model Providers)
    # =========================================================================
    "model_provider_credential": {
        "name": "模型供应商凭证管理",
        "entry_points": ["ModelProviderCredentialApi.post", "ModelProviderCredentialApi.delete", "ModelProviderCredentialSwitchApi.post", "ModelProviderValidateApi.post", "ModelProviderListApi.get", "ModelProviderIconApi.get", "ModelProviderPaymentCheckoutUrlApi.get", "PreferredProviderTypeUpdateApi.post"],
    },
    "model_crud": {
        "name": "模型实例管理",
        "entry_points": ["ModelProviderModelApi.get", "ModelProviderModelCredentialApi.post", "ModelProviderModelCredentialSwitchApi.post", "ModelProviderModelDisableApi.post", "ModelProviderModelEnableApi.post", "ModelProviderModelValidateApi.post", "ModelProviderModelParameterRuleApi.get", "ModelProviderAvailableModelApi.get", "DefaultModelApi.get", "DefaultModelApi.post"],
    },
    "model_invocation": {
        "name": "LLM 模型调用",
        "entry_points": ["DifyModelFactory.init_model_instance", "LLMGenerator.generate_conversation_name", "LLMGenerator.generate_suggested_questions_after_answer"],
    },
    "load_balancing": {
        "name": "模型负载均衡",
        "entry_points": ["LoadBalancingCredentialsValidateApi.post", "LoadBalancingConfigCredentialsValidateApi.post"],
    },

    # =========================================================================
    # 账户/认证 (Auth & Account)
    # =========================================================================
    "auth_login": {
        "name": "用户认证登录",
        "entry_points": ["LoginApi.post", "EmailCodeLoginApi.post", "EmailCodeLoginSendEmailApi.post", "OAuthLogin.get", "OAuthCallback.get", "RefreshTokenApi.post", "LogoutApi.get", "AccountService.authenticate", "AccountService.login"],
    },
    "auth_register_activate": {
        "name": "注册/激活",
        "entry_points": ["EmailRegisterSendEmailApi.post", "EmailRegisterCheckApi.get", "EmailRegisterResetApi.post", "ActivateApi.post", "ActivateCheckApi.get"],
    },
    "auth_forgot_password": {
        "name": "忘记密码/重置",
        "entry_points": ["ForgotPasswordSendEmailApi.post", "ForgotPasswordCheckApi.post", "ForgotPasswordResetApi.post", "ResetPasswordSendEmailApi.post"],
    },
    "account_management": {
        "name": "账户管理",
        "entry_points": ["AccountProfileApi.get", "AccountNameApi.post", "AccountPasswordApi.post", "AccountAvatarApi.post", "AccountTimezoneApi.post", "AccountInterfaceLanguageApi.post", "AccountInterfaceThemeApi.post", "AccountInitApi.post", "AccountIntegrateApi.get", "AccountDeleteApi.post", "AccountDeleteVerifyApi.get", "AccountDeleteUpdateFeedbackApi.post", "ChangeEmailSendEmailApi.post", "ChangeEmailCheckApi.get", "ChangeEmailResetApi.post", "CheckEmailUnique.get"],
    },
    "oauth_server": {
        "name": "OAuth Server (作为授权方)",
        "entry_points": ["OAuthServerAppApi.get", "OAuthServerAppApi.post", "OAuthServerUserAuthorizeApi.get", "OAuthServerUserAuthorizeApi.post", "OAuthServerUserTokenApi.post", "OAuthServerUserAccountApi.get"],
    },
    "education": {
        "name": "教育优惠验证",
        "entry_points": ["EducationApi.get", "EducationApi.post", "EducationVerifyApi.post", "EducationAutoCompleteApi.get"],
    },

    # =========================================================================
    # 工作空间 (Workspace)
    # =========================================================================
    "workspace_management": {
        "name": "工作空间管理",
        "entry_points": ["TenantListApi.get", "TenantApi.get", "TenantApi.post", "SwitchWorkspaceApi.post", "WorkspaceInfoApi.get", "WorkspaceListApi.get", "CustomConfigWorkspaceApi.post", "WebappLogoWorkspaceApi.post", "WorkspacePermissionApi.get"],
    },
    "workspace_member": {
        "name": "工作空间成员管理",
        "entry_points": ["MemberListApi.get", "MemberInviteEmailApi.post", "MemberUpdateRoleApi.put", "MemberCancelInviteApi.delete", "DatasetOperatorMemberListApi.get", "TenantService.create_tenant_member"],
    },
    "workspace_owner_transfer": {
        "name": "Owner 转让",
        "entry_points": ["OwnerTransfer.post", "OwnerTransferCheckApi.get", "SendOwnerTransferEmailApi.post"],
    },
    "rbac_role": {
        "name": "RBAC 角色管理",
        "entry_points": ["RBACRolesApi.get", "RBACRolesApi.post", "RBACRoleItemApi.get", "RBACRoleItemApi.put", "RBACRoleItemApi.delete", "RBACRoleCopyApi.post", "RBACMemberRolesApi.get", "RBACMemberRolesApi.put", "ListMembersByRole.get", "RBACMyPermissionsApi.get"],
    },
    "rbac_access_policy": {
        "name": "RBAC 访问策略",
        "entry_points": ["RBACAccessPoliciesApi.get", "RBACAccessPoliciesApi.post", "RBACAccessPolicyItemApi.get", "RBACAccessPolicyItemApi.put", "RBACAccessPolicyItemApi.delete", "RBACAccessPolicyCopyApi.post", "RBACAccessPolicyBindingLockApi.post", "RBACAccessPolicyBindingUnlockApi.post"],
    },
    "rbac_resource_binding": {
        "name": "RBAC 资源绑定矩阵",
        "entry_points": ["RBACAppMatrixApi.get", "RBACAppMemberBindingsApi.get", "RBACAppMemberBindingsApi.post", "RBACAppRoleBindingsApi.get", "RBACAppRoleBindingsApi.post", "RBACAppUserAccessPoliciesApi.get", "RBACAppUserAccessPolicyAssignmentApi.post", "RBACAppWhitelistApi.get", "RBACAppCatalogApi.get", "RBACDatasetMatrixApi.get", "RBACDatasetMemberBindingsApi.get", "RBACDatasetMemberBindingsApi.post", "RBACDatasetRoleBindingsApi.get", "RBACDatasetRoleBindingsApi.post", "RBACDatasetUserAccessPoliciesApi.get", "RBACDatasetUserAccessPolicyAssignmentApi.post", "RBACDatasetWhitelistApi.get", "RBACDatasetCatalogApi.get"],
    },
    "rbac_workspace_binding": {
        "name": "RBAC 工作空间级绑定",
        "entry_points": ["RBACWorkspaceCatalogApi.get", "RBACWorkspaceAppBindingsApi.get", "RBACWorkspaceAppBindingsApi.post", "RBACWorkspaceAppMatrixApi.get", "RBACWorkspaceAppMemberBindingsApi.get", "RBACWorkspaceAppRoleBindingsApi.get", "RBACWorkspaceDatasetBindingsApi.get", "RBACWorkspaceDatasetBindingsApi.post", "RBACWorkspaceDatasetMatrixApi.get", "RBACWorkspaceDatasetMemberBindingsApi.get", "RBACWorkspaceDatasetRoleBindingsApi.get"],
    },

    # =========================================================================
    # 触发器 (Triggers)
    # =========================================================================
    "trigger_webhook": {
        "name": "Webhook 触发器",
        "entry_points": ["WebhookService.extract_and_validate_webhook_data", "WebhookService.trigger_workflow_execution"],
    },
    "trigger_subscription": {
        "name": "触发器订阅管理",
        "entry_points": ["TriggerSubscriptionBuilderCreateApi.post", "TriggerSubscriptionBuilderBuildApi.post", "TriggerSubscriptionBuilderGetApi.get", "TriggerSubscriptionBuilderUpdateApi.put", "TriggerSubscriptionBuilderVerifyApi.post", "TriggerSubscriptionBuilderLogsApi.get", "TriggerSubscriptionListApi.get", "TriggerSubscriptionUpdateApi.put", "TriggerSubscriptionDeleteApi.delete", "TriggerSubscriptionVerifyApi.post"],
    },
    "trigger_provider": {
        "name": "触发器供应商管理",
        "entry_points": ["TriggerProviderListApi.get", "TriggerProviderInfoApi.get", "TriggerProviderIconApi.get", "TriggerOAuthAuthorizeApi.get", "TriggerOAuthCallbackApi.get", "TriggerOAuthClientManageApi.get", "TriggerOAuthClientManageApi.post"],
    },
    "trigger_schedule": {
        "name": "定时触发",
        "entry_points": ["ScheduleService.create_schedule", "ScheduleService.update_schedule"],
    },

    # =========================================================================
    # 文件 (Files & Storage)
    # =========================================================================
    "file_upload": {
        "name": "文件上传处理",
        "entry_points": ["FileApi.post", "FilePreviewApi.get", "FileSupportTypeApi.get", "PluginUploadFileApi.post", "AppFileUploadApi.post", "FileService.upload_file"],
    },
    "remote_file": {
        "name": "远程文件上传",
        "entry_points": ["RemoteFileUpload.post", "GetRemoteFileInfo.get", "RemoteFileInfoApi.get", "RemoteFileUploadApi.post"],
    },
    "file_preview": {
        "name": "图片/文件预览",
        "entry_points": ["ImagePreviewApi.get", "FilePreviewApi.get", "WorkspaceWebappLogoApi.get", "ToolFileApi.get"],
    },

    # =========================================================================
    # 探索/商店 (Explore & Marketplace)
    # =========================================================================
    "explore_installed_app": {
        "name": "已安装应用管理",
        "entry_points": ["InstalledAppsListApi.get", "InstalledAppsListApi.post", "InstalledAppApi.delete", "InstalledAppApi.patch"],
    },
    "explore_recommended": {
        "name": "推荐应用/模板",
        "entry_points": ["RecommendedAppListApi.get", "RecommendedAppApi.get", "LearnDifyAppListApi.get"],
    },
    "explore_conversation": {
        "name": "探索应用对话",
        "entry_points": ["ConversationListApi.get", "ConversationApi.delete", "ConversationPinApi.patch", "ConversationUnPinApi.patch", "ConversationRenameApi.post", "MessageListApi.get", "MessageFeedbackApi.post", "MessageMoreLikeThisApi.get", "MessageSuggestedQuestionApi.get"],
    },
    "explore_trial": {
        "name": "Trial 试用应用",
        "entry_points": ["TrialChatApi.post", "TrialCompletionApi.post", "TrialAppWorkflowRunApi.post", "TrialAppWorkflowTaskStopApi.post", "TrialAppFileUploadApi.post", "TrialAppRemoteFileUploadApi.post", "TrialChatAudioApi.post", "TrialChatTextApi.post", "TrialMessageSuggestedQuestionApi.get", "TrialSitApi.get", "TrialAppParameterApi.get"],
    },

    # =========================================================================
    # OpenAPI
    # =========================================================================
    "openapi_app_run": {
        "name": "OpenAPI 应用执行",
        "entry_points": ["AppRunApi.post", "AppRunTaskStopApi.post"],
    },
    "openapi_app_management": {
        "name": "OpenAPI 应用管理",
        "entry_points": ["AppListApi.get", "AppDescribeApi.get", "PermittedExternalAppsListApi.get", "PermittedExternalAppDescribeApi.get"],
    },
    "openapi_workspace": {
        "name": "OpenAPI 工作空间",
        "entry_points": ["WorkspacesApi.get", "WorkspaceByIdApi.get", "WorkspaceSwitchApi.post", "WorkspaceMembersApi.get", "WorkspaceMemberApi.delete"],
    },
    "openapi_account": {
        "name": "OpenAPI 账户/Session",
        "entry_points": ["AccountApi.get", "AccountSessionsApi.get", "AccountSessionByIdApi.delete", "AccountSessionsSelfApi.delete"],
    },
    "oauth_device_flow": {
        "name": "OAuth 设备授权流",
        "entry_points": ["OAuthDeviceCodeApi.post", "OAuthDeviceTokenApi.post", "OAuthDeviceLookupApi.get", "DeviceApproveApi.post", "DeviceDenyApi.post"],
    },

    # =========================================================================
    # Service API (第三方对接)
    # =========================================================================
    "service_api_completion": {
        "name": "Service API 对话",
        "entry_points": ["ChatApi.post", "CompletionApi.post", "ChatStopApi.post", "CompletionStopApi.post"],
    },
    "service_api_conversation": {
        "name": "Service API 对话管理",
        "entry_points": ["ConversationApi.get", "ConversationDetailApi.get", "ConversationRenameApi.post", "ConversationApi.delete"],
    },
    "service_api_dataset": {
        "name": "Service API 知识库",
        "entry_points": ["DatasetListApi.post", "DatasetListApi.get", "DatasetApi.get", "DatasetApi.delete", "DocumentListApi.get", "DocumentApi.get", "DocumentApi.delete", "DocumentAddByTextApi.post", "DocumentAddByFileApi.post", "DocumentUpdateByTextApi.post"],
    },
    "service_api_enduser": {
        "name": "Service API 终端用户",
        "entry_points": ["EndUserApi.post"],
    },

    # =========================================================================
    # WebApp (C端用户)
    # =========================================================================
    "webapp_auth": {
        "name": "WebApp 认证/Passport",
        "entry_points": ["PassportResource.get", "AppAccessMode.get", "AppWebAuthPermission.get", "LoginApi.post", "LogoutApi.post", "LoginStatusApi.get", "EmailCodeLoginApi.post", "EmailCodeLoginSendEmailApi.post"],
    },
    "webapp_conversation": {
        "name": "WebApp 对话",
        "entry_points": ["ConversationListApi.get", "ConversationApi.delete", "ConversationPinApi.patch", "ConversationUnPinApi.patch", "ConversationRenameApi.post"],
    },
    "webapp_forgot_password": {
        "name": "WebApp 忘记密码",
        "entry_points": ["ForgotPasswordSendEmailApi.post", "ForgotPasswordCheckApi.post", "ForgotPasswordResetApi.post"],
    },

    # =========================================================================
    # 运维/可观测 (Ops & Observability)
    # =========================================================================
    "ops_trace": {
        "name": "可观测追踪配置",
        "entry_points": ["TraceAppConfigApi.get", "TraceAppConfigApi.post", "OpsService.create_tracing_app_config", "OpsTraceManager.get_ops_trace_instance"],
    },
    "annotation": {
        "name": "标注优化",
        "entry_points": ["AnnotationApi.post", "AnnotationUpdateDeleteApi.put", "AnnotationUpdateDeleteApi.delete", "AnnotationReplyActionApi.post", "AnnotationReplyActionStatusApi.get", "AnnotationBatchImportApi.post", "AnnotationBatchImportStatusApi.get", "AnnotationExportApi.get", "AnnotationHitHistoryListApi.get", "AppAnnotationSettingDetailApi.get", "AppAnnotationSettingUpdateApi.put"],
    },
    "notification": {
        "name": "通知管理",
        "entry_points": ["NotificationApi.get", "NotificationDismissApi.post"],
    },

    # =========================================================================
    # 计费/合规 (Billing & Compliance)
    # =========================================================================
    "billing": {
        "name": "计费/订阅",
        "entry_points": ["Subscription.get", "Invoices.get", "PartnerTenants.get", "BillingService.get_info"],
    },
    "compliance": {
        "name": "合规管理",
        "entry_points": ["ComplianceApi.get", "ComplianceApi.post"],
    },

    # =========================================================================
    # 系统级 (System)
    # =========================================================================
    "api_key_management": {
        "name": "API Key 管理",
        "entry_points": ["BaseApiKeyListResource.get", "BaseApiKeyListResource.post", "BaseApiKeyResource.delete", "AppApiKeyListResource.get", "DatasetApiKeyListResource.get"],
    },
    "system_feature": {
        "name": "系统特性/License",
        "entry_points": ["FeatureApi.get", "SystemFeatureApi.get", "SystemFeatureLicenseApi.get", "FeatureVectorSpaceApi.get", "AppDslVersionApi.get", "TrialModelsApi.get"],
    },
    "tag_management": {
        "name": "标签管理",
        "entry_points": ["TagListApi.get", "TagListApi.post", "TagUpdateDeleteApi.put", "TagUpdateDeleteApi.delete", "TagBindingCollectionApi.post", "TagBindingRemoveApi.post"],
    },
    "extension_management": {
        "name": "扩展管理",
        "entry_points": ["APIBasedExtensionAPI.get", "APIBasedExtensionAPI.post", "APIBasedExtensionDetailAPI.get", "APIBasedExtensionDetailAPI.put", "APIBasedExtensionDetailAPI.delete", "CodeBasedExtensionAPI.get"],
    },
    "data_source_auth_oauth": {
        "name": "OAuth 数据源授权",
        "entry_points": ["OAuthDataSource.get", "OAuthDataSourceBinding.get", "OAuthDataSourceCallback.get", "OAuthDataSourceSync.post", "ApiKeyAuthDataSource.get", "ApiKeyAuthDataSourceBinding.post", "ApiKeyAuthDataSourceBindingDelete.delete"],
    },
    "system_setup": {
        "name": "系统初始化/配置",
        "entry_points": ["InitValidateApi.get", "StepByStepTourStateApi.post", "SpecSchemaDefinitionsApi.get"],
    },
    "inner_api_enterprise": {
        "name": "内部 API (企业版)",
        "entry_points": ["EnterpriseWorkspace.get", "EnterpriseWorkspace.post", "EnterpriseWorkspaceNoOwnerEmail.get", "EnterpriseRuntimeCredentialsResolve.post", "EnterprisePluginModelProvidersCacheInvalidate.post", "BaseMail.post", "PluginDownloadFileRequestApi.post", "PluginUploadFileRequestApi.post", "PluginFetchAppInfoApi.post"],
    },
}


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))

    print("Scanning api/ directory for call relationships...", file=sys.stderr)

    # Scan all relevant directories
    full_graph = {"nodes": {}, "edges": {}}
    for subdir in ["controllers", "services", "core", "models", "tasks"]:
        if os.path.isdir(os.path.join(base_dir, subdir)):
            result = scan_directory(base_dir, subdir)
            full_graph["nodes"].update(result["nodes"])
            for k, v in result["edges"].items():
                if k in full_graph["edges"]:
                    existing = set(full_graph["edges"][k])
                    existing.update(v)
                    full_graph["edges"][k] = list(existing)
                else:
                    full_graph["edges"][k] = v

    print(f"Found {len(full_graph['nodes'])} methods, {sum(len(v) for v in full_graph['edges'].values())} call edges", file=sys.stderr)

    # Generate output
    output = {
        "full_graph_stats": {
            "total_nodes": len(full_graph["nodes"]),
            "total_edges": sum(len(v) for v in full_graph["edges"].values()),
        },
        "cross_layer": filter_cross_layer_calls(full_graph),
        "chains": {},
    }

    # Extract each business chain
    for chain_id, chain_config in BUSINESS_CHAINS.items():
        chain_data = extract_chain(full_graph, chain_config["entry_points"])
        output["chains"][chain_id] = {
            "name": chain_config["name"],
            "data": chain_data,
        }

    # Write JSON output
    output_path = os.path.join(base_dir, "..", "docs", "api-call-graph.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Output written to {output_path}", file=sys.stderr)
    print(f"Cross-layer nodes: {len(output['cross_layer']['nodes'])}", file=sys.stderr)
    for chain_id, chain in output["chains"].items():
        print(f"  Chain '{chain_id}': {len(chain['data']['nodes'])} nodes", file=sys.stderr)


if __name__ == "__main__":
    main()
