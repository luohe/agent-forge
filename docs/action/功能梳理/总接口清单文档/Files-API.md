# Files API 接口清单

Blueprint: files
路由前缀: /files

## 路由注册方式

- Blueprint 名称: `files`，URL 前缀 `/files`
- 使用 Flask-RESTx `Namespace`（名称 `files`，path `/`）注册资源类
- 通过 `@files_ns.route(...)` 装饰器定义路由

## 接口列表

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|---------|---------|---------|---------|
| ImagePreviewApi | /files/{file_id}/image-preview | 获取文件的签名图片预览（已废弃） | controllers/files/image_preview.py |
| FilePreviewApi | /files/{file_id}/file-preview | 下载文件预览或附件，支持签名验证和 as_attachment 模式 | controllers/files/image_preview.py |
| WorkspaceWebappLogoApi | /files/workspaces/{workspace_id}/webapp-logo | 获取工作空间的自定义 Webapp Logo | controllers/files/image_preview.py |
| ToolFileApi | /files/tools/{file_id}.{extension} | 通过签名参数下载工具文件 | controllers/files/tool_files.py |
| PluginUploadFileApi | /files/upload/for-plugin | 插件文件上传，带签名验证 | controllers/files/upload.py |
| AgentDriveArchiveMemberApi | /files/agent-drive/archive-member | 通过签名参数下载 Agent Skill 归档成员文件 | controllers/files/agent_drive_archive.py |
