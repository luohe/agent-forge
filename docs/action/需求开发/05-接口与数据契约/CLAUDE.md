# 接口与数据契约 — Claude 工作指令

## 适用范围

本目录记录具体需求的 API、Schema 和迁移契约。长期、跨需求的实现规范以代码邻近文档 `api/controllers/API_SCHEMA_GUIDE.md` 为准；本目录文档必须结合当前 controller、模型和测试验证，不能单独作为代码事实。

## 写作前必须确认协议面

每份接口契约必须明确选择并标注协议面与完整路径前缀：

- `console`：`/console/api`
- `web`：`/api`
- `service`：`/v1`
- `openapi-v1`：`/openapi/v1`
- 其他内部接口面：必须写明 owner、调用者和前缀

涉及多个协议面时，必须分别描述每个 surface 的认证、请求、响应、错误和兼容策略，不得用一套“统一 API 协议”代替。

`/openapi/v1` 的 `@accepts`/`@returns`、canonical `ErrorBody`、统一校验状态、分页 envelope 和客户端版本门禁是专属契约，不得默认套用到 Console、Web 或 Service API。

## 文档必备章节

除上级目录要求的状态和关联文档外，每份接口契约至少包含：

1. **协议面与路径前缀**：surface、完整路由、HTTP method、owner。
2. **当前契约基线**：区分已实现事实、目标设计和兼容保留项。
3. **认证与租户边界**：认证主体、tenant/app/end-user 来源、资源隐藏语义。
4. **请求契约**：headers、path/query/body、字段名、默认值、未知字段行为和限制。
5. **成功响应契约**：状态码、媒体类型、字段、nullable/optional、分页或二进制语义。
6. **错误契约**：HTTP status、稳定错误码、错误体来源及流内错误。
7. **特殊传输**：分页、SSE、multipart、上传、下载、缓存或重连规则；不适用时明确写无。
8. **兼容性与版本策略**：已有消费者、breaking change、版本化或 ADR。
9. **OpenAPI 与客户端影响**：schema 注册、生成 contract、前端/SDK 迁移。
10. **验证矩阵**：controller 测试、schema/spec 检查、客户端回归和关键异常路径。

## 强制约束

- 原有 endpoint 的兼容性优先于格式“统一”或模型重命名；内部重构不得静默改变 wire contract。
- 规则必须标注适用范围，例如 `[Console/Web/Service]`、`[Service only]`、`[OpenAPI v1 only]`。
- 计划变更路径、方法、认证主体、字段、默认值、错误码、状态码、分页或 SSE 事件时，必须明确标记 breaking/non-breaking，并给出迁移策略。
- 写 Console、Web 或 Service 契约前必须阅读 `api/controllers/API_SCHEMA_GUIDE.md`；写 `/openapi/v1` 契约时还必须阅读 `api/controllers/openapi/AGENTS.md`。
- 不手工编辑生成的 OpenAPI 或 TypeScript contract；修改其代码 owner 后重新生成并验证。
