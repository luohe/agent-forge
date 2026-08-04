# Claude Code Scheduled Tasks 完整指南

## 一、什么是 Scheduled Tasks

Scheduled Tasks（定时任务）= **让 Claude 按时间间隔自动重复执行任务的机制**。无需人工干预，Claude 会定期醒来、执行指定操作、报告结果。

> Scheduled Tasks 是"定时闹钟 + 自动管家"——你设好时间和要做的事，Claude 按表执行，做完了告诉你结果。

| | Scheduled Tasks | Hooks | Dynamic Workflows |
|---|---|---|---|
| 触发方式 | 时间驱动（cron 表达式） | 事件驱动（Claude 动作） | 用户/Claude 显式调用 |
| 执行频率 | 重复（按间隔） | 每次事件发生时 | 一次性 |
| 持久性 | 会话内（最长 7 天） | 永久（settings.json） | 一次性 |
| 典型用途 | 监控、巡检、定期报告 | 审计、通知、卡控 | 大任务并行编排 |
| 人工参与 | 设定后无需参与 | 无需参与 | 可交互可无人 |

---

## 二、Scheduled Tasks 解决的问题

| 问题 | 无 Scheduled Tasks | 有 Scheduled Tasks |
|------|--------------------|--------------------|
| 需要定期检查部署状态 | 每次手动问 Claude | `/loop 5m "check deploy"` 自动检查 |
| CI 构建需要等待 | 盯着屏幕刷新 | `/loop 2m "check CI status"` 完成通知你 |
| 定期代码简化 | 忘了就不做 | `/loop 30m /simplify` 自动执行 |
| 长时间任务需要轮询 | 手动反复查 | `ScheduleWakeup` 自适应检查 |
| 定期审查 PR | 每天手动看 | `/schedule` 云端每日执行 |

---

## 三、三种定时机制

Claude Code 提供三层定时能力，覆盖从轻量本地到云端持久：

| 机制 | 触发方式 | 运行位置 | 生命周期 | 适合 |
|------|----------|----------|----------|------|
| **`/loop`** | 用户输入 `/loop <interval> <task>` | 本地（当前会话） | 最长 7 天 | 本地轮询/监控 |
| **`ScheduleWakeup`** | Claude 自主调用（dynamic /loop） | 本地（当前会话） | 会话内 | AI 自适应轮询 |
| **`/schedule` (Routines)** | 用户设定云端定时 | 云端（claude.ai） | 持久（跨会话） | 每日/每周自动任务 |

---

## 四、`/loop` — 本地定时循环

### 基本语法

```bash
/loop <interval> <prompt-or-command>
```

### 示例

```bash
/loop 1m "tell current time"              # 每 1 分钟报时
/loop 5m "check if CI passed on main"     # 每 5 分钟检查 CI
/loop 10m /simplify                       # 每 10 分钟执行 /simplify skill
/loop 30m "summarize new commits"         # 每 30 分钟总结新提交
/loop 2h "check for security advisories"  # 每 2 小时检查安全公告
```

### 间隔格式

| 格式 | 含义 | 示例 |
|------|------|------|
| `Nm` | 每 N 分钟 | `1m`、`5m`、`30m` |
| `Nh` | 每 N 小时 | `1h`、`2h`、`6h` |
| 无间隔 | AI 自适应（dynamic） | `/loop "check deploy"` |

### 工作原理

```
/loop 5m "check CI"
    │
    ▼
Claude 创建 CronCreate 任务:
  cron: "*/5 * * * *"     ← 每 5 分钟
  prompt: "check CI"      ← 要执行的内容
  recurring: true         ← 重复执行
    │
    ▼
每 5 分钟 Claude 被唤醒:
  → 执行 prompt
  → 输出结果
  → 继续等待下一次
    │
    ▼
直到：会话结束 / 7 天超时 / 用户取消
```

### 限制

| 限制 | 值 | 说明 |
|------|-----|------|
| 最小间隔 | 1 分钟 | cron 最小粒度 |
| 最长运行 | 7 天 | recurring 任务 7 天后自动过期 |
| 存活条件 | 会话存活期间 | 会话结束 = 任务消失 |
| 执行时机 | REPL 空闲时 | 不会打断正在处理的用户请求 |

### 管理命令

```bash
# 在对话中
/loop 5m "task"          # 创建
# 取消：直接告诉 Claude "取消那个定时任务"
# 或 Claude 用 CronDelete 工具删除
```

