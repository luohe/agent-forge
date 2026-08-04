---
paths:
  - 'web/**/*.{ts,tsx}'
  - 'packages/dify-ui/**/*.{ts,tsx}'
---

# Dify 前端规则

- 新后端调用和迁移页面优先使用 `@/service/client` 中 generated `consoleQuery` / `consoleClient`，不要新增手写 REST helper 或 DTO mirror。
- 用户可见文案必须使用 `web/i18n/en-US/` key；新增或重命名 key 时同步所有支持 locale。
- 优先使用 `@langgenius/dify-ui/*` primitives、data attributes 和 design tokens，并保留可见 focus indicator。
- 组件 ownership、state、data-flow、effect 或 interaction 边界复杂时，使用 `how-to-write-component` skill。
- 写或改 Vitest / React Testing Library 测试时，使用 `frontend-testing` skill；`web/docs/test.md` 是前端测试政策源。
- 不直接编辑 generated contracts，除非任务明确要求并同步生成流程。
