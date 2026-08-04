# Claude Code Ultracode 完整指南

## 一、什么是 Ultracode

Ultracode = **Claude Code 的"全力以赴"模式**。它将 xhigh 推理深度与 Dynamic Workflow 自动编排结合——让 Claude 对每个实质性任务自动设计并执行多代理工作流，最大化结果的彻底性和正确性，不计 token 成本。

> Ultracode 是"涡轮按钮"——按下后引擎（Dynamic Workflows）自动切换到最大功率运行，不需要你手动编写 workflow 脚本。

| | Ultracode | 手动 Workflow | 普通 effort (high) |
|---|---|---|---|
| 谁编排 | Claude 自动设计 | 你手写脚本 | 不编排（单 Agent） |
| 多代理？ | 自动决定是否 fan-out | 你显式控制 | 否 |
| 推理深度 | xhigh（最深） | 继承会话设置 | high |
| Token 成本 | 不设上限 | 可用 budget 控制 | 正常 |
| 适合 | "不计代价做到最好" | "精确控制编排流程" | 日常任务 |

---

## 二、Ultracode 与 Dynamic Workflows 的关系

```
┌─────────────────────────────────────────────────────────┐
│  Effort 级别体系                                         │
│                                                         │
│  low → medium → high → xhigh → ultracode               │
│   │       │       │      │         │                    │
│   │       │       │      │         ├─ xhigh 推理深度    │
│   │       │       │      │         └─ + 自动 Workflow   │
│   │       │       │      └─ 最深推理（无 Workflow）      │
│   │       │       └─ 默认（Opus 4.8/5）                 │
│   │       └─ 适中                                       │
│   └─ 最浅（快但粗糙）                                    │
│                                                         │
│  ultracode = xhigh reasoning + auto workflow enabled    │
└─────────────────────────────────────────────────────────┘
```

**关键公式**：

```
ultracode = xhigh effort + workflowAutoTrigger
```

ultracode 不是独立系统——它是 effort level 的最高档，额外启用了"Claude 自动使用 Workflow 工具"的行为。

---

## 三、触发方式

| 方式 | 命令 | 持续时间 |
|------|------|----------|
| **prompt 关键词** | 在任何消息中包含 `ultracode` | 该 turn |
| **effort 命令** | `/effort ultracode` | 会话级 |
| **settings 配置** | `"effortLevel": "ultracode"` | 跨会话（persist） |
| **CLI 启动** | `--effort ultracode` 或 `--settings '{"ultracode":true}'` | 本次会话 |
| **SDK 参数** | `effort: 'ultracode'` | 程序控制 |

### prompt 关键词触发

```
用户：ultracode 帮我彻底审查 src/ 目录的安全性

Claude 行为：
  1. 检测到 "ultracode" 关键词
  2. 自动将 effort 提升到 xhigh
  3. 自动评估是否需要 workflow
  4. 设计并执行多代理编排方案
```

### 关键词可以禁用

```json
// settings.json
{
  "workflowKeywordTriggerEnabled": false   // 禁用关键词触发
}
```

禁用后，只能通过 `/effort ultracode` 或 settings 显式启用。

---

## 四、Ultracode 模式下的行为变化

### 启用前（effort: high）

```
用户："审查这个 PR 的安全性"

Claude：
  → 单独读代码
  → 一次性给出审查结果
  → 可能遗漏边角情况
```

### 启用后（effort: ultracode）

```
用户："审查这个 PR 的安全性"

Claude：
  → 自动设计 workflow 方案
  → 生成多代理编排脚本：
    ├─ Agent 1: 审查注入漏洞
    ├─ Agent 2: 审查认证逻辑
    ├─ Agent 3: 审查数据泄露
    ├─ Agent 4: 审查依赖安全
    └─ Agent 5-8: 对抗验证每个发现
  → 执行 workflow
  → 汇总确认后的发现
```

### 什么任务会触发 workflow

| 触发 Workflow | 不触发 Workflow |
|---|---|
| "彻底审查代码安全" | "帮我改个 typo" |
| "找出所有性能瓶颈" | "这行代码什么意思" |
| "设计 auth 系统方案" | "运行测试" |
| "重构整个模块" | "加一行 console.log" |
| 任何"实质性"任务 | 简单对话/琐碎修改 |

Claude 自己判断任务是否"实质性"——简单任务即使在 ultracode 模式下也不会无谓地 fan-out。

---

## 五、Effort Level 完整体系

| 等级 | 推理深度 | 自动 Workflow | 支持的模型 | 适合 |
|------|:--------:|:------------:|-----------|------|
| **low** | 浅 | ✗ | Opus/Sonnet 4.6+ | 快速琐碎任务 |
| **medium** | 适中 | ✗ | Opus/Sonnet 4.6+ | 日常一般任务 |
| **high** | 深 | ✗ | Opus/Sonnet 4.6+（默认） | 大多数开发工作 |
| **xhigh** | 最深 | ✗ | Opus 4.7/4.8/5 | 复杂推理/架构设计 |
| **max** | 最深 | ✗ | Opus 4.6 only（旧） | 已被 xhigh 取代 |
| **ultracode** | 最深(xhigh) | **✓ 自动** | Opus 4.8/5 | 不计代价做到极致 |

### 切换方式

```bash
# 交互式
/effort low          # 快速模式
/effort high         # 日常模式
/effort xhigh        # 深度推理
/effort ultracode    # 全力以赴 + 自动编排

# 持久化
# settings.json
{ "effortLevel": "high" }    # 跨会话默认
```

### 环境变量

```bash
# 强制设定（优先级高于 /effort 和 settings）
export CLAUDE_CODE_EFFORT_LEVEL=ultracode

# 只读（Hook/Bash 子进程可读取当前 effort）
echo $CLAUDE_EFFORT    # → "ultracode"
```

