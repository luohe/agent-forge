"""登录态转发域工具单测（TRD §4 锁定）。

锁定不变量：
- ``registered_domain`` 用 PSL 计算（eTLD+1），不识别 `co.uk` / `github.io` 之类常见例外。
- ``cookie_domain_match`` 严格按 RFC 6265 §5.1.3 域匹配。
- ``cookie_path_match`` 严格按 RFC 6265 §5.1.4 路径匹配。
- ``parse_set_cookie`` 把 Set-Cookie 头转成内部结构，Host-Only 时 ``host_only=True``。
- ``playback_sort`` 按 path 长 / host_only / created_at 排序输出。
"""

import time

from core.tools.utils.login_forward_domain import (
    cookie_domain_match,
    cookie_path_match,
    parse_set_cookie,
    playback_sort,
    registered_domain,
)


class TestRegisteredDomain:
    def test_simple_second_level(self):
        assert registered_domain("login.jd.com") == "jd.com"

    def test_deep_subdomain_collapses_to_registered(self):
        assert registered_domain("deep.sub.logistics.jd.com") == "jd.com"
        assert registered_domain("a.b.c.d.example.com") == "example.com"

    def test_co_uk_public_suffix(self):
        # PSL：co.uk 本身是公共后缀，eTLD+1 = example.co.uk
        assert registered_domain("api.example.co.uk") == "example.co.uk"
        assert registered_domain("deep.sub.example.co.uk") == "example.co.uk"

    def test_github_io_private_suffix(self):
        # github.io 是 PSL 私域
        assert registered_domain("user.github.io") == "user.github.io"
        assert registered_domain("deep.user.github.io") == "user.github.io"

    def test_host_only(self):
        assert registered_domain("jd.com") == "jd.com"

    def test_empty_or_invalid(self):
        assert registered_domain("") == ""
        assert registered_domain("   ") == ""

    def test_case_insensitive(self):
        assert registered_domain("LOGIN.JD.COM") == "jd.com"


class TestCookieDomainMatch:
    def test_dot_prefixed_matches_subdomains(self):
        assert cookie_domain_match(".jd.com", "jd.com") is True
        assert cookie_domain_match(".jd.com", "api.jd.com") is True
        assert cookie_domain_match(".jd.com", "deep.sub.jd.com") is True

    def test_dot_prefixed_does_not_match_siblings(self):
        assert cookie_domain_match(".logistics.jd.com", "login.jd.com") is False
        assert cookie_domain_match(".logistics.jd.com", "jd.com") is False

    def test_dot_prefixed_matches_own_subdomain(self):
        assert cookie_domain_match(".logistics.jd.com", "api.logistics.jd.com") is True
        assert cookie_domain_match(".logistics.jd.com", "deep.api.logistics.jd.com") is True

    def test_exact_host_matches_itself(self):
        assert cookie_domain_match("login.jd.com", "login.jd.com") is True

    def test_exact_host_does_not_match_subdomain(self):
        # RFC 6265 5.1.3：cookie domain 不带点前缀时，仍允许子域（"domain-match"语义）
        # 注意：这是 RFC 行为，不是 Host-Only 限制——Host-Only 在调用方用 host_only 字段把关
        assert cookie_domain_match("login.jd.com", "api.login.jd.com") is True

    def test_cross_domain_misses(self):
        assert cookie_domain_match(".jd.com", "example.com") is False
        assert cookie_domain_match(".jd.com", "fakejd.com") is False
        # 关键：后缀匹配必须以 "." 接，"ajd.com" 不能匹配 ".jd.com"
        assert cookie_domain_match("jd.com", "ajd.com") is False

    def test_empty_or_none_returns_false(self):
        assert cookie_domain_match("", "jd.com") is False
        assert cookie_domain_match(".jd.com", "") is False

    def test_case_insensitive(self):
        assert cookie_domain_match(".JD.COM", "login.jd.com") is True
        assert cookie_domain_match(".jd.com", "LOGIN.JD.COM") is True


class TestCookiePathMatch:
    def test_root_matches_all(self):
        assert cookie_path_match("/", "/anything") is True
        assert cookie_path_match("/", "/api/users") is True
        assert cookie_path_match("/", "/") is True

    def test_exact_match(self):
        assert cookie_path_match("/api", "/api") is True

    def test_path_prefix_matches_subdirectory(self):
        assert cookie_path_match("/api", "/api/users") is True
        assert cookie_path_match("/api", "/api/v2/orders") is True

    def test_path_prefix_without_slash_boundary_does_not_match(self):
        # RFC：/api 不能匹配 /apis（必须 path 后有 / 边界）
        assert cookie_path_match("/api", "/apis") is False
        assert cookie_path_match("/api", "/apixyz") is False

    def test_trailing_slash_in_cookie_path(self):
        assert cookie_path_match("/api/", "/api/users") is True

    def test_longer_target_must_be_deeper(self):
        assert cookie_path_match("/api/users", "/api") is False

    def test_empty_cookie_path_treated_as_root(self):
        assert cookie_path_match("", "/anything") is True

    def test_target_path_normalized(self):
        assert cookie_path_match("/", "api") is True  # 无前导斜杠会被补上
        assert cookie_path_match("/api", "api/users") is True


