# AgentForge

AgentForge 将 Claude Code 的核心能力以多租户 Web 服务形态交付给团队和企业用户，使 Agent 能自主推理、工具调用并流式返回结果。

## Language

### Agent Authoring

**Agent App**:
A configured agent application that users create, edit, and publish. Represents the "what this agent does" blueprint. Backed by `App(mode=AGENT)` + `Agent(source=AGENT_APP)` 1:1 binding.
_Avoid_: Bot, assistant, chatbot

**Soul Config**:
The immutable behavioral blueprint of an Agent — system prompt, model, effort, tool permissions, and SDK parameters. Stored as JSON in `AgentConfigSnapshot.config_snapshot`.
_Avoid_: Settings, preferences, profile

**Config Snapshot**:
A frozen copy of Soul Config captured at session creation time, ensuring reproducibility regardless of later edits. One `Agent` can have many snapshots (versioned).
_Avoid_: Version (user-facing publishing concept), revision (audit concept)

**SDK Config**:
The Claude Agent SDK-specific runtime parameter subset within Soul Config: max_turns, effort, permission_mode, allowed/disallowed tools.
_Avoid_: Runtime config (too broad)

**Workspace**:
The file system sandbox for an Agent App at `/data/workspaces/{app_id}/`. All sessions of the same App share one workspace. Lifecycle bound to the App.
_Avoid_: Sandbox (security concept), environment (too broad), project directory (IDE concept)

### Agent Execution

**Task**:
A unit of work dispatched from Flask to the Worker — "execute this user message within this session context." Transient (Redis list payload); lives only until completion or failure.
_Avoid_: Job (Celery concept), request (HTTP concept), command (CLI concept)

**Session**:
A running Agent instance backed by a single Claude CLI subprocess. Holds in-memory conversation state; can be resumed after disconnect via `backend_run_id`.
_Avoid_: Connection (network concept), process (implementation detail), instance (too broad)

**Worker**:
The asyncio process that consumes Tasks from a Redis queue and manages subprocess lifecycle. Isolated from Flask/gevent.
_Avoid_: Consumer (too broad), executor (Java concept), runner (test concept)

**Event**:
A streaming notification emitted during Agent execution. Six types: message, tool_call, tool_result, thinking, error, message_end.
_Avoid_: Notification (push concept), signal (OS concept), callback (programming concept)

**Stop Signal**:
A Redis key that signals a running Task to terminate. Set by Flask on user request; polled by Worker every 1s.
_Avoid_: Cancel (implies recoverable), abort (implies data loss), kill (implies immediate)

### Conversation

**Conversation**:
A multi-turn dialogue thread between one user and one Agent App. Spans multiple messages and potentially multiple sessions (via resume).
_Avoid_: Chat (colloquial), thread (programming concept), dialog (UI concept)

**Message**:
A single exchange unit — either user input (query) or agent response (answer). The atomic persistence unit of conversation history.
_Avoid_: Turn (implies bidirectional), exchange (implies synchronous), utterance (NLP concept)

**Agent Thought**:
A tool invocation record within one Message. Contains tool_name, tool_input, and observation (output, truncated to 32KB).
_Avoid_: Step (workflow concept), action (UI concept)

### Platform Infrastructure

**Broadcast Channel**:
The Redis Streams-based event delivery mechanism. Worker publishes Events via XADD; Flask consumes via `stream_topic_events()` and relays as SSE.
_Avoid_: Event bus (implies decoupled bus), message queue (implies queue semantics), pub/sub (different Redis mechanism)