---

## 六、Ultracode vs 手动 Workflow

| 维度 | Ultracode（自动） | 手动 Workflow（脚本） |
|------|-------------------|---------------------|
| 控制粒度 | Claude 自行决定 | 你精确编排每个步骤 |
| 可预测性 | 低（每次可能不同方案） | 高（脚本确定性执行） |
| 适合场景 | ad-hoc 探索性任务 | 重复执行的标准流程 |
| 成本控制 | 无上限 | `budget.remaining()` 可控 |
| 可保存复用 | 否（每次新设计） | 是（`.claude/workflows/`） |
| 需要编程 | 否 | 是（JavaScript 脚本） |

**选择建议**：

```
这个任务是...
├─ 一次性探索？ → ultracode（让 Claude 自己设计方案）
├─ 反复执行的标准流程？ → 手动 Workflow 脚本
└─ 需要精确控制代理数/模型/步骤？ → 手动 Workflow 脚本
```

---

## 七、Ultra 家族对比

Claude Code 有三个 "Ultra" 级能力：

| | Ultracode | Ultrareview | Ultraplan |
|---|---|---|---|
| 是什么 | 通用"全力以赴"模式 | 专用深度代码审查 | 专用深度计划生成 |
| 触发方式 | `/effort ultracode` 或关键词 | `/code-review ultra` | `/ultraplan` |
| 范围 | 任何任务 | 仅代码审查 | 仅实现计划 |
| 运行位置 | 本地 | 云端沙箱 | 云端 |
| 输出 | 任务结果 | 审查报告（findings） | 实现方案 + 浏览器查看 |
| 计费 | token 用量 | 3 次免费/月，之后 credits | token 用量 |
| 本质 | effort level + auto workflow | 预设的审查 workflow | 预设的计划 workflow |

**关系**：Ultrareview 和 Ultraplan 是特化版——它们内部使用类似 Dynamic Workflow 的编排，但针对特定任务预设了最佳方案，不需要用户或 Claude 临时设计。

---

## 八、成本考量

### Ultracode 为什么贵

```
普通 high effort:
  1 Agent × 1 次推理 = 基础成本

Ultracode:
  Claude 设计 workflow（消耗推理 token）
  + N 个并行 Agent × 各自独立推理
  + 验证 Agent × 对抗检查
  + 汇总 Agent × 综合结论
  = 基础成本 × 5-20 倍
```

### 什么时候值得

| 值得用 Ultracode | 不值得 |
|---|---|
| 安全审计（遗漏代价极高） | 修 typo |
| 大规模重构（错误代价高） | 加一行日志 |
| 技术方案选型（影响长远） | 简单 bug fix |
| 面试题/竞赛题（追求最优） | 日常 CRUD |
| 文档全面性审查 | 写一个 commit message |

---

## 九、配合其他模块使用

### Ultracode + Permission Mode

```bash
# 最大自主度（沙箱环境）
claude --effort ultracode --permission-mode auto

# 安全审查模式（只读分析）
claude --effort ultracode --permission-mode plan
```

### Ultracode + 自定义 Agent

ultracode 模式下，Claude 设计的 workflow 可以调用你定义的自定义 Agent：

```yaml
# .claude/agents/security-expert.md
---
name: security-expert
description: Deep security analysis agent
model: opus
skills: [owasp-top-10, cve-scanner]
---
```

ultracode 中 Claude 可能会在自动生成的 workflow 中使用 `agentType: 'security-expert'`。

### Ultracode + Budget（SDK/print mode）

```bash
# 设置上限防止失控
claude -p --effort ultracode --max-budget-usd 10 "Audit this codebase"
```

---

## 十、最佳实践

| 实践 | 原因 |
|------|------|
| 日常开发不要常开 ultracode | 大部分任务 high/xhigh 足够，ultracode 成本 5-20x |
| 关键任务才用 ultracode | 安全审计、架构设计、大规模重构 |
| 用 `/effort ultracode` 而非永久 settings | 避免忘记关闭持续烧钱 |
| 配合 `--max-budget-usd` 使用 | 在 -p mode 中设上限 |
| 简单任务加 ultracode 不会更好 | Claude 会判断不需要 workflow 直接执行 |
| 如果想精确控制用手动 Workflow | ultracode 的方案每次可能不同 |
| `workflowKeywordTriggerEnabled: false` 防误触 | 避免 prompt 中偶然出现 "ultracode" 一词触发 |

---

## 十一、Ultracode 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────────┐
│  Effort Level 控制层                                         │
│                                                             │
│  low ← medium ← high ← xhigh ← ultracode                  │
│                                      │                      │
│                                      ├─ xhigh reasoning     │
│                                      └─ auto Workflow ──┐   │
│                                                         │   │
├─────────────────────────────────────────────────────────┤   │
│  Dynamic Workflows 引擎                                  │   │
│                                                         │   │
│  ┌─ agent() ──┐                                        ←┘   │
│  ├─ parallel()│  ← Claude 自动设计编排方案                    │
│  ├─ pipeline()│                                              │
│  └─ phase()   │                                              │
├──────────────────────────────────────────────────────────────┤
│  执行层: Agents + Skills + MCP + LSP                         │
├──────────────────────────────────────────────────────────────┤
│  配置层: Settings + Rules + Memory                           │
├──────────────────────────────────────────────────────────────┤
│  监控层: Hooks                                               │
└──────────────────────────────────────────────────────────────┘
```

Ultracode 是最顶层的"油门"——它把 effort 推到最高，同时自动激活下层的 Workflow 引擎。下层的所有模块（Agents/Skills/MCP/Hooks/Settings）都照常工作，只是被更强力地驱动。
