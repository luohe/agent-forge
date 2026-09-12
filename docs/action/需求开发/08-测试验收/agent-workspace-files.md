# Agent Workspace 文件与目录管理 — 测试验收

> 状态: 待执行 | 日期: 2026-09-12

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
- [ ] 审计日志不包含文件内容。

## 3. Node 与实例 fencing

- [ ] 每个 Node 文件请求必须携带 instance ID 和 generation。
- [ ] instance ID 不匹配、generation 过期均拒绝。
- [ ] app/role 不存在或 Node 不匹配时不访问磁盘。
- [ ] container-gone 信号正确映射，但容器停止时普通文件 CRUD仍可通过 Node 执行。
- [ ] Unicode、空格、`#`、`?`、`&` 路径经过 query/JSON 后不失真。

## 4. 状态、大小与配额

- [ ] maintenance 下 list/read/delete 成功。
- [ ] maintenance 下 write/mkdir/rename/move 返回 `workspace_readonly`。
- [ ] 超过单文件上限的 write 返回 413。
- [ ] 超限 read 不返回可被误保存的截断文本。
- [ ] Workspace 总量和文件数超限返回结构化错误。
- [ ] 目录列表超过上限时正确分页或标记 truncated。

## 5. Console API

- [ ] 所有端点执行登录、初始化和 owner chain 校验。
- [ ] Controller 只翻译请求/响应，不直接访问文件系统。
- [ ] Gateway 自动附加可信 instance/generation。
- [ ] 所有领域错误映射到接口契约规定的 HTTP/code。
- [ ] Workspace API 不触发 Session takeover、InteractionBroker 或 HITL SSE。

## 6. 前端

- [ ] 文件树懒加载、刷新、空目录和排序正确。
- [ ] 文本、图片、二进制和超限文件展示正确。
- [ ] 保存成功清除 dirty；失败保留 draft。
- [ ] 切换文件、关闭面板和离开页面时保护未保存内容。
- [ ] 新建文件/目录的非法名称与冲突反馈正确。
- [ ] rename/move 成功后清理旧缓存并刷新目标目录。
- [ ] 非空目录递归删除必须二次确认。
- [ ] maintenance、quota、stale generation 和 container gone 提示明确。

## 7. 真实链路

- [ ] Runner 容器运行时，UI 保存后容器立即可见。
- [ ] 容器内 Agent/Bash 修改后，UI 刷新可见。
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
