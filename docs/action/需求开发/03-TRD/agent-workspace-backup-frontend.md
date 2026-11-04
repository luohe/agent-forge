# Agent Workspace 灾难备份 — 前端 TRD

> 状态: 草稿 | 日期: 2026-11-03

## 关联文档

- PRD: [agent-workspace-backup](../02-PRD/agent-workspace-backup.md)
- 选型 ADR: [agent-workspace-backup-decisions](../10-决策记录/agent-workspace-backup-decisions.md)
- 后端 TRD: [agent-workspace-backup-backend](./agent-workspace-backup-backend.md)
- 接口契约: 待建 `05-接口与数据契约/agent-workspace-backup-api.md`(本文只引用契约要点,不复制)
- 参照实现: 现有 workspace 面板 [agent-workspace-files](../02-PRD/agent-workspace-files.md)

## 概述

本文档覆盖"备份与恢复"面板的前端实现:在 App 详情的 Preview 与 Published 两个 surface 各提供入口,共用同一组件按 `runtime_role` 调参;面板的列表数据与恢复操作全部走 Console API(后端 TRD §6 契约),前端不直接触达 OSS。

## 模块结构

```text
web/app/components/agent-workspace/backup/   (新增)
├── BackupPanel.tsx          # 面板容器(两 role 共用)
├── SnapshotList.tsx         # 快照列表(时间倒序、大小、单选)
├── RestoreButton.tsx        # 触发 + 二次确认 + loading
├── useSnapshots.ts          # fetch + 轮询
└── useRestore.ts            # restore mutation

web/app/components/agent-workspace/WorkspaceShell.tsx  或现有 App 详情(具体挂载点随 workspace-files 完结版确定,不引入新路由)
```

## 核心设计

### 组件树

```text
BackupPanel (props: { agentId, runtimeRole })
  ├── HeaderBar: 最近成功快照时间 + "刷新"
  ├── SnapshotList (props: { snapshots, selectedKey, onSelect })
  └── RestoreButton (props: { disabledReason, onConfirm })
```

### 数据调用(引用 05 契约,不复制字段)

- `useSnapshots(agentId, role)` → `GET …/workspace/backup/snapshots`:
  - 返回 `enabled=false` → 面板呈现"未启用备份"文案与空态,不显示错误。
  - 其余错误 → Toast 报错,面板可重试。
- `useRestore(agentId, role)` → `POST …/workspace/backup/restore { snapshot_key }`:
  - 200 → 成功 Toast,列表刷新,提示用户刷新/重开会话。
  - 409 → "App 正在运行,请先停止" 或 "已有恢复在进行" 文案默认。
  - 422 → "快照无效或已过期"。

### UI 状态机

```text
idle
  └─ select ─→ ready-to-restore
  └─ confirm ─→ restoring (loading,按钮禁用,不可重复点)
                  ├─ success ─→ done(高亮提示,3s 后回 idle)
                  └─ failure ─→ idle(错误 Toast)
```

- 恢复进行中禁止切换面板的"运行/停止"按钮?——**不限制**:后端按 FR-4 保证容器 stopped 为前置;前端不复制该状态,避免双重事实。
- 二次确认文案固定:"将覆盖当前 Workspace 与全部会话历史,且不可逆"。

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `web/app/components/agent-workspace/backup/*` | 新增 | 面板实现 |
| 现有 App 详情/Workspace Shell 的挂载点 | 修改 | 面板入口(暂以 Tab 形式,与 workspace-files 页共存) |

不改路由、不改公共 store、不改其他 surface 组件。两 role 面板只是同一组件的调用参数不同。

## 配置变更

无。

## 验证方式

- 快照列表与空态(enabled=false) UI 联调。
- 恢复按钮的 disabled/loading/二次确认交互走查。
- 409/422 错误渲染走查(可用后端 mock 或 Console 本地 dev proxy 起真实链路)。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| 恢复同步期 10 min,前端请求超时策略不一致 | 用户看到超时但后端已成功 | 与后端 §错误处理一致地"超时也提示刷新后再看",MVP 接受 |
| 面板 Tab 与 workspace-files 面板的 IA 关系未定 | 后续可能挪动入口 | 组件按独立目录收敛,不注入共享全局状态 |