---

## 五、Dynamic `/loop`（无间隔 — AI 自适应）

```bash
/loop "check if the deploy is ready"    # 无间隔 → AI 自己决定多久检查一次
```

当不指定间隔时，Claude 使用 `ScheduleWakeup` 工具**自行决定**轮询频率：

```
Claude 分析：
  "部署通常需要 8 分钟"
  → 第一次等 270 秒检查（在 cache TTL 内）
  → 如果还没好，等 270 秒再查
  → 如果好了，通知用户并停止

vs 固定 /loop 1m：
  → 每分钟检查一次，前 7 次都是"没好"
  → 浪费 7 次 cache miss 的 token
```

### ScheduleWakeup 的延迟策略

| 延迟 | 场景 | cache 命中？ |
|------|------|:------------:|
| 60-270 秒 | 活跃轮询外部状态 | ✓（cache 5 分钟内） |
| 300-3600 秒 | 无事可做的空闲等待 | ✗（cache miss） |
| 1200-1800 秒 | 推荐的空闲心跳 | ✗ |

**黄金规则**：避免 300 秒（正好 cache miss 但没赚到更长等待时间）。要么 < 270s（保持 cache），要么 > 1200s（amortize cache miss）。

---

## 六、`/schedule` (Routines) — 云端持久定时

### 概念

Routines 是运行在 **claude.ai/code** 云端的定时任务——即使你关掉电脑，任务仍然按时执行。

```bash
/schedule                    # 交互式创建定时任务
/schedule "每天早上审查 PR"   # 带描述创建
```

### 与 /loop 的区别

| | /loop | /schedule (Routines) |
|---|---|---|
| 运行位置 | 本地（你的终端） | 云端（claude.ai） |
| 依赖电脑开机？ | 是 | **否** |
| 生命周期 | 最长 7 天 | 持久（直到删除） |
| 需要 GitHub 连接？ | 否 | 是（用于代码访问） |
| 适合 | 短期监控/轮询 | 每日/每周自动化 |
| 设置方式 | CLI 一行命令 | 对话式交互引导 |
| 查看/管理 | `/tasks` | `claude.ai/code/routines` |

### 典型 Routines

```
每天 9:00 AM — 审查过夜的 PR
每周一 — 总结上周的 commit 并发 Slack
每天 6:00 PM — 检查所有 TODO 标记并报告进度
代码推送后 — 运行安全扫描
```

---

## 七、CronCreate / CronList / CronDelete 工具

这是 `/loop` 底层使用的三个内置工具：

### CronCreate

```javascript
CronCreate({
  cron: "*/5 * * * *",        // 标准 5 字段 cron（用户本地时区）
  prompt: "check CI status",   // 每次触发时执行的 prompt
  recurring: true,             // true=重复, false=一次性
})
```

**Cron 表达式格式**：`分 时 日 月 周`

| 示例 | 含义 |
|------|------|
| `*/5 * * * *` | 每 5 分钟 |
| `0 9 * * 1-5` | 工作日 9:00 |
| `7 * * * *` | 每小时第 7 分钟 |
| `30 14 28 2 *` | 2 月 28 日 14:30（一次性） |

**避免 :00 和 :30**：避免多用户在同一时刻产生 API 请求峰值。

### CronList

```javascript
CronList()   // 列出当前会话所有定时任务
```

### CronDelete

```javascript
CronDelete({ id: "job-id" })   // 取消指定任务
```

---

## 八、一次性提醒 vs 重复任务

| | 一次性（recurring: false） | 重复（recurring: true） |
|---|---|---|
| 用途 | "2 点半提醒我检查部署" | "每 5 分钟检查 CI" |
| cron 写法 | 固定日月时分 | 用 `*/N` 或 `*` |
| 触发后 | 自动删除 | 继续按计划触发 |
| 生命周期 | 触发一次就结束 | 7 天自动过期 |

### 一次性提醒示例

```javascript
// "下午 2:30 提醒我检查部署"
CronCreate({
  cron: "30 14 30 7 *",     // 7月30日 14:30
  prompt: "提醒用户检查部署状态",
  recurring: false,          // 触发一次就删除
})
```

---

## 九、Ralph Wiggum Loop — 长时间自演化循环

