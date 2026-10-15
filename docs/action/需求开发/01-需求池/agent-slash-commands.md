# Agent 斜杠命令

> 状态: 草稿 | 优先级: 中 | 日期: 2026-10-14 | 用途: 从 edit/publish 前端拆出的未完成项

## 关联文档

- 拆分来源: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)（该需求其余 7 项已关闭）
- 配置注入决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)

## 一句话

在 Agent 的 Preview 与 Published 对话里支持 Claude 斜杠命令：输入 `/` 能发现并触发容器 `.claude/commands/` 中的命令。

## 范围

- 做：对话输入区的斜杠命令入口，命令文本能作为消息交给当前会话运行时。
- 不做：文件编辑、对话展示、权限选择、暂停/发送、上传文件、切换 session、新建 session。这些已随母需求关闭。

## 待澄清

- 前端是专用斜杠面板，还是把 `/xxx` 当作普通消息文本透传。
- 命令文件由谁放入 `.claude/commands/`：编辑者经 Workspace 写入，还是平台预置。
