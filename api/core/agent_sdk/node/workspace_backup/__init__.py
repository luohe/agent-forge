"""Node-side Agent Workspace disaster backup (agent-workspace-backup, B1).

Snapshots each App's ``workspace/`` + ``claude/`` under
``{apps_root}/{role}/{app_id}`` into a streamed ``.tar.zst`` uploaded to the
existing JD Cloud OSS bucket (ADR D2 — the ``JDCloudOSSStorage`` boto3 client is
reused, no new object store), and restores those archives back onto the node
with JSONL tail-truncation repair (FR-5) and an atomic rename swap.

Modules:
- ``oss`` — logical/physical key conversion + put/download/list/delete on the
  existing storage client.
- ``snapshot`` — pack + upload, retention cleanup.
- ``restore`` — download, extract, repair, atomic swap.
- ``scheduler`` — :class:`WorkspaceBackupService`: shared per-(app, role)
  in-flight registry, manual snapshot/restore entry points used by the HTTP
  surface, and the periodic asyncio snapshot loop.
"""
