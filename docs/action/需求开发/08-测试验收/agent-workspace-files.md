# Agent Workspace 文件与目录管理 — 测试验收

> 状态: 进行中（Workspace 后端定向测试 136 passed，前端 Explorer 定向测试 15 passed；真实链路验收待重建环境执行） | 日期: 2026-09-13

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 任务拆解: [agent-workspace-files](../07-任务拆解与排期/agent-workspace-files.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)

## 1. Store 契约

- [ ] 列出根目录和子目录，稳定排序并正确返回 metadata。
- [ ] 创建、读取、覆盖保存和删除文本文件。
- [ ] 创建与删除空目录。
- [ ] 非空目录无 recursive 时拒绝，显式 recursive 时删除。
- [ ] 重命名文件和目录。
- [ ] 移动文件和目录；拒绝目录移入自身或后代。
- [ ] 默认不覆盖同名目标；文件/目录类型冲突返回明确错误。
- [ ] 写入失败不破坏旧文件。
- [ ] 容器直接改文件后，Store 的下一次 list/stat/read 能看到变化。

## 2. 安全

- [ ] 拒绝绝对路径、`..`、`.`、NUL、反斜杠和空 segment。
- [ ] Workspace 根不可删除、移动或重命名。
- [ ] source 合法但 destination 越界时拒绝。
- [ ] 根内 symlink 指向根外时，read/write/delete/move 不得操作目标。
- [ ] 递归删除 symlink 时只删除链接，不跟随目标。
- [ ] 并发替换父目录为 symlink 时不能逃逸 Workspace。
- [ ] tenant A 不能读取或修改 tenant B 的 Workspace。
- [ ] 浏览器不能指定 app ID、Node URL、宿主机根目录或 `.claude` scope。
- [ ] 审计日志包含 tenant、agent/app、role、surface、认证 identity、动作、源/目标路径、recursive/overwrite、结果与拒绝原因，但不包含文件内容。
- [ ] Preview 与 Published 解析到不同物理根且 mount 不共享；伪造或混用 surface/identity 不能越权。
- [ ] Published 未认证或无 App 访问权的用户被拒绝；所有已认证且可访问 App 的终端用户均可完整 CRUD。

## 3. Node 与实例 fencing

- [ ] 每个 Node 文件请求必须携带 instance ID 和 generation。
- [ ] instance ID 不匹配、generation 过期均拒绝。
- [ ] app/role 不存在或 Node 不匹配时不访问磁盘。
- [ ] container-gone 信号正确映射，但容器停止时普通文件 CRUD仍可通过 Node 执行。
- [ ] Unicode、空格、`#`、`?`、`&` 路径经过 query/JSON 后不失真。

## 4. 状态、大小与配额

- [ ] maintenance 下 list/read/delete 成功。
- [ ] maintenance 下 write/mkdir/rename/move 返回 `workspace_readonly`。
- [x] 默认 15 MiB、自定义小值、恰好 limit 与 limit+1 的 write/upload 边界受测，超限稳定返回 413 `workspace_file_too_large`。
- [x] metadata editable 与 raw read 使用同一上限，并覆盖 10–15 MiB raw 文件；超限 read 不返回可被误保存的截断文本。
- [x] aiohttp `client_max_size` 为 multipart 和 JSON escaping 保留传输余量，handler 仍按真实内容 UTF-8 bytes 精确限制。
- [x] Preview/Published 认证 capabilities endpoint 返回 `{file_max_bytes}`。
- [ ] Workspace 总量和文件数超限返回结构化错误。
- [ ] 目录列表在 0/1/最大条目、恰好一页、多页和空尾页边界下 cursor 正确，无重复或遗漏。
- [ ] `truncated` 与 `next_cursor` 呈现一致；切换目录/折叠/卸载会取消或忽略过期请求。

## 5. Preview Console 与 Published Web API

- [ ] Preview 端点执行 Console 登录、初始化和 owner chain 校验；Published 端点执行 Web passport、App/EndUser tenant 与 App 访问校验。
- [ ] Published 未发布、未知目标与越权请求对外返回一致的资源隐藏错误；请求不得注入 app/agent/role/node/instance/generation。
- [ ] Controller 只翻译请求/响应，不直接访问文件系统。
- [ ] Gateway 自动附加可信 instance/generation。
- [ ] 所有领域错误映射到接口契约规定的 HTTP/code。
- [ ] Workspace API 不触发 Session takeover、InteractionBroker 或 HITL SSE。
- [ ] 发布/重发只更新配置，测试确认不调用 Workspace 文件 API，且两侧文件均未复制、覆盖、合并或回流。

