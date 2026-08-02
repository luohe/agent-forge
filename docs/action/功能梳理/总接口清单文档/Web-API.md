# Web API 接口清单

Blueprint: web
路由前缀: /api

## 应用信息 (app.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| AppParameterApi | /api/parameters | 获取应用参数配置（用户输入表单、功能特性等） | controllers/web/app.py |
| AppMeta | /api/meta | 获取应用元数据（工具图标等） | controllers/web/app.py |
| AppAccessMode | /api/webapp/access-mode | 获取 Web 应用访问模式（公开/受限） | controllers/web/app.py |
| AppWebAuthPermission | /api/webapp/permission | 检查用户是否有权限访问 Web 应用 | controllers/web/app.py |

## 音频服务 (audio.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| AudioApi | /api/audio-to-text | 语音转文字（Speech-to-Text） | controllers/web/audio.py |
| TextApi | /api/text-to-audio | 文字转语音（Text-to-Speech） | controllers/web/audio.py |

## 补全与对话 (completion.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| CompletionApi | /api/completion-messages | 创建补全消息（文本生成应用） | controllers/web/completion.py |
| CompletionStopApi | /api/completion-messages/<task_id>/stop | 停止正在运行的补全任务 | controllers/web/completion.py |
| ChatApi | /api/chat-messages | 创建对话消息（聊天应用） | controllers/web/completion.py |
| ChatStopApi | /api/chat-messages/<task_id>/stop | 停止正在运行的对话任务 | controllers/web/completion.py |

## 会话管理 (conversation.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| ConversationListApi | /api/conversations | 获取会话列表（分页） | controllers/web/conversation.py |
| ConversationApi | /api/conversations/<c_id> | 删除指定会话 | controllers/web/conversation.py |
| ConversationRenameApi | /api/conversations/<c_id>/name | 重命名会话（手动或自动生成） | controllers/web/conversation.py |
| ConversationPinApi | /api/conversations/<c_id>/pin | 置顶会话 | controllers/web/conversation.py |
| ConversationUnPinApi | /api/conversations/<c_id>/unpin | 取消置顶会话 | controllers/web/conversation.py |

## 系统特性 (feature.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| SystemFeatureApi | /api/system-features | 获取系统特性快照（认证前可用的非敏感配置） | controllers/web/feature.py |

## 文件上传 (files.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| FileApi | /api/files/upload | 上传本地文件 | controllers/web/files.py |

## 忘记密码 (forgot_password.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| ForgotPasswordSendEmailApi | /api/forgot-password | 发送密码重置邮件 | controllers/web/forgot_password.py |
| ForgotPasswordCheckApi | /api/forgot-password/validity | 验证密码重置令牌有效性 | controllers/web/forgot_password.py |
| ForgotPasswordResetApi | /api/forgot-password/resets | 使用验证令牌重置密码 | controllers/web/forgot_password.py |

## HITL 文件上传 (human_input_file_upload.py) ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| HumanInputFileUploadApi | /api/human-input-forms/files | HITL 人工输入表单文件上传（本地文件或远程 URL） | ~~controllers/web/human_input_file_upload.py~~ |

## HITL 人工输入表单 (human_input_form.py) ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| HumanInputFormUploadTokenApi | /api/form/human_input/<form_token>/upload-token | 为活跃的人工输入表单签发上传令牌 | ~~controllers/web/human_input_form.py~~ |
| HumanInputFormApi | /api/form/human_input/<form_token> | 获取人工输入表单定义 (GET) / 提交人工输入表单 (POST) | ~~controllers/web/human_input_form.py~~ |

## 登录认证 (login.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| LoginApi | /api/login | Web 应用邮箱密码登录 | controllers/web/login.py |
| LoginStatusApi | /api/login/status | 检查登录状态 | controllers/web/login.py |
| LogoutApi | /api/logout | 退出登录 | controllers/web/login.py |
| EmailCodeLoginSendEmailApi | /api/email-code-login | 发送邮箱验证码登录邮件 | controllers/web/login.py |
| EmailCodeLoginApi | /api/email-code-login/validity | 验证邮箱验证码并完成登录 | controllers/web/login.py |

## 消息管理 (message.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| MessageListApi | /api/messages | 获取会话消息列表（分页） | controllers/web/message.py |
| MessageFeedbackApi | /api/messages/<message_id>/feedbacks | 提交消息反馈（点赞/点踩） | controllers/web/message.py |
| MessageMoreLikeThisApi | /api/messages/<message_id>/more-like-this | 生成类似内容（仅补全应用） | controllers/web/message.py |
| MessageSuggestedQuestionApi | /api/messages/<message_id>/suggested-questions | 获取消息后的建议问题（仅聊天应用） | controllers/web/message.py |

## 身份护照 (passport.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| PassportResource | /api/passport | 获取 Web 应用访问通行证（JWT token） | controllers/web/passport.py |

## 远程文件 (remote_files.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| RemoteFileInfoApi | /api/remote-files/<url> | 获取远程文件信息（Content-Type、大小） | controllers/web/remote_files.py |
| RemoteFileUploadApi | /api/remote-files/upload | 从远程 URL 下载并上传文件 | controllers/web/remote_files.py |

## 收藏消息 (saved_message.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| SavedMessageListApi | /api/saved-messages | 获取收藏消息列表 (GET) / 收藏消息 (POST)（仅补全应用） | controllers/web/saved_message.py |
| SavedMessageApi | /api/saved-messages/<message_id> | 删除收藏消息 | controllers/web/saved_message.py |

## 站点信息 (site.py)

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| AppSiteApi | /api/site | 获取应用站点信息和配置（主题、图标、版权等） | controllers/web/site.py |

## 工作流 (workflow.py) ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| WorkflowRunApi | /api/workflows/run | 执行工作流 | ~~controllers/web/workflow.py~~ |
| WorkflowTaskStopApi | /api/workflows/tasks/<task_id>/stop | 停止正在运行的工作流任务 | ~~controllers/web/workflow.py~~ |

## 工作流事件 (workflow_events.py) ⛔ 已删除

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| WorkflowEventsApi | /api/workflow/<task_id>/events | 获取工作流执行事件流（SSE，用于恢复后的事件订阅） | ~~controllers/web/workflow_events.py~~ |
