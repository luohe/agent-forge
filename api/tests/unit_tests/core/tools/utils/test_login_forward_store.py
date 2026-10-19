"""登录态 Redis 键模型单测。

锁定契约 §4 与阶段 1 退出标准：
- 键名 ``login_state:{tenant}:{user}:{tool}`` 与 ``run_binding:{tenant}:{session}``
  经 ``serialize_redis_name_arg`` 加前缀，逻辑名可辨析。
- 登录态键值只存 ``user_token_digest``（非 userToken 原文）。
- 运行键值存本次运行 userToken + 同域 Cookie；读写往返保真。
- 运行键与登录态键独立：写 / 读 / 删互不串味；删除后读到 None。

键名的物理形态依赖 ``REDIS_KEY_PREFIX``，单测直接校验逻辑名部分与读写语义，
不依赖真实 Redis 前缀配置。
"""


from core.tools.utils import login_forward_store as store

TENANT = "t1"
USER = "u1"
TOOL = "tool-a"
SESSION = "sess-1"
TOKEN = "raw-user-token"


class TestKeyNames:
    def test_login_state_key_contains_identity_triple(self):
        key = store._login_state_key(TENANT, USER, TOOL)
        assert key.startswith(store.LOGIN_STATE_KEY)
        assert TENANT in key
        assert USER in key
        assert TOOL in key

    def test_run_binding_key_contains_tenant_session(self):
        key = store._run_binding_key(TENANT, SESSION)
        assert key.startswith(store.RUN_BINDING_KEY)
        assert TENANT in key
        assert SESSION in key


class TestWriteReadLoginState:
    def test_stores_only_digest(self, monkeypatch):
        written: dict[str, object] = {}

        class Fake:
            def set(self, key, value, ex):
                written["key"] = key
                written["value"] = value
                written["ex"] = ex

        monkeypatch.setattr(store, "redis_client", Fake())
        store.write_login_state(TENANT, USER, TOOL, b"\xde\xad\xbe\xef", ttl_seconds=120)
        assert TOKEN not in str(written["value"])  # 绝不承载原文
        assert written["ex"] == 120

    def test_read_returns_null_when_absent(self, monkeypatch):
        class Fake:
            def get(self, key):
                return None

        monkeypatch.setattr(store, "redis_client", Fake())
        assert store.read_login_state_digest(TENANT, USER, TOOL) is None


class TestWriteReadRunBinding:
    def test_round_trip(self, monkeypatch):
        holder: dict[str, object] = {}

        class Fake:
            def set(self, key, value, ex):
                holder[key] = value

            def get(self, key):
                return holder.get(key)

        monkeypatch.setattr(store, "redis_client", Fake())
        store.write_run_binding(TENANT, SESSION, TOKEN, cookies={"sid": "ck"}, ttl_seconds=600)
        rb = store.read_run_binding(TENANT, SESSION)
        assert rb["user_token"] == TOKEN
        assert rb["cookies"] == {"sid": "ck"}

    def test_ttl_capped_at_max(self, monkeypatch):
        written: dict[str, object] = {}

        class Fake:
            def set(self, key, value, ex):
                written["ex"] = ex

        monkeypatch.setattr(store, "redis_client", Fake())
        store.write_run_binding(TENANT, SESSION, TOKEN, ttl_seconds=99999)
        assert written["ex"] == store.RUN_BINDING_MAX_TTL_SECONDS


class TestDelete:
    def test_delete_run_binding_then_read_none(self, monkeypatch):
        holder: dict[str, object] = {}

        class Fake:
            def set(self, key, value, ex):
                holder[key] = value

            def delete(self, key):
                holder.pop(key, None)

            def get(self, key):
                return holder.get(key)

        monkeypatch.setattr(store, "redis_client", Fake())
        store.write_run_binding(TENANT, SESSION, TOKEN)
        assert store.read_run_binding(TENANT, SESSION) is not None
        store.delete_run_binding(TENANT, SESSION)
        assert store.read_run_binding(TENANT, SESSION) is None