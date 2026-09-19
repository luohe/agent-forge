> 状态: 已完成 | 日期: 2026-09-19

# Agent Edit 差异预览测试验收

## 关联文档

- 实现入口: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx`

## 验收范围

- Preview 与 Published 共用消息线程中仅顶层、名称精确为 `Edit` 的工具调用进入专用路由；`Write`、`NotebookEdit`、`mcp__server__Edit` 等相似名称继续使用通用工具卡。
- 仅 `previewStatus === 'done'` 且 `isError !== true` 的 exact Edit 可生成专用 Diff；running、error，以及 artifact 已为 done 但 `isError === true` 的调用均回退通用工具卡并保留错误输出。
- 参数模型保留并校验 `replace_all`；有合法 `edit_patch` v1 时（包括 `replace_all=true`）按真实多 hunk 展示；缺 artifact 时 `false` / 未提供使用片段 fallback，`true` 回退通用工具卡。
- 实时与历史均消费同一平台规范化 artifact；真实 patch 展示完整 hunk 上下文和真实行号，片段 fallback 隐藏 gutter，避免伪造行号。
- 测试输入使用真实绝对工作区路径，并覆盖 `new_string === ''` 的删除操作。
- 非法参数和转换异常回退通用工具卡片。
- 消息内限高预览支持点击、Enter、Space 打开 Dify UI Dialog；文本选择不误触，关闭后恢复焦点。
- Dialog 展示完整差异，桌面 split、窄屏 unified。
- 同步 diff 前执行 50,000 字符 / 4,000 行输入预算；超限不调用 diff 算法，展示路径、修改前后大小、原始 IN/OUT，并明确未生成完整差异。
- 修改行在整行增删底色之上标记实际变化字符；未变化字符保留普通行底色，未修改的上下文行不产生字符标记。
- Shiki 高亮失败、不支持语言或超出高亮预算时回退纯文本，并继续保留字符级差异标记。
- Dialog 打开时仅实例化一棵完整 diff DOM：视口宽度 1000px（对应约 900px Dialog 内容宽）为阈值，宽屏 split、窄屏 unified；消息内预览暂不渲染。
- 其他工具调用继续使用原有时间线和 IN/OUT 展示。

## 自动化验证

- `file-diff.spec.ts`: 参数校验、`replace_all` 契约、绝对路径、空 `new_string` 删除、patch 解析、增删统计、语言推断、高亮预算，以及完全改写大输入在调用同步 diff 算法前安全降级。
- `file-diff-highlight.spec.ts`: Shiki token 适配、字符级差异切分、多 hunk 绝对行号，以及异常或超限时的纯文本字符标记回退。
- `file-diff-view.spec.tsx`: 最终 DOM 同时保留安全渲染的 Shiki token 与 `diff-code-edit` 字符标记，并验证未修改的上下文行不被标记。
- `preview-thread.spec.tsx`: done-only 专用渲染、running/error 回退、done + `isError` 回退并显示错误、`replace_all` 回退、绝对路径、删除、工具名称隔离、完整内容、单棵 diff DOM、超限原始内容降级、鼠标/键盘交互、选择保护、焦点恢复及其他工具回归。

2026-09-19 最终聚焦验收覆盖：后端测试明确覆盖 `file_path` 与 patch 行中的未配对 surrogate fail closed、历史接口在非法 patch 下继续返回通用工具结果、实时与历史重复 `tool_use_id`（相同或冲突候选）均不生成 artifact，以及候选预算达到后不再读取、解码或调用 `json.loads` 处理下一行。候选预算按扫描到的候选行计数，不依赖 accepted map 大小，坏行/重复 ID 仍受总文件字节、单行字节和总行数预算保底。另保留 camelCase/snake_case、`originalFile` 丢弃、最终 UTF-8 JSON 512 KiB 预算、JS 安全整数、3000 位整数拒绝、pending Edit 状态上限及终止清理、私有 helper `RuntimeError` 降级、坏 UTF-8/坏 JSON，以及真实 `old_start=79` 多 hunk DOM 行级高亮等覆盖。

本次实际执行结果：后端 focused 为 84 passed；6 个前端 focused 文件为 130 passed；两个后端文件 `ruff check` 通过；12 个前端源码/测试文件 `vp check` 格式、lint 与类型检查通过；改动 JSON/YAML 的非代码 ESLint 通过；`git diff --check` 通过。验收 Markdown 按 ESLint 配置被 ignore，仅产生 warning，不声明其 ESLint 覆盖。未执行仓库全量测试、全量 `pnpm check`、长服务或真实浏览器视觉验证，因此不声明范围外通过。
