"""登录态 Redis 键模型单测（按 login-state-exchange-lifecycle TRD §3）。

锁定：
- 数据键 ``login_state:{tenant}:{user}:{registered_domain}`` per-domain 分桶。
- 索引键 ``login_state_idx:{tenant}:{user}`` 维护该 user 持有的所有 domain。
- 写 / 删数据键时索引自动同步（invariant）。
- 运行键 ``run_binding:{tenant}:{session}`` 跨进程短命，TTL ≤ 15min。
- 密文读写保真（latin-1 round trip）。
"""

from core.tools.utils import login_forward_store as store

TENANT = "t1"
USER = "u1"
DOMAIN_JD = "jd.com"
DOMAIN_EXAMPLE = "example.co.uk"
SESSION = "sess-1"
TOKEN = "raw-user-token"


class FakeRedis:
    """单进程内存 Redis 模拟（get / set / delete / expire），跨调用共享 holder。"""

    def __init__(self, holder: dict):
        self.holder = holder
        self.expirations: dict[str, int] = {}

    def set(self, key, value, ex):
        self.holder[key] = value
        if ex:
            self.expirations[key] = ex

    def get(self, key):
        return self.holder.get(key)

    def delete(self, key):
        self.holder.pop(key, None)

    def expire(self, key, ex):
        self.expirations[key] = ex


class Utf8EncodingRedis(FakeRedis):
    """模拟真实 redis-py 客户端：写入 ``str`` 时按 UTF-8 编码成 bytes 下发。

    ``redis.Redis`` 对 ``str`` 值使用连接的 encoder（默认 UTF-8）编码后才发给服务端。
    任何把二进制密文 ``decode`` 成 ``str`` 再写入的实现在这里都会暴露字节损坏。
    """

    def set(self, key, value, ex):
        if isinstance(value, str):
            value = value.encode("utf-8")
        super().set(key, value, ex)


class TestKeyNames:
    def test_login_state_key_contains_registered_domain(self):
        key = store._login_state_key(TENANT, USER, DOMAIN_JD)
        assert key.startswith(store.LOGIN_STATE_KEY)
        assert TENANT in key
        assert USER in key
        assert DOMAIN_JD in key

    def test_login_state_idx_key_contains_tenant_user(self):
        key = store._login_state_idx_key(TENANT, USER)
        assert key.startswith(store.LOGIN_STATE_IDX_KEY)
        assert TENANT in key
        assert USER in key
        assert DOMAIN_JD not in key

    def test_run_binding_key_contains_tenant_session(self):
        key = store._run_binding_key(TENANT, SESSION)
        assert key.startswith(store.RUN_BINDING_KEY)
        assert TENANT in key
        assert SESSION in key


class TestLoginStateWriteRead:
    def test_round_trip_preserves_ciphertext(self, monkeypatch):
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", FakeRedis(holder))
        blob = b"\x00\xde\xad\xbe\xef\xff"
        store.write_login_state(TENANT, USER, DOMAIN_JD, blob, ttl_seconds=120)
        read = store.read_login_state(TENANT, USER, DOMAIN_JD)
        assert read == blob

    def test_round_trip_survives_utf8_encoding_client(self, monkeypatch):
        """回归：Redis 客户端对 ``str`` 用 UTF-8 编码，密文必须原样存取。

        AES-GCM 密文必然含 ≥0x80 字节；若写入前 ``decode("latin-1")``，客户端会把这些
        字符重新编码成多字节 UTF-8（``0x80`` → ``0xC2 0x80``），读回即损坏，导致
        playback 永远解不开。写入必须直接下发 bytes。
        """
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", Utf8EncodingRedis(holder))
        blob = bytes(range(256))  # 覆盖全部字节值，含大量 ≥0x80
        store.write_login_state(TENANT, USER, DOMAIN_JD, blob, ttl_seconds=120)
        assert store.read_login_state(TENANT, USER, DOMAIN_JD) == blob

    def test_high_bytes_are_not_expanded(self, monkeypatch):
        """钉死存储形态：写入 Redis 的值不得因编码而从 N 字节膨胀到 >N 字节。"""
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", Utf8EncodingRedis(holder))
        blob = b"\x80\x81\xfe\xff"
        store.write_login_state(TENANT, USER, DOMAIN_JD, blob, ttl_seconds=120)
        stored = holder[store._login_state_key(TENANT, USER, DOMAIN_JD)]
        assert len(stored) == len(blob)
        assert stored == blob

    def test_write_registers_domain_in_idx(self, monkeypatch):
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", FakeRedis(holder))
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"x", ttl_seconds=60)
        store.write_login_state(TENANT, USER, DOMAIN_EXAMPLE, b"y", ttl_seconds=60)
        idx = store.read_login_state_domains(TENANT, USER)
        assert set(idx) == {DOMAIN_JD, DOMAIN_EXAMPLE}

    def test_idx_write_same_domain_twice_is_idempotent(self, monkeypatch):
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", FakeRedis(holder))
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"a", ttl_seconds=60)
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"b", ttl_seconds=60)
        assert store.read_login_state_domains(TENANT, USER) == [DOMAIN_JD]

    def test_read_returns_none_when_absent(self, monkeypatch):
        monkeypatch.setattr(store, "redis_client", FakeRedis({}))
        assert store.read_login_state(TENANT, USER, DOMAIN_JD) is None

    def test_ttl_respects_caller_value(self, monkeypatch):
        holder: dict = {}
        fake = FakeRedis(holder)
        monkeypatch.setattr(store, "redis_client", fake)
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"x", ttl_seconds=120)
        key = store._login_state_key(TENANT, USER, DOMAIN_JD)
        assert fake.expirations[key] == 120

    def test_ttl_capped_by_max(self, monkeypatch):
        holder: dict = {}
        fake = FakeRedis(holder)
        monkeypatch.setattr(store, "redis_client", fake)
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"x", ttl_seconds=999 * 24 * 3600)
        key = store._login_state_key(TENANT, USER, DOMAIN_JD)
        assert fake.expirations[key] == store.LOGIN_STATE_MAX_TTL_SECONDS


