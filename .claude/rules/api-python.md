---
paths:
  - 'api/**/*.py'
---

# Dify 后端 Python 规则

- 后端命令从仓库根运行；直接 Python 命令必须使用 `uv run --project api <command>`。
- Controller 只做传输解析、鉴权入口和响应序列化；业务编排放 service，领域策略放 `core/` 或领域 owner。
- 修改 controller schemas、generated API contracts 或 `SystemFeatureModel` 前，先读 `api/controllers/API_SCHEMA_GUIDE.md`。
- 配置读取走 `configs.dify_config`；存储访问走 `extensions.ext_storage.storage`；外部 HTTP 走既有 SSRF-safe owner。
- 使用 Pydantic v2 request/response models，复用领域异常，并在 controller 边界翻译错误。
- Celery task 使用既有 task/queue owner；不要把无关 job 路由到 workflow-specific services。
- 不默认启动长服务；后端 integration tests 通常 CI-only。
