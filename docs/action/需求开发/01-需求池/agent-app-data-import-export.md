# 应用 app-data 导入导出

> 状态: 草稿 | 优先级: 待做 | 日期: 2026-10-15 | 用途: 需求入口

## 关联文档

- 路线图: [roadmap](../00-总体规划/roadmap.md)
- 相邻: [agent-workspace-files](./agent-workspace-files.md)（单文件 CRUD，不含整目录恢复）
- 运行时挂载: `api/core/agent_sdk/adapters/docker_app_runtime.py`

## 一句话需求

恢复应用时，能把该应用容器里已经落到宿主机的 `app-data` 整包导出，再整包导回，使工作区、Claude 配置、会话和记忆一起回来。

**优先级**：待做。

## 背景

一个应用一个容器。持久数据不在容器可写层，而在三块 bind mount 上：

| 容器路径 | 宿主机 | 读写 | 里面有什么 |
|---|---|---|---|
| `/app-data/workspace` | `{data_path}/workspace` | rw | 工作区文件；project 的 `.claude/settings.json`、`CLAUDE.md`；local 的 `.claude/settings.local.json` |
| `/app-data/claude` | `{data_path}/claude` | rw | user 的 `settings.json`（`CLAUDE_CONFIG_DIR` 指向这里）；会话 jsonl、`sessions`、记忆、`.claude.json` |
| `/app-data/attachments` | `{data_path}/attachments` | 容器内 ro | 聊天附件 |

`/app-data/runtime`（家目录、临时文件、缓存、pip/npm）在容器可写层上，容器重建即丢，不纳入本需求。

Claude 在会话启动时读取 user / project / local。这三层没有单独的配置页。文件事先放在上述挂载里，下次开会话就会读到。Preview 与 Published 各有一套物理目录，互不共用。

当前没有整包导出，也没有恢复应用时把这三块目录导回去的入口。单文件编辑由 Workspace 文件需求覆盖，且明确不做整目录恢复。

## 已确认范围

### 在范围

- 按应用、按 surface（Preview 或 Published）导出三块持久目录：`workspace`、`claude`、`attachments`。
- 恢复应用时把导出包导回同一应用、同一 surface 的宿主机目录，再启动容器。下次会话能读到其中的配置、会话和记忆。
- 导出和导入都走宿主机目录，不进入容器、不通过 `docker exec`。
- 导入前该 surface 的容器不在跑；导入完成后按现有生命周期再启动。
- 包内保留相对路径，包括 `.claude/`、会话和记忆。空目录也要能往返。
- 只允许该应用的 owner chain 导出和导入自己的目录。

### 不在范围

- `/app-data/runtime` 以及容器可写层上的临时文件、缓存、已安装的 CLI。
- 为 user / project / local 单独做配置页面。运行时仍用现有 `setting_sources=["project", "local", "user"]` 读磁盘。
- 单文件的浏览、编辑、删除。那是 [agent-workspace-files](./agent-workspace-files.md)。
- Preview 与 Published 之间复制、覆盖或合并。发布仍然只更新配置，不搬文件。
- 把 Provider 凭证写进包。凭证仍按现有方式在启动时注入，不落在这三块目录里。
- 对象存储快照协议、跨节点迁移。本需求只定义本节点上的导入导出包。

## 验收口径

1. 导出包解开来是 `workspace/`、`claude/`、`attachments/` 三棵树，没有 `runtime/`。
2. 工作区里的 `.claude/settings.json`、`.claude/settings.local.json`、`CLAUDE.md` 在包内，导回后路径不变。
3. `claude/settings.json`、会话记录和记忆目录在包内，导回后路径不变。
4. 导回并重新启动后，新会话能读到包内的 project、local、user 配置；原有会话记录仍在。
5. 导入不能写到另一个应用、另一个 surface，也不能写到租户外。
6. 容器正在跑时拒绝导入。

## 待澄清

- 包格式用目录归档（如 tar）还是平台自己的快照对象。本需求不选存储后端。
- 导出时容器仍在跑，是拒绝，还是允许拷一份当时的宿主机目录。
- 导入是整树覆盖，还是允许只导入三块中的一块。