class TestParseSetCookie:
    def test_basic_cookie_with_domain_and_path(self):
        result = parse_set_cookie("sid=v1; Domain=.jd.com; Path=/api; Secure; HttpOnly", "login.jd.com")
        assert result is not None
        assert result["name"] == "sid"
        assert result["value"] == "v1"
        assert result["domain"] == ".jd.com"
        assert result["path"] == "/api"
        assert result["host_only"] is False
        assert result["secure"] is True
        assert result["http_only"] is True
        assert result["source_host"] == "login.jd.com"

    def test_no_domain_makes_host_only(self):
        result = parse_set_cookie("sid=v2; Path=/", "login.jd.com")
        assert result is not None
        assert result["domain"] == "login.jd.com"  # 兜底为 source_host
        assert result["host_only"] is True

    def test_max_age_beats_expires(self):
        result = parse_set_cookie(
            "sid=v1; Max-Age=3600; Expires=Thu, 01 Jan 1970 00:00:00 GMT",
            "login.jd.com",
        )
        assert result is not None
        # Max-Age=3600 应覆盖 Expires=已过期
        assert result["expires_at"] > int(time.time())

    def test_expires_used_when_max_age_absent(self):
        result = parse_set_cookie(
            "sid=v1; Expires=Thu, 01 Jan 2099 00:00:00 GMT",
            "login.jd.com",
        )
        assert result is not None
        # 2099 应远大于当前
        assert result["expires_at"] > int(time.time()) + 365 * 24 * 3600

    def test_session_cookie_returns_zero_expiry(self):
        # 无 Max-Age / Expires
        result = parse_set_cookie("sid=v1; Path=/", "login.jd.com")
        assert result is not None
        assert result["expires_at"] == 0

    def test_expired_max_age_returns_zero(self):
        result = parse_set_cookie("sid=v1; Max-Age=0", "login.jd.com")
        assert result is not None
        assert result["expires_at"] == 0

    def test_negative_max_age_returns_zero(self):
        result = parse_set_cookie("sid=v1; Max-Age=-100", "login.jd.com")
        assert result is not None
        assert result["expires_at"] == 0

    def test_default_path_is_root(self):
        result = parse_set_cookie("sid=v1", "login.jd.com")
        assert result is not None
        assert result["path"] == "/"

    def test_empty_or_invalid_returns_none(self):
        assert parse_set_cookie("", "login.jd.com") is None
        assert parse_set_cookie(None, "login.jd.com") is None  # type: ignore[arg-type]


class TestPlaybackSort:
    def _make(self, **kwargs):
        defaults = {
            "name": "sid",
            "value": "v",
            "domain": ".jd.com",
            "path": "/",
            "host_only": False,
            "created_at": 0,
        }
        defaults.update(kwargs)
        return defaults

    def test_longer_path_first(self):
        cookies = [
            self._make(path="/"),
            self._make(path="/api"),
            self._make(path="/api/users"),
        ]
        sorted_cookies = playback_sort(cookies)
        assert [c["path"] for c in sorted_cookies] == ["/api/users", "/api", "/"]

    def test_host_only_beats_dot_domain_on_same_path(self):
        cookies = [
            self._make(path="/", host_only=False, created_at=1),
            self._make(path="/", host_only=True, created_at=100),  # 创建晚但应排前
        ]
        sorted_cookies = playback_sort(cookies)
        assert sorted_cookies[0]["host_only"] is True
        assert sorted_cookies[1]["host_only"] is False

    def test_earlier_created_at_first_on_ties(self):
        cookies = [
            self._make(path="/", host_only=False, created_at=200),
            self._make(path="/", host_only=False, created_at=100),
        ]
        sorted_cookies = playback_sort(cookies)
        assert sorted_cookies[0]["created_at"] == 100
        assert sorted_cookies[1]["created_at"] == 200

    def test_full_rfc_scenario(self):
        """综合：长 path > host_only > 早 created_at。"""
        cookies = [
            self._make(path="/", host_only=False, created_at=1),  # d
            self._make(path="/", host_only=True, created_at=50),  # c
            self._make(path="/api", host_only=False, created_at=10),  # b
            self._make(path="/api", host_only=True, created_at=200),  # a
        ]
        sorted_cookies = playback_sort(cookies)
        # 期望顺序：/api+host_only(a) → /api(b) → /+host_only(c) → /(d)
        assert [c["path"] for c in sorted_cookies] == ["/api", "/api", "/", "/"]
        assert [c["host_only"] for c in sorted_cookies] == [True, False, True, False]
