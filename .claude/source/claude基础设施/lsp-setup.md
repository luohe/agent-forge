# LSP Setup

本文档说明本仓 Claude Code LSP 目标、使用方式和验收标准。

## 目标

LSP 让 Claude 像 IDE 一样理解代码语义，用于：

- go to definition
- find references
- hover type/info
- workspace symbol
- implementation lookup
- call hierarchy

这对 Dify → AgentForge 大规模删除、迁移和 API/前端契约对齐尤其重要。

## 推荐 LSP

| LSP            | 覆盖目录                                    | 用途                                                     |
| -------------- | ------------------------------------------- | -------------------------------------------------------- |
| TypeScript LSP | `web/**`、`cli/**`、`packages/**`、`e2e/**` | React、generated client、Dify UI、E2E step、CLI 引用追踪 |
| Pyright        | `api/**`                                    | controller/service/core/task/model 引用、类型和调用链    |

## 使用场景

| Command / Agent                 | LSP 用法                                       |
| ------------------------------- | ---------------------------------------------- |
| `/dify:scan-deletion`           | find references / call hierarchy，降低误删风险 |
| `/dify:api-surface-diff`        | 查后端 route 定义和前端调用引用                |
| `/dify:agent-sdk-plan`          | 查旧 execution 入口和新 runtime adapter 影响面 |
| `/dify:runtime-security-review` | 查 session/tenant/permission/tool 调用链       |
| `backend-boundary-reviewer`     | Pyright 查 Python symbol 和引用                |
| `frontend-contract-reviewer`    | TS LSP 查组件、hook、client、types             |

## 验收方式

### TypeScript

选择一个 `web/**/*.tsx` 组件或 hook：

- go to definition 可用。
- find references 可返回引用。
- hover 能显示类型。

建议验证对象：

- generated `consoleClient` / `consoleQuery` 使用点。
- 一个 `web/app/components/**` 组件。
- 一个 `packages/dify-ui/**` primitive。

### Pyright

选择一个 `api/**/*.py` service/controller/model：

- go to definition 可用。
- find references 可返回引用。
- hover 能显示类型或 symbol 信息。

建议验证对象：

- controller resource。
- service method。
- model class。
- Celery task function。

## 失败与 fallback

如果 LSP 不可用：

1. 使用 grep/rg 做字符串引用扫描。
2. 用文件树和 imports 辅助人工确认。
3. 对删除任务提升风险等级。
4. 在输出中标注“LSP unavailable; grep-only evidence”。
5. 不因 grep 未命中就断言可删除。

## 注意事项

- LSP 是辅助事实来源，不替代测试和 review。
- 大仓首次索引可能较慢。
- TypeScript LSP 依赖 Node/pnpm/tsconfig 状态。
- Pyright 对动态 Python 仍有限制。
- Monorepo 启动目录会影响索引范围。

## 后续动作

- [ ] 安装或启用 Claude Code LSP plugin。
- [ ] 确认 TypeScript language server 可用。
- [ ] 确认 Pyright 可用。
- [ ] 记录实际验证结果。