## 6. 前端

- [x] Preview/Published 共用 VS Code 风格常驻双栏 Shell；会话列表与文件树统一宽度和折叠状态，点击非激活模块自动展开，重复点击激活模块收起/展开，激活按钮持续高亮，模块切换不卸载内容状态。
- [ ] query keys 含 surface/identity；切换 surface 或用户时不复用目录、文件和 draft 缓存。
- [ ] 文件树懒加载、cursor 分页边界、请求取消、`truncated`、刷新、空目录和排序正确。
- [ ] 搜索入口可见但禁用，tooltip 可由鼠标和键盘获知；无搜索 API、快捷键或递归目录请求。
- [x] 文本经 raw Blob 解码、常见安全图片经 object URL 展示、其他二进制可下载；HTML/SVG 等主动内容不内联执行。
- [x] raw query key 包含 surface、identity、path、revision；对象 URL 在切换与卸载时释放。
- [x] metadata 聚焦刷新发现 revision 变化时保留 dirty draft、显示外部更新提示并允许主动 reload。
- [x] 文本停止输入 5 秒后自动保存；保存状态可见，成功清除对应 dirty 基线，失败保留 draft并可重试，以 baseline revision 做冲突保护。
- [ ] 切换文件、关闭面板和离开页面时保护未保存内容。
- [ ] 新建文件/目录的非法名称与冲突反馈正确。
- [x] rename/move/delete 成功后清理旧路径整棵缓存子树并刷新源/目标父目录；move 通过 pointer/keyboard DnD reparent，不开放任意路径输入。
- [x] 非空目录递归删除使用树内二阶段确认；dirty 当前文件或其祖先目录的删除入口被禁用。
- [x] mutation pending 防止重复提交；文件树顶部按钮、右键菜单和行内输入均不使用 Dialog。
- [x] revision 保存成功后更新；冲突保留 draft，readOnly 不可误保存。
- [x] Headless Tree 提供键盘导航、焦点、ARIA tree/treeitem、F2 小字号行内重命名与 keyboard DnD；顶部新增遵循焦点目录，点击空白清焦但不关闭编辑器；目录仅保留箭头。
- [x] 外部桌面文件可拖入 root/目录或通过顶部按钮上传；多文件逐个请求并汇总失败，Preview/Published 使用各自认证 transport。
- [ ] maintenance、quota、stale generation 和 container gone 提示明确。
- [x] stale 文件条目读取 404 不重复重试或触发全局连续 toast；编辑区显示本地化“文件未找到”状态和刷新入口。

## 7. 真实链路

- [ ] Preview 与 Published 各自的 Runner 运行时，UI 保存后同 surface 容器立即可见。
- [ ] 同 surface 容器内 Agent/Bash 修改后，UI 刷新可见；另一 surface 始终不可见。
- [ ] 发布和重发前后，Preview/Published 文件内容分别保持不变且无跨 surface 文件操作。
- [ ] Runner 容器停止后，Node Agent 仍可 list/read/write/delete。
- [ ] 容器重建后 Workspace 内容保留。
- [ ] App 删除时按既有生命周期清理完整本地目录。

## 8. 建议验证命令

从仓库根目录执行定向检查：

```bash
uv run --project api pytest <workspace 相关单测路径>
uv run --project api ruff check <本次修改的 Python 文件>
cd web && pnpm vitest <workspace 前端测试路径>
git diff --check
```

后端 integration tests 默认由 CI 执行。真实链路验收需重建相关镜像，不把启动长服务作为普通单测步骤。

## 9. 发布门禁

以下任一项未满足不得发布：

- 路径逃逸或 symlink 安全测试失败。
- tenant owner chain 或 generation fencing 缺失。
- 递归删除可作用于 Workspace 根。
- 容器停止后普通 CRUD 不可用。
- 前端仍调用已删除 sandbox contract。
- 实现将 Workspace CRUD 接入 Session/HITL SSE。
- Preview/Published 共用物理 Workspace、mount 或 query cache。
- 发布/重发复制、覆盖、合并或回流文件。
- Published 未向所有已认证且可访问 App 的终端用户提供完整 CRUD。
- 搜索入口实际发起 API、注册快捷键或递归模拟搜索。
- 分页/取消/`truncated`、pending/a11y/readOnly/revision、递归删除子树清理或目录选择 move 未通过验收。