Ralph Wiggum 是一种**高级自动化模式**——让 Claude 在一个循环中持续运行、自我评估、自我改进，直到任务完成。

### 与 /loop 的区别

| | /loop | Ralph Wiggum |
|---|---|---|
| 执行模式 | 定时重复同一个 prompt | 每轮根据上轮结果调整行为 |
| 智能程度 | 机械重复 | 自演化（看结果 → 调整策略） |
| 典型时长 | 分钟/小时 | 小时/天 |
| 适合 | 监控/巡检 | 自主构建功能/修复问题 |
| 实现方式 | CronCreate | Plugin + Stop Hook + 自动 resume |

### 工作原理

```
Claude 执行任务
    │
    ▼
Stop Hook 触发
    │ 检查："任务完成了吗？"
    │
    ├─ 否 → 自动 resume 会话，继续下一轮
    │       └─ 根据上轮结果调整策略
    └─ 是 → 停止循环，通知用户
```

### 安装

```bash
claude plugins install ralph-loop
```

---

## 十、实际使用场景

### 场景 1：等待 CI 构建

```bash
/loop 2m "check if CI passed on the current PR. If passed, notify me."
```

### 场景 2：监控部署

```bash
/loop "check if the staging deploy is healthy"  # dynamic — AI 自己决定频率
```

### 场景 3：定期代码清理

```bash
/loop 30m /simplify    # 每 30 分钟执行 /simplify skill
```

### 场景 4：PR 监控

```bash
/loop 10m "check for new comments on PR #123"
```

### 场景 5：长任务进度报告

```bash
/loop 5m "check test suite progress and report percentage complete"
```

### 场景 6：每日云端审查（Routines）

```bash
/schedule "Every morning at 9am, review new PRs and summarize findings"
```

---

## 十一、与其他模块的关系

```
┌─────────────────────────────────────────────────────────────┐
│  定时任务层                                                   │
│                                                             │
│  /loop (CronCreate)     →  定期唤醒 Claude                  │
│  /schedule (Routines)   →  云端持久定时                      │
│  ScheduleWakeup         →  AI 自适应轮询                    │
│  Ralph Wiggum           →  自演化长期循环                    │
│                                                             │
│  触发后执行 ↓                                                │
├─────────────────────────────────────────────────────────────┤
│  执行可以是：                                                │
│  ├─ 简单 prompt（"check CI"）                               │
│  ├─ Skill 调用（/simplify）                                  │
│  ├─ Command 调用（/workflows:xxx）                           │
│  └─ Dynamic Workflow（ultracode 级别的大任务）                │
├─────────────────────────────────────────────────────────────┤
│  监控层：                                                    │
│  Hooks (UserPromptSubmit, Stop) 监控每次 loop 迭代           │
└─────────────────────────────────────────────────────────────┘
```

---

## 十二、Scheduled Tasks 设计最佳实践

| 实践 | 原因 |
|------|------|
| cron 分钟避免 :00 和 :30 | 避免 API 峰值拥堵 |
| 短期监控用 `/loop`，长期用 `/schedule` | 本地任务随会话消亡，不持久 |
| dynamic `/loop`（无间隔）优于固定频率 | AI 自适应减少无效轮询 |
| 轮询外部状态用 < 270s 间隔 | 保持在 prompt cache TTL 内 |
| 空闲心跳用 1200-1800s | 一次 cache miss 换更长等待 |
| 长时间自主任务用 Ralph Wiggum | /loop 只是机械重复，Ralph 能自我改进 |
| 设置 `CLAUDE_CODE_DISABLE_CRON=1` 禁用 | 如果不需要定时任务，减少意外唤醒 |
| 云端 Routines 需要 GitHub 连接 | `/web-setup` 配置 GitHub 权限 |

---

## 十三、限制与注意事项

| 限制 | 说明 |
|------|------|
| 会话级生命周期 | Claude 退出 = 所有 /loop 任务消失 |
| 最长 7 天 | recurring 任务 7 天自动过期 |
| cron 最小粒度 1 分钟 | 不能做秒级轮询 |
| 只在 REPL 空闲时触发 | 不会打断正在处理的请求 |
| 不写入磁盘 | 没有持久化——重启后需重新创建 |
| Routines 需要 claude.ai 账号 | 且需要付费计划 |
| ScheduleWakeup 延迟 [60, 3600] | 运行时会被 clamp 到此范围 |
