# Dify Node.js SDK 功能梳理

## 概述

`sdks/nodejs-client/` 是 Dify 平台的 Node.js 客户端 SDK，封装了 Dify Service API 的全部能力，让第三方应用通过简单的方法调用即可集成 Dify 的 AI 能力。

---

## 架构分层

```
┌─────────────────────────────────────────────────┐
│  业务 Client 层（Chat / Completion / Workflow…） │  ← 面向开发者的 API
├─────────────────────────────────────────────────┤
│  DifyClient 基类                                 │  ← 通用能力（文件、反馈、音频）
├─────────────────────────────────────────────────┤
│  HttpClient（HTTP 传输层）                        │  ← 网络请求的全部复杂性
└─────────────────────────────────────────────────┘
```

---

## 模块清单

### 1. HttpClient — 传输层（`src/http/client.ts`）

| 职责 | 实现方式 |
|------|----------|
| 认证 | 自动注入 `Authorization: Bearer <apiKey>` |
| 超时控制 | `AbortController` + 可配置超时秒数 |
| 自动重试 | 指数退避 + `Retry-After` 头解析，区分可重试/不可重试错误 |
| 请求体适配 | 自动识别 JSON / FormData / Stream / Binary，设置正确 Content-Type |
| 响应解析 | 按 `responseType` 分发：JSON 解析、Buffer 读取、Stream 透传 |
| SSE 流 | `requestStream()` 将 HTTP 响应转为 `AsyncIterable` 事件流 |
| 错误映射 | HTTP 状态码 → 语义化异常类 |

### 2. DifyClient 基类（`src/client/base.ts`）

通用操作，与应用类型无关：

- `getApplicationParameters()` — 获取应用参数配置
- `getMeta()` / `getInfo()` / `getSite()` — 应用元信息
- `messageFeedback()` — 消息反馈（点赞/踩）
- `fileUpload()` / `filePreview()` — 文件上传与预览
- `audioToText()` / `textToAudio()` — 音频互转
- `updateApiKey()` — 动态更新 API Key

### 3. ChatClient（`src/client/chat.ts`）

多轮对话能力：

- `createChatMessage()` — 创建对话消息（blocking / streaming）
- `stopChatMessage()` — 中止生成
- `getSuggested()` — 获取建议问题
- `getConversations()` — 会话列表
- `getConversationMessages()` — 会话消息历史
- `renameConversation()` / `deleteConversation()` — 会话管理
- `getConversationVariables()` / `updateConversationVariable()` — 会话变量
- `annotationReplyAction()` / `listAnnotations()` / `createAnnotation()` / `updateAnnotation()` / `deleteAnnotation()` — 标注管理

### 4. CompletionClient（`src/client/completion.ts`）

单次文本生成：

- `createCompletionMessage()` — 补全请求（blocking / streaming）
- `stopCompletionMessage()` — 中止生成

### 5. WorkflowClient（`src/client/workflow.ts`）

工作流执行：

- `run()` — 触发工作流执行（blocking / streaming）
- `stop()` — 中止工作流

### 6. KnowledgeBaseClient（`src/client/knowledge-base.ts`）

知识库 & RAG：

- `listDatasets()` / `createDataset()` — 数据集 CRUD
- 文档上传、分段管理
- `runPipeline()` — RAG Pipeline 执行

### 7. WorkspaceClient（`src/client/workspace.ts`）

工作空间管理：

- `getModelsByType()` — 按类型查询可用模型列表

---

## 关键设计模式

### 双模式调用（blocking / streaming）

同一方法根据 `response_mode` 参数返回不同类型：
- `blocking` → `Promise<DifyResponse<T>>` 直接返回完整结果
- `streaming` → `DifyStream<T>`（AsyncIterable）逐事件推送

### 方法重载兼容

每个业务方法都支持两种调用风格：
- 对象参数（推荐）：`createChatMessage({ inputs, query, user, response_mode })`
- 位置参数（兼容旧版）：`createChatMessage(inputs, query, user, stream)`

### 错误分级体系

```
DifyError（基类）
├── AuthenticationError  (401)
├── RateLimitError       (429, 含 retryAfter 秒数)
├── ValidationError      (422)
├── FileUploadError      (400 + 上传路径)
├── APIError             (其他 4xx/5xx)
├── NetworkError         (连接失败)
└── TimeoutError         (超时)
```

### 路由表集中管理

`src/index.ts` 中定义全局路由表，所有 API 路径集中维护：

```typescript
export const routes = {
  createChatMessage: { method: 'POST', url: () => '/chat-messages' },
  runWorkflow: { method: 'POST', url: () => '/workflows/run' },
  // ...
}
```

---

## 使用场景

| 场景 | 使用的 Client | 模式 |
|------|--------------|------|
| 智能客服 / AI 助手 | ChatClient | streaming |
| 内容自动生成（文案、翻译） | CompletionClient | blocking |
| 企业知识库问答 | KnowledgeBaseClient | runPipeline |
| 自动化工作流（分类→路由→通知） | WorkflowClient | blocking / streaming |
| Chatflow（对话 + 工作流混合） | ChatClient + workflow_id | streaming |
| 模型管理查询 | WorkspaceClient | — |

---

## 文件结构

```
sdks/nodejs-client/
├── src/
│   ├── index.ts              # 入口 + 路由表 + 导出
│   ├── client/
│   │   ├── base.ts           # DifyClient 基类
│   │   ├── chat.ts           # ChatClient
│   │   ├── completion.ts     # CompletionClient
│   │   ├── workflow.ts       # WorkflowClient
│   │   ├── knowledge-base.ts # KnowledgeBaseClient
│   │   ├── workspace.ts      # WorkspaceClient
│   │   └── validation.ts     # 参数校验工具
│   ├── http/
│   │   ├── client.ts         # HttpClient 传输层
│   │   ├── form-data.ts      # FormData 适配
│   │   ├── retry.ts          # 重试策略
│   │   └── sse.ts            # SSE 流解析
│   ├── errors/
│   │   └── dify-error.ts     # 错误类型体系
│   ├── types/                # TypeScript 类型定义
│   └── internal/             # 内部工具函数
├── tests/                    # 测试
├── package.json
└── README.md
```

---

## 其他 SDK

仓库内还包含 `sdks/php-client/`（单文件 PHP 客户端），外部仓库维护 Java、Go、Ruby SDK。所有 SDK 遵循相同的 API 设计，仅语言实现不同。
