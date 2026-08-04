---
paths:
  - 'docker/**'
  - 'docker-compose*'
  - '.env*'
  - '*.env'
---

# Dify Docker / Release 规则

- 修改 docker、compose、nginx、env、healthcheck、startup command 时，说明兼容性和部署风险。
- 不默认执行 `docker compose down -v`、volume 删除、数据库清理或生产环境命令。
- Docker 配置变更后优先建议 `docker compose config` 这类只读验证。
- migration 必须向后兼容；不要把应用启动和 destructive migration 强绑定。
- 每个外部依赖应有 timeout、health/readiness 或失败降级策略。
- `.env*` 可能包含密钥；不要无必要读取或输出具体值。
