---
paths:
  - 'web/app/components/**'
  - 'web/app/**/hooks/**'
  - 'web/app/**/stores/**'
  - 'web/**/*.{ts,tsx}'
  - 'packages/dify-ui/**/*.{ts,tsx}'
---

# 深模块设计规则

以下规则来自《A Philosophy of Software Design》，当你设计前端组件 API、Store 接口或封装层时遵循。

完整规则参考：`source/agent-rules-books/a-philosophy-of-software-design/a-philosophy-of-software-design.mini.md`

## 核心决策规则

- 模块应该是"深"的：简单接口 + 强大功能。接口复杂度不应随实现复杂度增长
- 信息隐藏是首要原则：调用者不需要知道的细节不暴露
- 定义错误而非抛出错误：减少异常路径，让正常用法自然成功
- 组件 Props 接口越少越好，复杂配置用组合（children/render props）而非超长 props 列表
- 通用目的设计优于特殊目的设计：一个灵活的组件优于三个特化组件
- 层与层之间不应该只是透传：如果一层只是调用下一层的同名方法，这一层没有存在价值
- 注释说明"为什么"和"什么不明显"，不注释"是什么"（代码自身表达）

## 触发规则

- 当一个组件 Props 超过 8 个时：考虑拆分或用 composition 模式
- 当 Store 暴露了内部数据结构的细节时：提供 selector 函数封装访问
- 当一个 hook 的返回值需要调用者理解内部状态才能用时：接口太浅了
- 当发现多个组件有相似但略有不同的 Props 时：抽象为一个通用组件 + 变体
