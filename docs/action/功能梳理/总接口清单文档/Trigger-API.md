# Trigger API 接口清单

Blueprint: trigger
路由前缀: /triggers

| 处理类名 | 接口路径 | 功能概述 | 入口文件 |
|----------|----------|----------|----------|
| trigger_endpoint | /triggers/plugin/<endpoint_id> | 处理插件端点触发调用，支持 GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS 方法，通过责任链依次尝试 TriggerService 和 TriggerSubscriptionBuilderService 处理请求 | controllers/trigger/trigger.py |
| handle_webhook | /triggers/webhook/<webhook_id> | 处理 Webhook 触发调用，提取并校验请求数据后通过 Celery 异步触发工作流执行，支持配额校验与自定义响应 | controllers/trigger/webhook.py |
| handle_webhook_debug | /triggers/webhook-debug/<webhook_id> | 处理 Webhook 调试调用，不触发生产工作流，而是将调试事件分发给活跃的 Variable Inspector 监听器，用于草稿流程检查 | controllers/trigger/webhook.py |
