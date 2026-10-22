"""登录态转发 — 注册域（registered_domain）与 RFC 6265 cookie 匹配工具。

本模块是 TRD §4 的 Source of Truth（login-state-exchange-lifecycle）：

- 键 / 索引的"分桶"维度：所有 `.jd.com` 下的主机归并到 **registered_domain**（用 PSL
  计算，不是简单的"最后两段"近似——`co.uk` / `github.io` 等例外会出错）。
- Cookie 自己的 Domain、header 的 source_host 都**按服务端意图原样保留**，回放按
  RFC 6265 规则用匹配函数把关。
"""

from __future__ import annotations

from http.cookies import SimpleCookie
from typing import Any

from publicsuffix2 import get_sld


def registered_domain(host: str) -> str:
    """从主机名计算注册域（PSL 私域感知的"eTLD+1"）。

    例如：
    - ``login.jd.com`` → ``jd.com``
    - ``deep.sub.logistics.jd.com`` → ``jd.com``
    - ``api.example.co.uk`` → ``example.co.uk``
    - ``user.github.io`` → ``user.github.io``（PSL 私域）

    解析失败或空 host 返回空串。
    """
    if not host:
        return ""
    host = host.strip().lower().rstrip(".")
    if not host:
        return ""
    sld = get_sld(host)
    return sld or host  # 兜底：整个 host 视作注册域（如 localhost 场景）


def cookie_domain_match(cookie_domain: str, target_host: str) -> bool:
    """RFC 6265 §5.1.3 域匹配：``target_host`` 能否收到 ``cookie_domain`` 标记的 cookie。

    规则：
    - cookie_domain 去掉开头的 ``.`` 后小写
    - target_host 小写
    - host == domain 或 host 以 ``. + domain`` 结尾
    """
    if not cookie_domain or not target_host:
        return False
    d = cookie_domain.lstrip(".").lower()
    h = target_host.lower()
    return h == d or h.endswith("." + d)


def cookie_path_match(cookie_path: str, target_path: str) -> bool:
    """RFC 6265 §5.1.4 路径匹配。

    缺省 ``cookie_path`` 按 ``/`` 处理；``target_path`` 必须以 ``cookie_path`` 开头。
    """
    cookie_path = cookie_path or "/"
    if not target_path:
        target_path = "/"
    if not target_path.startswith("/"):
        target_path = "/" + target_path
    if target_path == cookie_path:
        return True
    if target_path.startswith(cookie_path):
        # RFC：cookie_path 以 / 结尾，或 target_path 在 cookie_path 之后的下一个字符是 /
        if cookie_path.endswith("/"):
            return True
        return target_path[len(cookie_path)] == "/"
    return False


def parse_set_cookie(set_cookie_header: str, source_host: str) -> dict[str, Any] | None:
    """解析单条 ``Set-Cookie`` 头为内部存储结构。

    - ``Domain`` 属性原样保留；缺省时 ``domain = source_host`` 且 ``host_only = True``
    - ``Path`` 属性原样保留；缺省时按 "/"
    - ``Max-Age`` 优先于 ``Expires``；都没有返回 ``None``（不存）
    - 解析失败（无 ``name=value`` 对）返回 ``None``
    - 返回值含过期时间戳；不含过期属性（会话 cookie）→ ``expires_at = 0``（永不持久化）
      按 PRD §6 应当给会话 cookie 套"工具默认有效期"，由调用方覆盖
    """
    if not set_cookie_header:
        return None
    c = SimpleCookie()
    try:
        c.load(set_cookie_header)
    except Exception:
        return None
    if not c:
        return None
    # 单条 Set-Cookie 应只含一枚
    morsel = next(iter(c.values()))
    name = morsel.key
    value = morsel.value
    if not name:
        return None

    domain_attr = morsel["domain"].strip() or None
    path_attr = (morsel["path"].strip() or "/") or "/"
    host_only = not domain_attr
    domain = domain_attr or source_host

    expires_at = _resolve_expires_at(morsel)

    return {
        "name": name,
        "value": value,
        "domain": domain,  # 原样保留（可能带点前缀，可能不带）
        "path": path_attr,
        "host_only": host_only,
        "secure": bool(morsel["secure"]),
        "http_only": bool(morsel["httponly"]),
        "source_host": source_host,
        "expires_at": expires_at,
    }


def _resolve_expires_at(morsel: Any) -> int:
    """从 morsel 算过期时间戳（秒，epoch）。Max-Age 优先，其次 Expires；都没有返回 0。"""
    import time
    from email.utils import parsedate_to_datetime

    if morsel["max-age"]:
        try:
            delta = int(morsel["max-age"])
            if delta <= 0:
                return 0  # 立即过期
            return int(time.time()) + delta
        except ValueError:
            pass
    if morsel["expires"]:
        try:
            exp_dt = parsedate_to_datetime(morsel["expires"])
            return int(exp_dt.timestamp())
        except (ValueError, TypeError):
            pass
    return 0  # 会话 cookie，调用方决定默认有效期


def playback_sort(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """回放排序：path 长优先 → host_only 优先 → created_at 升序（TRD §4.3.1）。"""
    return sorted(
        cookies,
        key=lambda c: (
            -len(c.get("path") or "/"),
            not c.get("host_only", False),
            c.get("created_at", 0),
        ),
    )


__all__ = [
    "cookie_domain_match",
    "cookie_path_match",
    "parse_set_cookie",
    "playback_sort",
    "registered_domain",
]