class TestLoginStateDelete:
    def test_delete_removes_key_and_idx_entry(self, monkeypatch):
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", FakeRedis(holder))
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"x", ttl_seconds=60)
        store.write_login_state(TENANT, USER, DOMAIN_EXAMPLE, b"y", ttl_seconds=60)
        store.delete_login_state(TENANT, USER, DOMAIN_JD)
        assert store.read_login_state(TENANT, USER, DOMAIN_JD) is None
        assert store.read_login_state_domains(TENANT, USER) == [DOMAIN_EXAMPLE]

    def test_delete_last_domain_drops_idx_key(self, monkeypatch):
        holder: dict = {}
        monkeypatch.setattr(store, "redis_client", FakeRedis(holder))
        store.write_login_state(TENANT, USER, DOMAIN_JD, b"x", ttl_seconds=60)
        store.delete_login_state(TENANT, USER, DOMAIN_JD)
        idx_key = store._login_state_idx_key(TENANT, USER)
        assert idx_key not in holder


class TestRunBinding:
    def test_round_trip(self, monkeypatch):
        monkeypatch.setattr(store, "redis_client", FakeRedis({}))
        store.write_run_binding(TENANT, SESSION, TOKEN, cookies={"sid": "ck"}, ttl_seconds=600)
        rb = store.read_run_binding(TENANT, SESSION)
        assert rb is not None
        assert rb["user_token"] == TOKEN
        assert rb["cookies"] == {"sid": "ck"}

    def test_ttl_capped_at_max(self, monkeypatch):
        holder: dict = {}
        fake = FakeRedis(holder)
        monkeypatch.setattr(store, "redis_client", fake)
        store.write_run_binding(TENANT, SESSION, TOKEN, ttl_seconds=99999)
        key = store._run_binding_key(TENANT, SESSION)
        assert fake.expirations[key] == store.RUN_BINDING_MAX_TTL_SECONDS

    def test_optional_instance_id_and_generation(self, monkeypatch):
        monkeypatch.setattr(store, "redis_client", FakeRedis({}))
        store.write_run_binding(TENANT, SESSION, TOKEN, instance_id="i-1", generation=3)
        rb = store.read_run_binding(TENANT, SESSION)
        assert rb is not None
        assert rb["instance_id"] == "i-1"
        assert rb["generation"] == 3

    def test_delete_then_read_none(self, monkeypatch):
        monkeypatch.setattr(store, "redis_client", FakeRedis({}))
        store.write_run_binding(TENANT, SESSION, TOKEN)
        assert store.read_run_binding(TENANT, SESSION) is not None
        store.delete_run_binding(TENANT, SESSION)
        assert store.read_run_binding(TENANT, SESSION) is None


class TestComputeTtl:
    def test_returns_seconds_until_earliest_expiry(self, monkeypatch):
        # 冻结 now 以让断言稳定
        fixed_now = 1_730_000_000
        items = [
            {"expires_at": fixed_now + 100},
            {"expires_at": fixed_now + 30},  # 最早
            {"expires_at": fixed_now + 200},
        ]
        assert store.compute_login_state_ttl_seconds(items, now=fixed_now) == 30

    def test_empty_list_returns_zero(self):
        assert store.compute_login_state_ttl_seconds([]) == 0

    def test_all_expired_returns_zero(self):
        fixed_now = 1_730_000_000
        items = [{"expires_at": fixed_now - 10}, {"expires_at": fixed_now - 20}]
        assert store.compute_login_state_ttl_seconds(items, now=fixed_now) == 0
