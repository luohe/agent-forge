# Claude Agent SDK Client 迁移术语

> 状态: 已确认 | 日期: 2026-08-16

**Agent Session** — 一个用户与 Agent 的长期 Claude 会话。PostgreSQL 仅保存权限索引、标题、存储引用、状态和有限诊断；完整交互在 Shared Session Store。Not to be confused with: SDK Session ID、Dify Conversation、每条输入的 Turn。

**Shared Session Store** — 由 Claude Agent SDK `SessionStore` Adapter 接入 Dify Storage 的共享持久存储。保存主 Session 和子 Agent 的 Transcript entries；按 `project_key + session_id + subpath` 组织，业务代码不解析内部格式。与 Workspace 分离：一个 Workspace 可有多个 Session Transcript。Not to be confused with: Workspace（项目文件和 .claude/ 配置）、Worker 本地临时 materialization。

**Workspace** — Agent App 的工作目录（cwd），通过 `ClaudeAgentOptions.cwd` 指定。包含项目文件、用户上传、.claude/ 中的 Skills/Rules/Agents/Commands 配置。跨 Session 共享，生命周期绑定 App。Not to be confused with: SessionStore（对话 Transcript）、安全沙箱。

**Session Runner** — Worker 内按需创建的单 Session asyncio Actor，独占一个 `ClaudeSDKClient`，持续消费输入并读取输出。空闲 5 分钟后 disconnect，但不删除 Session；下一次由任意 Worker 从 Shared Session Store 恢复。Not to be confused with: Agent Worker 进程、永久在线 Session。

**Run** — Claude SDK 从处理输入开始到相应 `ResultMessage` 的输出阶段。多条 mid-turn 用户消息可属于同一 Run；Run 不创建 PostgreSQL 记录。Not to be confused with: Agent Session、Turn。

**Turn** — 一条用户输入及其关联输出的瞬时单元；`client_message_id`/SDK UUID 用于 Redis、Transcript 与前端关联，不创建 per-turn PostgreSQL 记录。Not to be confused with: Run、Agent Session。

**Session Wakeup Stream** — 全局 Redis Stream `agent:session:wakeup:v1`，只携带 `session_id`，通知 Consumer Group 确保该 Session 有健康 Runner。允许重复 Wakeup，由 owner generation 幂等接管。Not to be confused with: Session Input Stream。

**Session Input Stream** — 每个 Session 的 Redis Stream `agent:session:input:{session_id}`，按 sequence 保存短文本、文件引用和 Stop。短文本 UTF-8 上限 64KiB；文件先存 Dify Storage；消息成功交给 SDK 后 XACK；文本阶段接受偶发重复。Not to be confused with: Wakeup Stream、Event Stream。

**Event Stream** — 每个 Session 的短期 Redis Stream `stream:agent:session:{session_id}`，承载 `message`、`message_end`、`error` 在线 SSE 事件。Not to be confused with: Shared Session Store（完整历史）。

**Owner Generation** — Session Runner 每次成功接管 Session 时递增的 fencing token。旧 generation 的迟到状态或输出必须拒绝。Not to be confused with: SDK Session ID、模型重试次数。

**Client Message ID** — 浏览器为每条普通消息或 Stop 生成的 UUID，仅用于前端关联、日志诊断和未来幂等升级；文本 MVP 不承诺执行去重。Not to be confused with: Session ID、Redis Stream entry ID。

**Session Title** — PostgreSQL 中的用户可控短标题，默认取首条输入前 100 Unicode 字符并归一化。用于最低限度识别，不是审计正文或 Resume 上下文。

**Claude Agent SDK Runtime** — 基于 `claude-agent-sdk==0.2.139`（bundled Claude CLI 2.1.233）的外层 Adapter，隐藏 Streaming Input、消息映射、Stop/interrupt、SessionStore 和 SDK Runtime 生命周期。Not to be confused with: SDK 内部 Claude Code Runtime、Agent Session。
