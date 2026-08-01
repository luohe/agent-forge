# MCP API 接口清单

Blueprint: mcp
路由前缀: /mcp

## 路由注册方式

- 在 `__init__.py` 中通过 `flask.Blueprint` 创建蓝图，url_prefix 为 `/mcp`
- 使用 `flask_restx.Namespace`（名称 `mcp_ns`，path `/`）组织路由
- 通过 `ExternalApi`（继承自 flask_restx.Api）将 namespace 注册到蓝图

## 接口清单

| 处理类名 | 接口路径 | HTTP 方法 | 功能概述 | 入口文件 |
|----------|----------|-----------|----------|----------|
| MCPAppApi | /mcp/server/\<server_code\>/mcp | POST | 处理 MCP (Model Context Protocol) JSON-RPC 请求。验证服务器状态与关联应用，解析 JSON-RPC 格式的请求（支持 initialize、notifications/initialized 等方法），根据应用模式获取用户输入表单，最终委托给 `handle_mcp_request` 执行具体 MCP 协议处理并返回 JSON-RPC 响应 | controllers/mcp/mcp.py |

## 补充说明

### 请求格式

请求体为标准 JSON-RPC 2.0 格式（`MCPRequestPayload`）：

```json
{
  "jsonrpc": "2.0",
  "method": "方法名",
  "params": {},
  "id": 1
}
```

### 响应状态码

| 状态码 | 含义 |
|--------|------|
| 200 | MCP JSON-RPC 正常响应 |
| 202 | 通知类消息已接受（无响应体） |
| 400 | 无效的 MCP 请求或参数 |
| 404 | 服务器或应用未找到 |

### 协议版本协商

通过请求头 `MCP-Protocol-Version` 进行协议版本协商。若版本不支持，返回 JSON-RPC error 响应。

### 关键依赖

- `core.mcp.server.streamable_http.handle_mcp_request` — 实际 MCP 协议处理逻辑
- `core.mcp.types` — MCP 类型定义（ClientRequest、ClientNotification、JSONRPCResponse 等）
- `models.model.AppMCPServer` — MCP 服务器模型，通过 `server_code` 标识
- `models.model.EndUser` — 终端用户模型，MCP 类型用户在首次 initialize 时自动创建
