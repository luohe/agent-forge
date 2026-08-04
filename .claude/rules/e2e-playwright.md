---
paths:
  - 'e2e/**'
---

# Dify E2E / Cucumber / Playwright 规则

- E2E 的被测动作属于浏览器；API 只用于准备 fixture、轮询持久化状态和清理。
- Cucumber step 使用业务可读表达，step definitions 放在能力导向目录；只有真正跨能力的步骤才进入 common。
- 浏览器 identity 和 API cleanup identity 保持分离；跨 actor 场景使用独立 BrowserContext。
- 使用 generated oRPC client 进行普通 Console JSON 和可表示 multipart 操作，不添加手写 endpoint URL 或重复 DTO。
- 不用 E2E 覆盖所有细节；按 `e2e/AGENTS.md` 和 `e2e-cucumber-playwright` skill 区分单元、组件、API、E2E 边界。
- 本地一次只运行一个 `pnpm -C e2e e2e*` 进程，因为端口、auth state 和日志路径共享。
