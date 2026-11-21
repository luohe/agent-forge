"""出网域名扫描 — 解包 .difypkg 提取 http(s) 主机（尽力而为口径）。

对齐原站 marketplace "从源码和 manifest 提取" 的口径：运行时拼接 / 经 SDK / 配置
传入的地址扫不到。0 命中 → 空列表（前端显示「未发现出网调用」）。

解包安全：限制单成员与总解压大小（防 zip bomb），忽略路径穿越与绝对路径条目。
"""

import io
import re
import zipfile

_URL_HOST_RE = re.compile(r"https?://([a-zA-Z0-9.-]+)")
_SCAN_SUFFIXES = (".py", ".yaml", ".yml", ".json", ".md")

# 单成员 / 总解压大小上限（包体本身已受 PLUGIN_MAX_PACKAGE_SIZE 限制，这里再兜一层）
_MAX_MEMBER_SIZE = 2 * 1024 * 1024
_MAX_TOTAL_SIZE = 32 * 1024 * 1024


def scan_domains(pkg: bytes) -> list[str]:
    """扫描包内源码里的出网主机，去重、小写、排序返回。"""
    hosts: set[str] = set()
    total = 0
    with zipfile.ZipFile(io.BytesIO(pkg)) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir():
                continue
            # 路径穿越 / 绝对路径防护
            if name.startswith("/") or ".." in re.split(r"[/\\]", name):
                continue
            if not name.lower().endswith(_SCAN_SUFFIXES):
                continue
            try:
                data = zf.open(info).read(_MAX_MEMBER_SIZE + 1)
            except (RuntimeError, ValueError):
                continue
            # 按实际解压字节校验，而不是中央目录声明的 file_size（防 zip bomb 变体）
            if len(data) > _MAX_MEMBER_SIZE:
                continue
            total += len(data)
            if total > _MAX_TOTAL_SIZE:
                break
            text = data.decode("utf-8", errors="ignore")
            for match in _URL_HOST_RE.finditer(text):
                host = match.group(1).rstrip(".").lower()
                if host:
                    hosts.add(host)
    return sorted(hosts)
