"""RedisBackupProgressRecorder: callable protocol + throttling + clear."""

import json

from core.agent_sdk.node.workspace_backup.progress import RedisBackupProgressRecorder


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, tuple[str, int | None]] = {}

    def set(self, key, value, ex=None):
        self.store[key] = (value, ex)

    def delete(self, key):
        self.store.pop(key, None)


def test_recorder_is_callable_and_throttles(tmp_path) -> None:
    redis = _FakeRedis()
    rec = RedisBackupProgressRecorder(redis, node_id="n1", app_id="a1", role="preview")

    # 作为 callable 调用(协议对齐)——这是生产 bug 的回归锁
    rec("pack", 50, 100)
    rec("upload", 100, 100)  # 0.5s 内节流, 不覆盖

    key = "agent:node:backup:progress:n1:a1:preview"
    assert key in redis.store
    payload = json.loads(redis.store[key][0])
    assert payload["phase"] == "pack"
    assert payload["done_bytes"] == 50
    assert payload["total_bytes"] == 100
    assert redis.store[key][1] is not None  # TTL 已设

    rec.clear()
    assert key not in redis.store
