"""设备信息解析（登录与日志共用）：UA → 系统/浏览器、客户端 IP、设备快照。"""

import re

from django.conf import settings

# 无法识别的设备信息统一显示中文（历史数据里存的是 'Unknown'）
UNKNOWN_DEVICE = '未知'

UA_RULES = [
    # (正则, 系统) —— 顺序敏感，先特异后一般
    (r'Windows NT 10', 'Windows 10/11'),
    (r'Windows NT 6\.3', 'Windows 8.1'),
    (r'Windows NT 6\.1', 'Windows 7'),
    (r'Windows', 'Windows'),
    (r'Mac OS X', 'macOS'),
    (r'Android', 'Android'),
    (r'iPhone|iPad|iOS', 'iOS'),
    (r'Linux', 'Linux'),
]

BROWSER_RULES = [
    (r'Edg(?:e|A|iOS)?/', 'Edge'),
    (r'OPR/|Opera', 'Opera'),
    (r'Firefox/', 'Firefox'),
    (r'Chrome/', 'Chrome'),
    (r'Safari/', 'Safari'),
    (r'curl/', 'curl'),
    (r'python-requests', 'python-requests'),
]


def parse_user_agent(ua: str) -> dict:
    ua = ua or ''
    os_name = UNKNOWN_DEVICE
    for pattern, name in UA_RULES:
        if re.search(pattern, ua):
            os_name = name
            break
    browser = UNKNOWN_DEVICE
    for pattern, name in BROWSER_RULES:
        if re.search(pattern, ua):
            browser = name
            break
    return {'os': os_name, 'browser': browser}


def localize_snapshot(snapshot: dict | None) -> dict:
    """把设备快照里的未知值统一成中文。"""
    snap = dict(snapshot or {})
    for key in ('os', 'browser'):
        value = str(snap.get(key) or '').strip()
        if not value or value.lower() == 'unknown':
            snap[key] = UNKNOWN_DEVICE
    return snap


def client_ip(request) -> str:
    """返回客户端 IP。

    ``X-Forwarded-For`` 可被客户端伪造，仅当 ``settings.TRUST_X_FORWARDED_FOR`` 为 True
    （部署在受信反向代理之后）才信任；取最后一个条目（最近一跳代理追加的地址，最接近
    真实客户端），否则一律回退 ``REMOTE_ADDR``。
    """
    if getattr(settings, 'TRUST_X_FORWARDED_FOR', False):
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
        if forwarded:
            parts = [p.strip() for p in forwarded.split(',') if p.strip()]
            if parts:
                return parts[-1]
    return request.META.get('REMOTE_ADDR') or ''


def device_snapshot(request) -> dict:
    """由请求构建设备快照，随日志内联存储。"""
    ua = request.META.get('HTTP_USER_AGENT', '')
    parsed = parse_user_agent(ua)
    return {
        'ua': ua[:500],
        'os': parsed['os'],
        'browser': parsed['browser'],
        'screen': request.META.get('HTTP_X_DEVICE_SCREEN', ''),
        'ip': client_ip(request),
    }
