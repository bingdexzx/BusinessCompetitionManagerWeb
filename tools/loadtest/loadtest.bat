@echo off
setlocal EnableExtensions
chcp 65001 >nul

rem ===========================================================================
rem  BCM loadtest launcher (single self-contained .bat)
rem  Usage:
rem    loadtest.bat            -> open GUI (tkinter)
rem    loadtest.bat --cli      -> command line interactive wizard
rem    loadtest.bat --base-url http://127.0.0.1:8000 --username admin --users 20 --duration 60
rem    loadtest.bat --help     -> show all options
rem  Requires Python 3.10+ only. Reports default to reports\loadtest next to this file.
rem ===========================================================================

set "SELF=%~f0"
set "REPORT_DIR=%~dp0reports\loadtest"
set "PY="

rem Prefer the py launcher (avoids the Microsoft Store python stub)
py -3 -c "import sys; sys.exit(0)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo.
    echo [ERROR] Python 3 not found. Please install Python 3.10+ from https://www.python.org/downloads/
    echo         and check "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
)

set "TMPDIR=%TEMP%\bcm_loadtest_%RANDOM%%RANDOM%"
mkdir "%TMPDIR%" >nul 2>nul

rem Extract embedded loadtest.py and loadtest_gui.py from this file into TMPDIR
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; $src=Get-Content -LiteralPath $env:SELF -Encoding UTF8; $m=[Array]::IndexOf($src,'# ---PYTHON-MAIN---'); $g=[Array]::IndexOf($src,'# ---PYTHON-GUI---'); if($m -lt 0 -or $g -lt 0){Write-Host '[ERROR] embedded script marker not found'; exit 2}; $src[($m+1)..($g-1)] | Set-Content -LiteralPath (Join-Path $env:TMPDIR 'loadtest.py') -Encoding UTF8; $src[($g+1)..($src.Count-1)] | Set-Content -LiteralPath (Join-Path $env:TMPDIR 'loadtest_gui.py') -Encoding UTF8"
if errorlevel 1 (
    echo [ERROR] failed to extract embedded scripts.
    rmdir /s /q "%TMPDIR%" >nul 2>nul
    pause
    exit /b 1
)

set "GUI_ARG="
if "%~1"=="" set "GUI_ARG=--gui"

%PY% -X utf8 "%TMPDIR%\loadtest.py" --report-dir "%REPORT_DIR%" %GUI_ARG% %*
set "CODE=%ERRORLEVEL%"

rmdir /s /q "%TMPDIR%" >nul 2>nul

if "%~1"=="" pause
exit /b %CODE%

rem ===========================================================================
rem  Embedded Python sources below (batch exits above; do not run manually)
rem ===========================================================================
# ---PYTHON-MAIN---
#!/usr/bin/env python3

"""独立压测工具（不依赖 Django / 第三方库）。

用超管账号登录后自动探测可访问的只读接口，按真实页面行为流（页面/动作组合 +
长尾思考时间）发压；支持按时长、按请求数、固定 RPS（开环）、自动阶梯找拐点四种
模式，支持多阶段压力曲线、从网络日志学习流量画像、时序图与上次基线对比，
输出控制台汇总 + Markdown/HTML/JSON 报告；双击 loadtest.bat 或传 --gui 打开图形界面。

用法：
    python tools/loadtest/loadtest.py --base-url http://127.0.0.1:8000 --username full_admin
        --password '***' --users 20 --duration 30 --think 1
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import getpass
import html as html_lib
import http.client
import json
import logging
import math
import multiprocessing
import os
import queue
import random
import re
import socket
import ssl
import struct
import sys
import threading
import time
import types
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

logger = logging.getLogger(__name__)

VERSION = '2.0'
THINK_JITTER = 0.3          # 均匀抖动比例（±30%，对应 --think-dist uniform）
THINK_CV = 0.8              # 长尾分布（对数正态）的变异系数
LOADTEST_UA_TAG = 'BCM-LoadTest'
# 带浏览器 UA + 可识别标记：服务端网络日志按 UA 区分真实访问与压测流量
TOOL_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
           '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 BCM-LoadTest/2.0')
LOG_EXCLUDE_PREFIXES = ('/api/health', '/api/auth/', '/api/logs/network')
AUTO_MAX_STEPS = 16
PLATEAU_MIN_GAIN = 0.10     # 并发用户档位：QPS 较上一档提升不足 10% 视为吞吐平台期

MODE_LABELS = {
    'duration': '按时长（闭环）',
    'requests': '按请求总数（闭环）',
    'rps': '固定 RPS（开环）',
    'auto': '自动容量探测（多阶段找上限）',
    'ws': 'WebSocket 长连接压测',
}
THINK_DIST_LABELS = {
    'lognormal': '长尾分布',
    'uniform': '均匀抖动 ±30%',
    'fixed': '固定',
}
ROLE_LABELS = {
    'PLAYER': '参赛代表', 'ADMIN': '管理员', 'SUPERUSER': '超级管理员',
    'OTHER': '其他', 'UNKNOWN': '未识别',
}


class ProgressBar:
    """终端进度条；非 TTY（CI/重定向）自动静默，避免日志刷屏。"""

    def __init__(self, total: float, label: str, width: int = 28):
        self.total = max(float(total), 0.001)
        self.label = label
        self.width = width
        self.enabled = sys.stdout.isatty()
        self._last_len = 0

    def render(self, current: float, detail: str = '') -> None:
        if not self.enabled:
            return
        ratio = max(0.0, min(1.0, current / self.total))
        filled = int(ratio * self.width)
        bar = '#' * filled + '-' * (self.width - filled)
        line = f'\r{self.label} [{bar}] {ratio * 100:5.1f}%  {detail[:70]}'
        pad = max(0, self._last_len - len(line))
        sys.stdout.write(line + ' ' * pad)
        sys.stdout.flush()
        self._last_len = len(line)

    def clear(self) -> None:
        if self.enabled and self._last_len:
            sys.stdout.write('\r' + ' ' * self._last_len + '\r')
            sys.stdout.flush()
        self._last_len = 0

    def finish(self, detail: str = '') -> None:
        self.render(self.total, detail)
        if self.enabled:
            sys.stdout.write('\n')
            sys.stdout.flush()
        self._last_len = 0


class ConsoleReporter:
    """命令行输出：log 直接打印；progress 驱动进度条（打印日志前先清行）。"""

    def __init__(self):
        self._bar = None

    def log(self, message: str = '') -> None:
        if self._bar is not None:
            self._bar.clear()
        print(message)
        sys.stdout.flush()

    def progress(self, current: float, total: float, detail: str = '', label: str = '压测') -> None:
        if (self._bar is None or self._bar.label != label
                or abs(self._bar.total - max(float(total), 0.001)) > 1e-6):
            if self._bar is not None:
                self._bar.finish()
            self._bar = ProgressBar(total, label)
        self._bar.render(current, detail)

    def finish_progress(self, detail: str = '') -> None:
        if self._bar is not None:
            self._bar.finish(detail)
            self._bar = None

    def status(self, info: dict) -> None:
        pass


# ---------------------------------------------------------------- HTTP 客户端
class HttpClient:
    """HTTP/1.1 keep-alive 客户端（TCP_NODELAY；可复用连接，避免 Nagle 虚高）。"""

    def __init__(self, base_url: str, *, insecure: bool = False, timeout: float = 60):
        parsed = urlparse(base_url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            raise ValueError(f'网址不合法：{base_url}（示例 http://127.0.0.1:8000）')
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        self.timeout = timeout
        self.insecure = insecure
        self.conn = None

    def _connect(self):
        if self.scheme == 'https':
            context = ssl.create_default_context()
            if self.insecure:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            conn = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=context)
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        conn.connect()
        try:
            conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        return conn

    def request(self, method: str, path: str, *, token: str = '', headers=None,
                body: dict | None = None):
        payload = None
        all_headers = {
            'Connection': 'keep-alive',
            'Accept': 'application/json',
            'User-Agent': TOOL_UA,
            'X-Device-Screen': '1920x1080',
            'X-Trace-Id': uuid.uuid4().hex,
        }
        if token:
            all_headers['Authorization'] = f'Bearer {token}'
        if headers:
            all_headers.update(headers)
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            all_headers['Content-Type'] = 'application/json'

        for attempt in range(2):
            if self.conn is None:
                self.conn = self._connect()
            try:
                self.conn.request(method, path, body=payload, headers=all_headers)
                resp = self.conn.getresponse()
                data = resp.read()
                return resp.status, data
            except (http.client.HTTPException, OSError):
                try:
                    self.conn.close()
                except Exception:
                    logger.debug('关闭连接失败', exc_info=True)
                self.conn = None
                if attempt == 1:
                    raise
        raise RuntimeError('unreachable')

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                logger.debug('关闭连接失败', exc_info=True)
            self.conn = None


def normalize_path(path: str) -> str:
    """把接口路径归一成日志画像键：数字→{id}，股票代码→{code}，去掉查询串。"""
    raw = (path or '').split('?', 1)[0]
    parts = raw.split('/')
    out = []
    for index, seg in enumerate(parts):
        if not seg:
            out.append(seg)
            continue
        if seg.isdigit():
            out.append('{id}')
        elif index >= 2 and parts[index - 2] == 'stock' and parts[index - 1] == 'stocks':
            out.append('{code}')
        else:
            out.append(seg)
    return '/'.join(out)


# ---------------------------------------------------------------- 登录 / 探测
def api_login(client: HttpClient, username: str, password: str) -> dict:
    status, raw = client.request(
        'POST', '/api/auth/login', body={'username': username, 'password': password})
    text = raw.decode('utf-8', errors='replace')
    if status != 200:
        raise SystemExit(f'登录失败（HTTP {status}）：{text[:300]}')
    data = json.loads(text)
    if not data.get('access'):
        raise SystemExit(f'登录响应缺少 access 字段：{text[:300]}')
    return data


def pick_competition(client: HttpClient, token: str, cid: int | None) -> int | None:
    if cid:
        return cid
    status, raw = client.request('GET', '/api/competitions', token=token)
    if status != 200:
        return None
    data = json.loads(raw.decode('utf-8', errors='replace'))
    rows = data.get('items') if isinstance(data, dict) else data
    if not rows:
        return None
    # 优先已导入比赛包的比赛（数据更完整），否则取第一个
    for row in rows:
        if str(row.get('status') or '').upper() in ('PACKAGE_IMPORTED', 'ONGOING', 'RUNNING'):
            return int(row['id'])
    return int(rows[0]['id'])


def load_accounts_file(path: str) -> list[dict]:
    """读取账号池 JSON：[{"username": "...", "password": "..."}, ...] 或 {"accounts": [...]}。"""
    try:
        with open(path, 'r', encoding='utf-8-sig') as fh:
            data = json.load(fh)
    except OSError as exc:
        raise SystemExit(f'账号池文件读取失败：{exc}') from exc
    except ValueError as exc:
        raise SystemExit(f'账号池不是合法 JSON：{exc}') from exc
    rows = data.get('accounts') if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise SystemExit('账号池需要一个非空列表：[{"username": "...", "password": "..."}]')
    accounts = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise SystemExit(f'第 {index} 个账号必须是对象')
        username = str(row.get('username') or '').strip()
        password = str(row.get('password') or '')
        if not username or not password:
            raise SystemExit(f'第 {index} 个账号缺少 username 或 password')
        accounts.append({'username': username, 'password': password})
    return accounts


def login_pool_accounts(client: HttpClient, accounts: list[dict], reporter) -> list[dict]:
    """逐个登录账号池；失败的账号跳过并告警，返回可用账号（含 token）。"""
    valid = []
    for account in accounts:
        try:
            status, raw = client.request(
                'POST', '/api/auth/login',
                body={'username': account['username'], 'password': account['password']})
        except Exception as exc:
            reporter.log(f'  [警告] 账号池账号 {account["username"]} 登录异常（{exc}），已跳过')
            continue
        if status != 200:
            reporter.log(f'  [警告] 账号池账号 {account["username"]} 登录失败（HTTP {status}），已跳过')
            continue
        try:
            data = json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            data = {}
        if not data.get('access'):
            reporter.log(f'  [警告] 账号池账号 {account["username"]} 登录响应缺少 access，已跳过')
            continue
        user = data.get('user') or {}
        valid.append({
            'username': account['username'], 'password': account['password'],
            'token': data['access'], 'isSuperuser': bool(user.get('isSuperuser')),
        })
    if not valid:
        raise SystemExit('账号池里的账号全部登录失败，无法使用账号池')
    return valid


def _parse_static_paths(args) -> list[str]:
    raw = getattr(args, 'static_paths', None)
    if not raw:
        return []
    result = []
    for part in str(raw).split(','):
        path = part.strip()
        if not path:
            continue
        if not path.startswith('/'):
            path = '/' + path
        if path not in result:
            result.append(path)
    return result


def _first_item(data):
    rows = data.get('items') if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        return None
    return rows[0]


def discover_samples(client: HttpClient, token: str, cid: int) -> dict:
    """取每个列表的第一条，用于探测详情类只读接口（取不到就跳过）。"""
    samples: dict = {}

    def get(path: str):
        try:
            status, raw = client.request(
                'GET', path, token=token,
                headers={'X-Competition-Id': str(cid)})
        except Exception:
            return None
        if status != 200:
            return None
        try:
            return json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            return None

    company = _first_item(get(f'/api/competitions/{cid}/companies?page=1&pageSize=1'))
    if company and company.get('id'):
        samples['company_id'] = int(company['id'])
    contract = _first_item(get(f'/api/competitions/{cid}/contracts?page=1&pageSize=1'))
    if contract and contract.get('id'):
        samples['contract_id'] = int(contract['id'])
    region = _first_item(get(f'/api/competitions/{cid}/regions?page=1&pageSize=1'))
    if region and region.get('id'):
        samples['region_id'] = int(region['id'])
    fiscal = _first_item(get(f'/api/competitions/{cid}/fiscal-years'))
    if fiscal and fiscal.get('id'):
        samples['fiscal_id'] = int(fiscal['id'])
    stock = _first_item(get(f'/api/competitions/{cid}/stock/stocks?page=1&pageSize=1'))
    if stock and stock.get('code'):
        samples['stock_code'] = str(stock['code'])
    team = _first_item(get(f'/api/competitions/{cid}/teams?page=1&pageSize=1'))
    if team and team.get('id'):
        samples['team_id'] = int(team['id'])
    return samples


def build_endpoints(cid: int | None, samples: dict | None = None) -> list[dict]:
    """候选只读接口（探测后只保留可用的）：覆盖全局域 / 比赛域 / 数据管理 / 股票 / 结算 / 日志，
    详情类接口用列表第一条作为样本。
    """
    samples = samples or {}
    endpoints = [
        {'label': '健康检查', 'method': 'GET', 'path': '/api/health', 'scope': False},
        {'label': '比赛列表', 'method': 'GET', 'path': '/api/competitions', 'scope': False},
        {'label': '当前用户', 'method': 'GET', 'path': '/api/me', 'scope': False},
        {'label': '版本信息', 'method': 'GET', 'path': '/api/version', 'scope': False},
        {'label': '更新日志', 'method': 'GET',
         'path': '/api/update-logs?page=1&pageSize=20', 'scope': False},
        {'label': '最新更新日志', 'method': 'GET', 'path': '/api/update-logs/latest',
         'scope': False},
        {'label': '我的获奖', 'method': 'GET', 'path': '/api/me/awards', 'scope': False},
        {'label': '我的票据', 'method': 'GET', 'path': '/api/me/tickets', 'scope': False},
        {'label': '我的奖牌', 'method': 'GET', 'path': '/api/me/medals', 'scope': False},
        {'label': '我的设备', 'method': 'GET', 'path': '/api/me/devices', 'scope': False},
        {'label': '收件箱', 'method': 'GET', 'path': '/api/messages?limit=50',
         'scope': False},
        {'label': '发件箱', 'method': 'GET', 'path': '/api/messages/sent', 'scope': False},
        {'label': '通讯录', 'method': 'GET', 'path': '/api/messages/address-book',
         'scope': False},
        {'label': '商社列表', 'method': 'GET', 'path': '/api/firms', 'scope': False},
        {'label': '用户列表', 'method': 'GET', 'path': '/api/users?page=1&pageSize=50',
         'scope': False},
        {'label': '插件注册表', 'method': 'GET', 'path': '/api/plugins', 'scope': False},
        {'label': '网络日志', 'method': 'GET', 'path': '/api/logs/network?limit=50',
         'scope': False},
        {'label': '设备列表', 'method': 'GET', 'path': '/api/logs/devices', 'scope': False},
        {'label': '限流配置', 'method': 'GET', 'path': '/api/system/rate-limit',
         'scope': False},
        {'label': '限流记录', 'method': 'GET',
         'path': '/api/system/rate-limit/records?page=1&pageSize=50', 'scope': False},
        {'label': '奖牌管理', 'method': 'GET', 'path': '/api/medals', 'scope': False},
    ]
    if not cid:
        return endpoints

    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    endpoints += [
        {'label': '比赛详情', 'method': 'GET', 'path': f'/api/competitions/{cid}',
         'scope': True},
        {'label': '比赛元信息', 'method': 'GET', 'path': f'/api/competitions/{cid}/meta',
         'scope': True},
        {'label': '比赛权限', 'method': 'GET',
         'path': f'/api/competitions/{cid}/permissions', 'scope': True},
        {'label': '仪表盘布局', 'method': 'GET',
         'path': f'/api/competitions/{cid}/dashboard', 'scope': True},
        {'label': '公司列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/companies', 'scope': True},
        {'label': '队伍列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/teams', 'scope': True},
        {'label': '成员列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/members', 'scope': True},
        {'label': '邀请列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/invites', 'scope': True},
        {'label': '作业列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/jobs', 'scope': True},
        {'label': '合同类型', 'method': 'GET',
         'path': f'/api/competitions/{cid}/contract-types', 'scope': True},
        {'label': '产业列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/industries', 'scope': True},
        {'label': '产业字段', 'method': 'GET',
         'path': f'/api/competitions/{cid}/industry-fields', 'scope': True},
        {'label': '比赛包列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/packages', 'scope': True},
        {'label': '合同列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/contracts?page=1&pageSize=50', 'scope': True},
        {'label': '合同增量同步', 'method': 'GET',
         'path': f'/api/competitions/{cid}/contracts?updatedAfter={since}', 'scope': True},
        {'label': '财年列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/fiscal-years', 'scope': True},
        {'label': '区域列表', 'method': 'GET',
         'path': f'/api/competitions/{cid}/regions', 'scope': True},
        {'label': '区域地图概览', 'method': 'GET',
         'path': f'/api/competitions/{cid}/regions/map-overview', 'scope': True},
        {'label': '区域字段定义', 'method': 'GET',
         'path': f'/api/competitions/{cid}/region-fields', 'scope': True},
        {'label': '消费者需求', 'method': 'GET',
         'path': f'/api/competitions/{cid}/consumer-demands?page=1&pageSize=50',
         'scope': True},
        {'label': '股票行情', 'method': 'GET',
         'path': f'/api/competitions/{cid}/stock/stocks?page=1&pageSize=50', 'scope': True},
        {'label': '股票同步', 'method': 'GET',
         'path': f'/api/competitions/{cid}/stock/sync', 'scope': True},
        {'label': '股票市场', 'method': 'GET',
         'path': f'/api/competitions/{cid}/stock/market', 'scope': True},
        {'label': '股票盘口', 'method': 'GET',
         'path': f'/api/competitions/{cid}/stock/book', 'scope': True},
        {'label': '股票委托', 'method': 'GET',
         'path': f'/api/competitions/{cid}/stock/orders?page=1&pageSize=50', 'scope': True},
        {'label': '股票账户', 'method': 'GET',
         'path': f'/api/competitions/{cid}/stock/accounts', 'scope': True},
        {'label': '字段日志', 'method': 'GET',
         'path': f'/api/competitions/{cid}/logs/fields?page=1&pageSize=50', 'scope': True},
        {'label': '字段日志公司选项', 'method': 'GET',
         'path': f'/api/competitions/{cid}/logs/fields/companies', 'scope': True},
        {'label': '审计流水', 'method': 'GET',
         'path': f'/api/competitions/{cid}/audit-logs?page=1&pageSize=50', 'scope': True},
        {'label': '结算配置', 'method': 'GET',
         'path': f'/api/competitions/{cid}/settlement/config', 'scope': True},
        {'label': '获奖候选', 'method': 'GET',
         'path': f'/api/competitions/{cid}/settlement/candidates', 'scope': True},
        {'label': '结算结果', 'method': 'GET',
         'path': f'/api/competitions/{cid}/settlement/result', 'scope': True},
        {'label': '获奖名单', 'method': 'GET',
         'path': f'/api/competitions/{cid}/awards', 'scope': True},
        {'label': '奖项发放', 'method': 'GET',
         'path': f'/api/competitions/{cid}/awards/grants', 'scope': True},
        {'label': '比赛定时器', 'method': 'GET',
         'path': f'/api/competitions/{cid}/timers', 'scope': True},
        {'label': '比赛消息', 'method': 'GET',
         'path': f'/api/competitions/{cid}/messages', 'scope': True},
    ]

    for table in ('fuels', 'warehouses', 'vehicles', 'maps', 'materials',
                  'products', 'parts', 'infrastructures', 'tech_tree',
                  'production_lines'):
        endpoints.append({
            'label': f'基础数据({table})', 'method': 'GET',
            'path': f'/api/competitions/{cid}/basedata/{table}?page=1&pageSize=50',
            'scope': True,
        })

    company_id = samples.get('company_id')
    if company_id:
        endpoints += [
            {'label': '公司实体表', 'method': 'GET',
             'path': f'/api/competitions/{cid}/companies/{company_id}/tables/entity',
             'scope': True},
            {'label': '公司财务报表', 'method': 'GET',
             'path': f'/api/competitions/{cid}/companies/{company_id}/tables/finance',
             'scope': True},
            {'label': '公司产业字段', 'method': 'GET',
             'path': f'/api/competitions/{cid}/companies/{company_id}/industry-fields',
             'scope': True},
            {'label': '公司区域', 'method': 'GET',
             'path': f'/api/competitions/{cid}/companies/{company_id}/region',
             'scope': True},
        ]
    contract_id = samples.get('contract_id')
    if contract_id:
        endpoints += [
            {'label': '合同详情', 'method': 'GET',
             'path': f'/api/competitions/{cid}/contracts/{contract_id}', 'scope': True},
            {'label': '合同效果', 'method': 'GET',
             'path': f'/api/competitions/{cid}/contracts/{contract_id}/effects',
             'scope': True},
            {'label': '合同台账', 'method': 'GET',
             'path': f'/api/competitions/{cid}/contracts/{contract_id}/ledger',
             'scope': True},
        ]
    region_id = samples.get('region_id')
    if region_id:
        endpoints += [
            {'label': '区域详情', 'method': 'GET',
             'path': f'/api/competitions/{cid}/regions/{region_id}', 'scope': True},
            {'label': '区域总览卡片', 'method': 'GET',
             'path': f'/api/competitions/{cid}/regions/{region_id}/overview-cards',
             'scope': True},
        ]
    fiscal_id = samples.get('fiscal_id')
    if fiscal_id:
        endpoints.append({
            'label': '财年备份', 'method': 'GET',
            'path': f'/api/competitions/{cid}/fiscal-years/{fiscal_id}/backups',
            'scope': True,
        })
    stock_code = samples.get('stock_code')
    if stock_code:
        endpoints += [
            {'label': '股票详情', 'method': 'GET',
             'path': f'/api/competitions/{cid}/stock/stocks/{stock_code}', 'scope': True},
            {'label': '股票K线', 'method': 'GET',
             'path': f'/api/competitions/{cid}/stock/stocks/{stock_code}/candles',
             'scope': True},
        ]
    team_id = samples.get('team_id')
    if team_id:
        endpoints.append({
            'label': '队伍详情', 'method': 'GET',
            'path': f'/api/competitions/{cid}/teams/{team_id}', 'scope': True,
        })
    return endpoints


def load_weights(path: str, endpoints: list[dict]) -> list[float]:
    """读取流量权重 JSON：{"接口label": 权重}；未列出的接口权重为 1。"""
    try:
        with open(path, 'r', encoding='utf-8-sig') as fh:
            data = json.load(fh)
    except OSError as exc:
        raise SystemExit(f'权重文件读取失败：{exc}') from exc
    except ValueError as exc:
        raise SystemExit(f'权重文件不是合法 JSON：{exc}') from exc
    if not isinstance(data, dict):
        raise SystemExit('权重文件顶层必须是对象：{"合同列表": 20, ...}')
    labels = {endpoint['label'] for endpoint in endpoints}
    unknown = sorted(set(data) - labels)
    if unknown:
        print(f'  [警告] 权重里有未探测到的接口：{", ".join(unknown)}')
    weights = []
    for endpoint in endpoints:
        try:
            weight = float(data.get(endpoint['label'], 1.0))
        except (TypeError, ValueError):
            raise SystemExit(f'接口 {endpoint["label"]} 的权重不是数字') from None
        if weight < 0:
            raise SystemExit(f'接口 {endpoint["label"]} 的权重不能为负数')
        weights.append(weight)
    if sum(weights) <= 0:
        raise SystemExit('所有权重都是 0，至少保留一个接口的权重 > 0')
    return weights


def probe(client: HttpClient, token: str, endpoints: list[dict], cid: int | None,
          reporter=None) -> list[dict]:
    available = []
    total = len(endpoints)
    for index, endpoint in enumerate(endpoints, start=1):
        if reporter is not None:
            reporter.progress(index - 1, total, f'{index}/{total}  {endpoint["label"]}', label='探测')
        headers = {'X-Competition-Id': str(cid)} if endpoint['scope'] and cid else {}
        try:
            status, _ = client.request(
                endpoint['method'], endpoint['path'], token=token, headers=headers)
        except Exception as exc:
            if reporter is not None:
                reporter.log(f'  [跳过] {endpoint["label"]}：{exc}')
            continue
        if status in (200, 201, 204):
            available.append(endpoint)
            if reporter is not None:
                reporter.log(f'  [可用] {endpoint["label"]}  HTTP {status}')
        else:
            if reporter is not None:
                reporter.log(f'  [跳过] {endpoint["label"]}  HTTP {status}')
    if reporter is not None:
        reporter.finish_progress(f'探测完成：{len(available)}/{total} 个可用')
    return available


# ---------------------------------------------------------------- 行为建模
@dataclass
class Journey:
    """一个「页面/动作」：按页面样式连续发一组接口，然后按思考时间停顿。"""
    label: str
    weight: float
    requests: list[str]
    think: float = 1.0


# 内置页面行为流：按前端真实页面的接口组合整理（权重为相对占比，可在日志画像里被重排）
BUILTIN_JOURNEYS = [
    {'label': '进入比赛（仪表盘）', 'weight': 9, 'think': 0.8, 'requests': [
        '比赛详情', '比赛元信息', '比赛权限', '仪表盘布局', '公司列表']},
    {'label': '股票看盘', 'weight': 26, 'think': 0.7, 'requests': [
        '股票行情', '股票同步', '股票市场', '股票盘口', '股票账户', '股票委托',
        '股票详情', '股票K线']},
    {'label': '合同业务', 'weight': 20, 'think': 1.2, 'requests': [
        '合同列表', '合同类型', '合同增量同步', '公司列表', '合同详情', '合同效果', '合同台账']},
    {'label': '公司经营', 'weight': 13, 'think': 1.0, 'requests': [
        '公司列表', '公司实体表', '公司财务报表', '公司产业字段', '公司区域']},
    {'label': '区域市场', 'weight': 9, 'think': 1.0, 'requests': [
        '区域列表', '区域地图概览', '区域字段定义', '区域详情', '区域总览卡片', '消费者需求']},
    {'label': '基础数据', 'weight': 5, 'think': 1.0, 'requests': [
        '产业列表', '产业字段', '基础数据(materials)', '基础数据(products)', '基础数据(parts)',
        '基础数据(fuels)', '基础数据(warehouses)', '基础数据(vehicles)',
        '基础数据(infrastructures)', '基础数据(production_lines)',
        '基础数据(maps)', '基础数据(tech_tree)']},
    {'label': '消息通知', 'weight': 7, 'think': 1.0, 'requests': [
        '收件箱', '发件箱', '通讯录', '比赛消息']},
    {'label': '个人中心', 'weight': 4, 'think': 0.8, 'requests': [
        '当前用户', '我的获奖', '我的票据', '我的奖牌', '我的设备']},
    {'label': '队伍与财年', 'weight': 4, 'think': 1.0, 'requests': [
        '队伍列表', '队伍详情', '比赛定时器', '财年列表', '财年备份']},
    {'label': '老师巡视', 'weight': 8, 'think': 1.0, 'requests': [
        '比赛详情', '队伍列表', '成员列表', '邀请列表', '作业列表', '比赛包列表',
        '比赛定时器', '财年列表']},
    {'label': '日志审计', 'weight': 5, 'think': 1.2, 'requests': [
        '字段日志', '字段日志公司选项', '审计流水', '网络日志', '设备列表', '用户列表']},
    {'label': '结算颁奖', 'weight': 3, 'think': 1.0, 'requests': [
        '结算配置', '获奖候选', '结算结果', '获奖名单', '奖项发放', '奖牌管理']},
    {'label': '入口与公告', 'weight': 2, 'think': 0.6, 'requests': [
        '比赛列表', '版本信息', '更新日志', '最新更新日志', '商社列表', '插件注册表',
        '限流配置', '限流记录']},
]
# 默认不参与页面行为流的探测用接口（监控探活不是用户操作）
DEFAULT_JOURNEY_IGNORED = {'健康检查'}


def build_default_journeys(endpoints: list[dict]) -> list[Journey]:
    available = {e['label'] for e in endpoints}
    journeys = []
    covered = set()
    for spec in BUILTIN_JOURNEYS:
        reqs = [lbl for lbl in spec['requests'] if lbl in available]
        if not reqs:
            continue
        journeys.append(Journey(
            spec['label'], float(spec['weight']), reqs, float(spec.get('think', 1.0))))
        covered.update(reqs)
    static_labels = [e['label'] for e in endpoints if e['label'].startswith('静态资源(')]
    extra = [e['label'] for e in endpoints
             if e['label'] not in covered and e['label'] not in DEFAULT_JOURNEY_IGNORED
             and not e['label'].startswith('静态资源(')]
    if extra:
        journeys.append(Journey('其他接口', 1.0, extra, 1.0))
    if static_labels:
        journeys.append(Journey('静态资源', 2.0, static_labels, 0.5))
    return journeys


def load_journeys_file(path: str, endpoints: list[dict]) -> list[Journey]:
    """读取自定义页面动作 JSON：
    {"journeys": [{"label": "看盘", "weight": 30, "think": 0.8, "requests": ["股票行情", ...]}]}
    """
    try:
        with open(path, 'r', encoding='utf-8-sig') as fh:
            data = json.load(fh)
    except OSError as exc:
        raise SystemExit(f'动作配置读取失败：{exc}') from exc
    except ValueError as exc:
        raise SystemExit(f'动作配置不是合法 JSON：{exc}') from exc
    rows = data.get('journeys') if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise SystemExit('动作配置需要一个非空 journeys 列表')
    available = {e['label'] for e in endpoints}
    journeys = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise SystemExit(f'第 {index} 个动作必须是对象')
        raw_reqs = row.get('requests')
        if not isinstance(raw_reqs, list) or not raw_reqs:
            raise SystemExit(f'动作 {row.get("label") or index} 缺少 requests 列表')
        reqs = [str(item) for item in raw_reqs if str(item) in available]
        unknown = [str(item) for item in raw_reqs if str(item) not in available]
        if unknown:
            print(f'  [警告] 动作 {row.get("label") or index} 有未探测到的接口：{", ".join(unknown)}')
        if not reqs:
            continue
        try:
            weight = float(row.get('weight', 1.0))
            think = float(row.get('think', 1.0))
        except (TypeError, ValueError):
            raise SystemExit(f'动作 {row.get("label") or index} 的 weight/think 不是数字') from None
        if weight < 0:
            raise SystemExit(f'动作 {row.get("label") or index} 的 weight 不能为负数')
        if think <= 0:
            raise SystemExit(f'动作 {row.get("label") or index} 的 think 必须 > 0')
        journeys.append(Journey(str(row.get('label') or f'动作{index}'), weight, reqs, think))
    if not journeys or sum(j.weight for j in journeys) <= 0:
        raise SystemExit('自定义页面动作里没有可用动作（或权重全为 0）')
    return journeys


def derive_endpoint_weights(journeys: list[Journey], endpoints: list[dict]) -> list[float]:
    """开环模式用：按动作权重摊到接口上（动作被选中的概率 ÷ 动作内接口数）。"""
    shares: dict[str, float] = {}
    for journey in journeys:
        if not journey.requests:
            continue
        per = max(0.0, journey.weight) / len(journey.requests)
        for label in journey.requests:
            shares[label] = shares.get(label, 0.0) + per
    return [float(shares.get(e['label'], 0.0)) for e in endpoints]


def sample_think(mean_seconds: float, cv: float = THINK_CV, dist: str = 'lognormal') -> float:
    """采样一次思考时间：lognormal=长尾（均值=mean_seconds，cv=变异系数），uniform=±30%，fixed=固定。"""
    mean_seconds = max(0.0, float(mean_seconds))
    if mean_seconds <= 0:
        return 0.0
    if dist == 'fixed' or cv <= 0:
        return mean_seconds
    if dist == 'uniform':
        return max(0.0, mean_seconds * (1 + random.uniform(-THINK_JITTER, THINK_JITTER)))
    sigma2 = math.log(1 + cv * cv)
    mu = math.log(mean_seconds) - sigma2 / 2.0
    value = random.lognormvariate(mu, math.sqrt(sigma2))
    return min(value, mean_seconds * (1 + 6 * cv))


# ---------------------------------------------------------------- 多阶段压力曲线
def _fmt_num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f'{value:.3f}'.rstrip('0').rstrip('.')


def parse_phases(spec: str) -> list[dict]:
    """解析阶段脚本：`名称:秒数:起始倍率-结束倍率`，逗号分隔；倍率可只写一个数。

    例：`渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3`
    """
    text = (spec or '').strip()
    if not text:
        return []
    segments: list[dict] = []
    for index, raw in enumerate(re.split(r'[,，;；]', text)):
        item = raw.strip()
        if not item:
            continue
        parts = [p.strip() for p in re.split(r'[:：]', item)]
        if len(parts) == 3:
            name, seconds_raw, factor_raw = parts
        elif len(parts) == 2:
            name, seconds_raw, factor_raw = '', parts[0], parts[1]
        else:
            raise ValueError(f'无法解析阶段「{raw}」（格式：名称:秒数:倍率，如 渐增:20:0-1）')
        try:
            seconds = float(seconds_raw)
        except ValueError:
            raise ValueError(f'阶段「{raw}」的秒数不是数字') from None
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError(f'阶段「{raw}」的秒数必须 > 0')
        factor_parts = [p for p in re.split(r'\s*(?:->|-|~|→)\s*', factor_raw) if p != '']
        if len(factor_parts) == 1:
            start_raw = end_raw = factor_parts[0]
        elif len(factor_parts) == 2:
            start_raw, end_raw = factor_parts
        else:
            raise ValueError(f'阶段「{raw}」的倍率格式不对（示例 0-1 或 1.5）')
        try:
            start = float(start_raw)
            end = float(end_raw)
        except ValueError:
            raise ValueError(f'阶段「{raw}」的倍率不是数字') from None
        if start < 0 or end < 0 or not math.isfinite(start) or not math.isfinite(end):
            raise ValueError(f'阶段「{raw}」的倍率不能为负数')
        segments.append({
            'name': name.strip() or f'阶段{index + 1}',
            'seconds': seconds, 'from': start, 'to': end,
        })
    if not segments:
        raise ValueError('阶段脚本里没有有效阶段')
    return segments


def format_phase_spec(phases: list[dict]) -> str:
    parts = []
    for seg in phases:
        name = seg.get('name') or '阶段'
        seconds = float(seg.get('seconds', 0))
        start = float(seg.get('from', 1.0))
        end = float(seg.get('to', start))
        if abs(start - end) < 1e-9:
            parts.append(f'{name}:{_fmt_num(seconds)}:{_fmt_num(start)}')
        else:
            parts.append(f'{name}:{_fmt_num(seconds)}:{_fmt_num(start)}-{_fmt_num(end)}')
    return ','.join(parts)


class PhasePlan:
    """把阶段定义换算成「时间 → 并发因子」；因子相对基准并发（duration）或基准 RPS（rps）。"""

    def __init__(self, segments: list[dict]):
        self.segments = []
        cursor = 0.0
        for seg in segments:
            seconds = float(seg['seconds'])
            self.segments.append({
                'name': str(seg.get('name') or '阶段'),
                'seconds': seconds,
                'start': cursor,
                'end': cursor + seconds,
                'from': float(seg['from']),
                'to': float(seg['to']),
            })
            cursor += seconds
        if not self.segments:
            raise ValueError('阶段列表不能为空')
        self.total_seconds = cursor
        self.max_factor = max(max(s['from'], s['to']) for s in self.segments)

    @classmethod
    def steady(cls, seconds: float) -> 'PhasePlan':
        return cls([{'name': '稳态', 'seconds': float(seconds), 'from': 1.0, 'to': 1.0}])

    @classmethod
    def from_parts(cls, phases: list[dict] | None, steady_seconds: float | None) -> 'PhasePlan':
        if phases:
            return cls(phases)
        if steady_seconds is None or steady_seconds <= 0:
            raise ValueError('缺少压测时长')
        return cls.steady(steady_seconds)

    def factor_at(self, elapsed: float) -> tuple[str, float]:
        if elapsed < 0:
            elapsed = 0.0
        for seg in self.segments:
            if elapsed < seg['end']:
                ratio = min(1.0, max(0.0, (elapsed - seg['start']) / seg['seconds']))
                return seg['name'], seg['from'] + (seg['to'] - seg['from']) * ratio
        last = self.segments[-1]
        return last['name'], last['to']

    def active_users(self, base_users: int, elapsed: float) -> int:
        _, factor = self.factor_at(elapsed)
        return int(math.floor(base_users * factor + 1e-9))

    def integral(self) -> float:
        return sum(s['seconds'] * (s['from'] + s['to']) / 2.0 for s in self.segments)

    def to_config(self) -> list[dict]:
        return [
            {'name': s['name'], 'seconds': s['seconds'],
             'from': s['from'], 'to': s['to'], 'start': s['start'], 'end': s['end']}
            for s in self.segments
        ]

    def describe(self) -> str:
        parts = []
        for s in self.segments:
            if abs(s['from'] - s['to']) < 1e-9:
                parts.append(f"{s['name']} {_fmt_num(s['seconds'])}s ×{_fmt_num(s['from'])}")
            else:
                parts.append(
                    f"{s['name']} {_fmt_num(s['seconds'])}s {_fmt_num(s['from'])}→{_fmt_num(s['to'])}")
        return ' | '.join(parts)


# ---------------------------------------------------------------- 日志画像
def _is_excluded_log_path(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in LOG_EXCLUDE_PREFIXES)


def _is_browser_ua(ua: str) -> bool:
    """浏览器 UA（Mozilla/）且不是本工具压测流量。"""
    text = (ua or '').lower()
    if not text or LOADTEST_UA_TAG.lower() in text:
        return False
    return 'mozilla/' in text


def _keep_log_row(item: dict) -> bool:
    """只保留真实浏览器发起的只读业务请求（排除压测客户端与探活/登录/日志自身）。"""
    if (item.get('method') or '').upper() != 'GET':
        return False
    status = item.get('status')
    if not isinstance(status, int) or status < 200 or status >= 400:
        return False
    path = item.get('path') or ''
    if not path.startswith('/api/') or _is_excluded_log_path(path):
        return False
    snap = item.get('deviceSnapshot') or {}
    if not _is_browser_ua(str(snap.get('ua') or '')):
        return False
    return True


def roles_text(roles: dict) -> str:
    parts = []
    for key, share in sorted(roles.items(), key=lambda kv: -float(kv[1] or 0)):
        pct = float(share or 0) * 100
        if pct <= 0:
            continue
        parts.append(f'{ROLE_LABELS.get(key, key)} {pct:.0f}%')
    return ' / '.join(parts)


def fetch_user_roles(client: HttpClient, token: str, cid: int | None,
                     max_pages: int = 30) -> dict[int, str]:
    roles: dict[int, str] = {}
    page = 1
    while page <= max_pages:
        status, raw = client.request(
            'GET', f'/api/users?page={page}&pageSize=100', token=token)
        if status != 200:
            break
        try:
            data = json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            break
        items = data.get('items') if isinstance(data, dict) else None
        if not items:
            break
        for row in items:
            uid = row.get('id')
            if uid is None:
                continue
            memberships = row.get('memberships') or []
            if row.get('isSuperuser'):
                role = 'SUPERUSER'
            elif any(m.get('identity') == 'ADMIN' for m in memberships):
                role = 'ADMIN'
            elif memberships:
                role = 'PLAYER'
            else:
                role = 'OTHER'
            roles[int(uid)] = role
        total = data.get('total') if isinstance(data, dict) else None
        if total is not None and page * 100 >= int(total):
            break
        if len(items) < 100:
            break
        page += 1
    return roles


def _profile_from_kept_rows(kept_rows: list[dict], days: int, scanned: int,
                           role_map: dict | None = None) -> dict:
    """由已筛选的浏览器 GET 成功请求构建流量画像（--learn-logs 与日志分析共用）。"""
    path_counts: dict[str, int] = {}
    path_durations: dict[str, list[float]] = {}
    for item in kept_rows:
        path = normalize_path(item.get('path') or '')
        path_counts[path] = path_counts.get(path, 0) + 1
        duration = item.get('durationMs')
        if isinstance(duration, (int, float)):
            path_durations.setdefault(path, []).append(float(duration))
    samples = len(kept_rows)
    paths = []
    for path, count in sorted(path_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        durations = path_durations.get(path) or []
        paths.append({
            'method': 'GET', 'path': path, 'count': count,
            'share': round(count / samples, 6) if samples else 0,
            'p50': round(percentile(durations, 50), 1) if durations else 0,
            'p95': round(percentile(durations, 95), 1) if durations else 0,
        })
    role_counts = {'PLAYER': 0, 'ADMIN': 0, 'SUPERUSER': 0, 'OTHER': 0, 'UNKNOWN': 0}
    role_map = role_map or {}
    for item in kept_rows:
        uid = item.get('userId')
        role = role_map.get(int(uid)) if isinstance(uid, int) else None
        role_counts[role if role in role_counts else 'UNKNOWN'] += 1
    roles = ({key: round(value / samples, 4) for key, value in role_counts.items()}
             if samples else {})
    return {
        'source': 'network-logs',
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'days': int(days),
        'samples': samples,
        'scanned': int(scanned),
        'roles': roles,
        'paths': paths,
    }


def learn_profile_from_logs(client: HttpClient, token: str, cid: int | None,
                            days: int, max_rows: int, reporter) -> dict:
    """通过日志查询 API 采样真实浏览器 GET 请求，生成流量画像（接口占比 + 角色占比）。"""
    max_rows = max(1, int(max_rows))
    from_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).isoformat()
    scan_limit = max_rows * 4
    offset = 0
    scanned = 0
    total_reported = None
    kept_rows: list[dict] = []
    while len(kept_rows) < max_rows and scanned < scan_limit:
        query = urlencode({
            'limit': 200, 'offset': offset, 'method': 'GET', 'from': from_iso,
            'hasUa': 1, 'excludeUa': LOADTEST_UA_TAG,
        })
        status, raw = client.request('GET', f'/api/logs/network?{query}', token=token)
        if status != 200:
            raise SystemExit(f'网络日志读取失败（HTTP {status}）：{raw[:200]!r}')
        try:
            data = json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            raise SystemExit('网络日志响应不是合法 JSON')
        items = data.get('items') if isinstance(data, dict) else None
        if not items:
            break
        if total_reported is None:
            total_reported = int(data.get('total') or 0)
        for item in items:
            scanned += 1
            if not _keep_log_row(item):
                continue
            kept_rows.append(item)
            if len(kept_rows) >= max_rows:
                break
        offset += len(items)
        bar_total = min(total_reported or scan_limit, scan_limit)
        reporter.progress(min(offset, bar_total), max(1, bar_total),
                          f'已扫描 {offset} 条，保留 {len(kept_rows)} 条', label='学习日志')
        if total_reported is not None and offset >= total_reported:
            break
    reporter.finish_progress(f'学习日志：采样 {len(kept_rows)} 条')
    if not kept_rows:
        raise SystemExit('网络日志里没有可用于学习的浏览器 GET 请求（检查时间范围或服务端版本）')
    role_map: dict[int, str] = {}
    user_ids = [item.get('userId') for item in kept_rows if item.get('userId') is not None]
    if user_ids:
        try:
            role_map = fetch_user_roles(client, token, cid)
        except Exception:
            logger.debug('读取用户角色失败', exc_info=True)
    return _profile_from_kept_rows(kept_rows, days, scanned, role_map)


def load_profile(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except OSError as exc:
        raise SystemExit(f'流量画像读取失败：{exc}') from exc
    except ValueError as exc:
        raise SystemExit(f'流量画像不是合法 JSON：{exc}') from exc
    if not isinstance(data, dict) or not isinstance(data.get('paths'), list):
        raise SystemExit('流量画像格式不对：缺少 paths 列表')
    return data


def apply_profile_to_traffic(journeys: list[Journey], endpoints: list[dict], profile: dict):
    """按日志画像重排权重：动作权重 = 其接口在日志中的占比（共享接口均摊）；
    未被动作覆盖但有流量的接口单独成组。返回 (新动作, 接口权重, 匹配接口数)。"""
    share_by_key: dict[tuple[str, str], float] = {}
    for row in profile.get('paths') or []:
        if not isinstance(row, dict):
            continue
        key = ((row.get('method') or 'GET').upper(), row.get('path') or '')
        try:
            share = float(row.get('share') or 0)
        except (TypeError, ValueError):
            continue
        if share > 0:
            share_by_key[key] = share_by_key.get(key, 0.0) + share
    endpoint_share: dict[str, float] = {}
    for endpoint in endpoints:
        key = (endpoint['method'].upper(), normalize_path(endpoint['path']))
        endpoint_share[endpoint['label']] = share_by_key.get(key, 0.0)
    use_count: dict[str, int] = {}
    for journey in journeys:
        for label in journey.requests:
            use_count[label] = use_count.get(label, 0) + 1
    weighted: list[Journey] = []
    covered: set[str] = set()
    for journey in journeys:
        weight = 0.0
        for label in journey.requests:
            weight += endpoint_share.get(label, 0.0) / max(1, use_count.get(label, 1))
        if weight > 0:
            weighted.append(Journey(journey.label, weight, list(journey.requests), journey.think))
            covered.update(journey.requests)
    for endpoint in endpoints:
        label = endpoint['label']
        if label in covered:
            continue
        share = endpoint_share.get(label, 0.0)
        if share > 0:
            weighted.append(Journey(f'{label}（零散）', share, [label], 1.0))
            covered.add(label)
    if not weighted:
        return None, None, 0
    endpoint_weights = [float(endpoint_share.get(e['label'], 0.0)) for e in endpoints]
    if sum(endpoint_weights) <= 0:
        endpoint_weights = derive_endpoint_weights(weighted, endpoints)
    matched = sum(1 for e in endpoints if endpoint_share.get(e['label'], 0.0) > 0)
    return weighted, endpoint_weights, matched


class TrafficModel:
    """流量模型：闭环按「动作」发包；开环按接口权重派发（由动作/画像/权重文件折算）。"""

    def __init__(self, journeys: list[Journey], endpoints: list[dict],
                 endpoint_weights: list[float], description: str, source: str):
        self.journeys = journeys
        self.endpoints = endpoints
        self.endpoint_weights = endpoint_weights
        self.description = description
        self.source = source
        self._journey_weights = [max(0.0, j.weight) for j in journeys]
        self._endpoint_weight_sum = sum(max(0.0, w) for w in endpoint_weights)

    def pick_journey(self) -> Journey:
        return random.choices(self.journeys, weights=self._journey_weights, k=1)[0]

    def pick_endpoint(self) -> dict:
        if self._endpoint_weight_sum > 0:
            return random.choices(self.endpoints, weights=self.endpoint_weights, k=1)[0]
        return random.choice(self.endpoints)

    def journey_summary(self) -> list[dict]:
        total = sum(self._journey_weights) or 1.0
        return [
            {'label': j.label, 'weight': j.weight, 'share': j.weight / total,
             'think': j.think, 'requests': list(j.requests)}
            for j in self.journeys
        ]


# ---------------------------------------------------------------- 压测执行
class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.latencies: dict[str, list[float]] = {}
        self.statuses: dict[str, dict[int, int]] = {}
        self.errors: dict[str, int] = {}
        self.total = 0
        self.started_at = None
        self.ended_at = None
        # 每秒桶：用于时序图与实时曲线
        self.bucket_latencies: dict[int, list[float]] = {}
        self.bucket_counts: dict[int, int] = {}
        self.bucket_errors: dict[int, int] = {}
        # 多进程发压：子进程边跑边回传的实时增量（最终 wire 合并时清空）
        self.live_bucket_counts: dict[int, int] = {}
        self.live_bucket_errors: dict[int, int] = {}
        self.live_total = 0
        self.live_errors = 0
        # 自动阶梯：按档位分别累计
        self.current_step: int | None = None
        self.step_latencies: dict[int, list[float]] = {}
        self.step_errors: dict[int, int] = {}
        self.step_statuses: dict[int, dict[int, int]] = {}

    def snapshot(self) -> tuple[int, int]:
        with self.lock:
            return (
                self.total + self.live_total,
                sum(self.errors.values()) + self.live_errors,
            )

    def add_live_counts(self, counts: dict | None, errors: dict | None,
                        total: int = 0, err_total: int = 0) -> None:
        """累加子进程回传的实时增量，仅用于实时曲线与进度展示。"""
        with self.lock:
            for sec, count in (counts or {}).items():
                value = int(count)
                if value:
                    key = int(sec)
                    self.live_bucket_counts[key] = (
                        self.live_bucket_counts.get(key, 0) + value)
            for sec, count in (errors or {}).items():
                value = int(count)
                if value:
                    key = int(sec)
                    self.live_bucket_errors[key] = (
                        self.live_bucket_errors.get(key, 0) + value)
            self.live_total += max(0, int(total or 0))
            self.live_errors += max(0, int(err_total or 0))

    def begin_step(self, index: int) -> None:
        with self.lock:
            self.current_step = index
            self.step_latencies.setdefault(index, [])
            self.step_errors.setdefault(index, 0)
            self.step_statuses.setdefault(index, {})

    def record(self, label: str, latency: float, status: int, at: float | None = None,
               step_id: int | None = None):
        now = time.time() if at is None else at
        step = self.current_step if step_id is None else step_id
        with self.lock:
            self.latencies.setdefault(label, []).append(latency)
            bucket = self.statuses.setdefault(label, {})
            bucket[status] = bucket.get(status, 0) + 1
            is_error = status == 0 or status >= 500
            if is_error:
                self.errors[label] = self.errors.get(label, 0) + 1
            self.total += 1
            if self.started_at is not None:
                sec = max(0, int(now - self.started_at))
                self.bucket_latencies.setdefault(sec, []).append(latency)
                self.bucket_counts[sec] = self.bucket_counts.get(sec, 0) + 1
                if is_error:
                    self.bucket_errors[sec] = self.bucket_errors.get(sec, 0) + 1
            if step is not None:
                self.step_latencies.setdefault(step, []).append(latency)
                if is_error:
                    self.step_errors[step] = self.step_errors.get(step, 0) + 1
                step_statuses = self.step_statuses.setdefault(step, {})
                step_statuses[status] = step_statuses.get(status, 0) + 1

    def step_summary(self, step: int) -> dict:
        with self.lock:
            latencies = list(self.step_latencies.get(step, []))
            errors = self.step_errors.get(step, 0)
            statuses = dict(self.step_statuses.get(step, {}))
        return {
            'count': len(latencies), 'errors': errors, 'statuses': statuses,
            'p50': percentile(latencies, 50), 'p95': percentile(latencies, 95),
            'p99': percentile(latencies, 99),
            'max': max(latencies) if latencies else 0.0,
        }

    def live_series(self, window: int = 120) -> list[tuple[int, int, int]]:
        """最近 window 秒的 (秒偏移, 完成请求数, 错误数)，供图形界面画实时吞吐。"""
        if self.started_at is None:
            return []
        now_t = max(0, int(time.time() - self.started_at))
        start = max(0, now_t - window + 1)
        with self.lock:
            return [(t,
                     self.bucket_counts.get(t, 0) + self.live_bucket_counts.get(t, 0),
                     self.bucket_errors.get(t, 0) + self.live_bucket_errors.get(t, 0))
                    for t in range(start, now_t + 1)]

    def to_wire(self) -> dict:
        """可被 pickle 的统计快照（多进程发压子进程回传给父进程合并）。"""
        with self.lock:
            return {
                'latencies': {k: list(v) for k, v in self.latencies.items()},
                'statuses': {k: dict(v) for k, v in self.statuses.items()},
                'errors': dict(self.errors),
                'total': self.total,
                'bucket_latencies': {k: list(v) for k, v in self.bucket_latencies.items()},
                'bucket_counts': dict(self.bucket_counts),
                'bucket_errors': dict(self.bucket_errors),
                'step_latencies': {k: list(v) for k, v in self.step_latencies.items()},
                'step_errors': dict(self.step_errors),
                'step_statuses': {k: dict(v) for k, v in self.step_statuses.items()},
            }

    def merge_wire(self, wire: dict) -> None:
        """合并子进程的统计快照（bucket 秒偏移与 step_id 需已与父进程对齐）。"""
        if not isinstance(wire, dict):
            return
        with self.lock:
            for label, values in (wire.get('latencies') or {}).items():
                self.latencies.setdefault(label, []).extend(values)
            for label, counts in (wire.get('statuses') or {}).items():
                bucket = self.statuses.setdefault(label, {})
                for code, count in counts.items():
                    bucket[int(code)] = bucket.get(int(code), 0) + int(count)
            for label, count in (wire.get('errors') or {}).items():
                self.errors[label] = self.errors.get(label, 0) + int(count)
            self.total += int(wire.get('total') or 0)
            for sec, values in (wire.get('bucket_latencies') or {}).items():
                self.bucket_latencies.setdefault(int(sec), []).extend(values)
            for sec, count in (wire.get('bucket_counts') or {}).items():
                self.bucket_counts[int(sec)] = self.bucket_counts.get(int(sec), 0) + int(count)
            for sec, count in (wire.get('bucket_errors') or {}).items():
                self.bucket_errors[int(sec)] = self.bucket_errors.get(int(sec), 0) + int(count)
            for step, values in (wire.get('step_latencies') or {}).items():
                self.step_latencies.setdefault(int(step), []).extend(values)
            for step, count in (wire.get('step_errors') or {}).items():
                self.step_errors[int(step)] = self.step_errors.get(int(step), 0) + int(count)
            for step, counts in (wire.get('step_statuses') or {}).items():
                bucket = self.step_statuses.setdefault(int(step), {})
                for code, count in counts.items():
                    bucket[int(code)] = bucket.get(int(code), 0) + int(count)
            self.live_bucket_counts.clear()
            self.live_bucket_errors.clear()
            self.live_total = 0
            self.live_errors = 0


class RequestBudget:
    """固定请求数模式：所有 worker 共享一个总预算，发完即止（不超发）。"""

    def __init__(self, total: int):
        self.total = max(1, int(total))
        self.remaining = self.total
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            if self.remaining <= 0:
                return False
            self.remaining -= 1
            return True

    def exhausted(self) -> bool:
        with self.lock:
            return self.remaining <= 0


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((pct / 100) * (len(ordered) - 1))))
    return ordered[index]


def hit_endpoint(client, endpoint, token_holder, local_token, headers_base, stats,
                 scheduled=None, step_id=None):
    """发一个请求并记录延迟；RPS 模式从“计划发出时间”起算，含排队等待。"""
    headers = dict(headers_base) if endpoint['scope'] else {}
    started = time.perf_counter()
    status = 0
    try:
        status, _ = client.request(
            endpoint['method'], endpoint['path'],
            token=local_token, headers=headers)
        if status == 401:
            with token_holder['lock']:
                if token_holder.get('credentials'):
                    username, password = token_holder['credentials']
                    try:
                        data = api_login(client, username, password)
                        local_token = data['access']
                        token_holder['token'] = local_token
                    except SystemExit:
                        pass
    except Exception:
        status = 0
    finished = time.perf_counter()
    origin = scheduled if scheduled is not None else started
    latency = max(0.0, (finished - origin) * 1000)
    stats.record(endpoint['label'], latency, status, step_id=step_id)
    return local_token


def _raw_request(client, endpoint, token_holder, local_token, headers_base, stats,
                 step_id=None):
    """发请求并返回响应体（写路径用），记录延迟/状态。"""
    headers = dict(headers_base) if endpoint.get('scope') else {}
    started = time.perf_counter()
    status = 0
    raw = b''
    try:
        status, raw = client.request(
            endpoint['method'], endpoint['path'], token=local_token,
            headers=headers, body=endpoint.get('body'))
        if status == 401:
            with token_holder['lock']:
                creds = token_holder.get('credentials')
                if creds:
                    try:
                        data = api_login(client, creds[0], creds[1])
                        local_token = data['access']
                        token_holder['token'] = local_token
                    except SystemExit:
                        pass
    except Exception:
        status = 0
    latency = max(0.0, (time.perf_counter() - started) * 1000)
    stats.record(endpoint['label'], latency, status, step_id=step_id)
    return local_token, status, raw


def _execute_write_cycle(client, token_holder, local_token, headers_base, stats,
                         write_ctx, stop_event=None):
    """可选写路径：股票资金账户 创建→改名→删除（标记 [loadtest]，删不掉记入待清理）。"""
    if not write_ctx:
        return local_token
    cid = write_ctx.get('cid')
    company_id = write_ctx.get('company_id')
    if not cid or not company_id:
        return local_token
    prefix = write_ctx.get('prefix') or '[loadtest]'
    name = f'{prefix}-{uuid.uuid4().hex[:8]}'
    base = f'/api/competitions/{cid}/stock/accounts'
    token, status, raw = _raw_request(
        client, {'label': '写:资金账户创建', 'method': 'POST', 'path': base, 'scope': True,
                 'body': {'name': name, 'ownerType': 'COMPANY', 'companyId': company_id}},
        token_holder, local_token, headers_base, stats)
    local_token = token
    account_id = None
    if status in (200, 201):
        try:
            account_id = int(json.loads(raw.decode('utf-8', errors='replace')).get('id'))
        except (ValueError, TypeError, AttributeError):
            account_id = None
    if account_id is None:
        return local_token
    if stop_event is None or not stop_event.is_set():
        token, _, _ = _raw_request(
            client, {'label': '写:资金账户修改', 'method': 'PATCH',
                     'path': f'{base}/{account_id}', 'scope': True,
                     'body': {'name': f'{name}-u'}},
            token_holder, local_token, headers_base, stats)
        local_token = token
    token, status, _ = _raw_request(
        client, {'label': '写:资金账户删除', 'method': 'DELETE',
                 'path': f'{base}/{account_id}', 'scope': True},
        token_holder, local_token, headers_base, stats)
    local_token = token
    if status not in (200, 201, 204, 404):
        write_ctx.setdefault('leftovers', []).append({'cid': cid, 'id': account_id})
    return local_token


def cleanup_write_leftovers(session, write_ctx, reporter) -> int:
    """压测结束后兜底清理未删掉的写路径资金账户。"""
    leftovers = list((write_ctx or {}).get('leftovers') or [])
    if not leftovers:
        return 0
    removed = 0
    client = HttpClient(session.base_url, insecure=session.insecure,
                        timeout=min(float(session.timeout or 30), 30.0))
    try:
        for item in leftovers:
            cid = item.get('cid')
            aid = item.get('id')
            if not cid or not aid:
                continue
            try:
                status, _ = client.request(
                    'DELETE', f'/api/competitions/{cid}/stock/accounts/{aid}',
                    token=session.token, headers={'X-Competition-Id': str(cid)})
                if status in (200, 204, 404):
                    removed += 1
            except Exception:
                pass
    finally:
        client.close()
    reporter.log(f'写路径清理：待清理 {len(leftovers)} 个，已清理 {removed} 个')
    return removed


def _interruptible_sleep(until_wall: float, stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        remaining = until_wall - time.time()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 0.05))


def _run_journey_requests(client, journey, endpoints_by_label, token_holder, local_token,
                          headers_base, stats, stop_event, deadline=None, budget=None,
                          step_id=None):
    """发完一个动作的全部接口（随机顺序）；返回 (local_token, aborted)。"""
    labels = list(journey.requests)
    if len(labels) > 1:
        random.shuffle(labels)
    for label in labels:
        if stop_event.is_set():
            return local_token, True
        if deadline is not None and time.time() >= deadline:
            return local_token, True
        if budget is not None and not budget.take():
            return local_token, True
        endpoint = endpoints_by_label.get(label)
        if endpoint is None:
            continue
        local_token = hit_endpoint(
            client, endpoint, token_holder, local_token, headers_base, stats,
            step_id=step_id)
    return local_token, False


def _worker_identity(token_holder, accounts, account_index, default_token):
    """返回 (初始 token, 该 worker 使用的 token_holder)。"""
    if accounts:
        acc = accounts[account_index % len(accounts)]
        token = acc.get('token') or default_token
        return token, {
            'token': token, 'lock': threading.Lock(),
            'credentials': (acc['username'], acc['password']),
        }
    return default_token, token_holder


def closed_loop_worker(base_url, insecure, endpoints_by_label, traffic, token_holder,
                       stats, cid, timeout, think_mean, think_cv, think_dist,
                       budget, plan, base_users, worker_index, stop_event,
                       accounts=None, account_offset=0, write_ctx=None, write_ratio=0.0):
    """闭环虚拟用户：选一个动作 → 连续发完动作内接口 → 按思考时间分布停顿。"""
    client = HttpClient(base_url, insecure=insecure, timeout=timeout)
    local_token, holder = _worker_identity(
        token_holder, accounts, account_offset + worker_index, token_holder['token'])
    headers_base = {'X-Competition-Id': str(cid)} if cid else {}
    try:
        while not stop_event.is_set():
            elapsed = time.time() - stats.started_at
            if plan is not None and elapsed >= plan.total_seconds:
                break
            if plan is not None and worker_index >= plan.active_users(base_users, elapsed):
                time.sleep(0.05)
                continue
            deadline = (stats.started_at + plan.total_seconds) if plan is not None else None
            journey = traffic.pick_journey()
            local_token, aborted = _run_journey_requests(
                client, journey, endpoints_by_label, holder, local_token,
                headers_base, stats, stop_event, deadline=deadline, budget=budget)
            if aborted:
                break
            if write_ctx and write_ratio > 0 and random.random() < write_ratio:
                local_token = _execute_write_cycle(
                    client, holder, local_token, headers_base, stats, write_ctx, stop_event)
            if budget is not None and budget.exhausted():
                break
            wait = sample_think(think_mean * journey.think, think_cv, think_dist)
            if wait > 0:
                sleep_until = time.time() + wait
                if deadline is not None:
                    sleep_until = min(sleep_until, deadline)
                _interruptible_sleep(sleep_until, stop_event)
    finally:
        client.close()


def users_stage_worker(base_url, insecure, endpoints_by_label, traffic, token_holder,
                       stats, cid, timeout, think_mean, think_cv, think_dist,
                       stage_end, stage_stop, step_id=None, accounts=None,
                       account_index=0, write_ctx=None, write_ratio=0.0):
    """自动容量探测（并发用户档位）：单个虚拟用户在 stage_end 前循环执行页面动作。"""
    client = HttpClient(base_url, insecure=insecure, timeout=timeout)
    local_token, holder = _worker_identity(
        token_holder, accounts, account_index, token_holder['token'])
    headers_base = {'X-Competition-Id': str(cid)} if cid else {}
    try:
        while not stage_stop.is_set() and time.time() < stage_end:
            journey = traffic.pick_journey()
            local_token, aborted = _run_journey_requests(
                client, journey, endpoints_by_label, holder, local_token,
                headers_base, stats, stage_stop, deadline=stage_end, step_id=step_id)
            if aborted:
                break
            if write_ctx and write_ratio > 0 and random.random() < write_ratio:
                local_token = _execute_write_cycle(
                    client, holder, local_token, headers_base, stats, write_ctx, stage_stop)
            wait = sample_think(think_mean * journey.think, think_cv, think_dist)
            if wait > 0:
                _interruptible_sleep(min(time.time() + wait, stage_end), stage_stop)
    finally:
        client.close()


def rps_worker(task_queue, base_url, insecure, token_holder, stats, cid, timeout=60,
               stop_event=None, step_id=None, accounts=None, account_index=0):
    client = HttpClient(base_url, insecure=insecure, timeout=timeout)
    local_token, holder = _worker_identity(
        token_holder, accounts, account_index, token_holder['token'])
    headers_base = {'X-Competition-Id': str(cid)} if cid else {}
    try:
        while stop_event is None or not stop_event.is_set():
            try:
                item = task_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            if stop_event is not None and stop_event.is_set():
                break
            scheduled, endpoint = item
            local_token = hit_endpoint(
                client, endpoint, holder, local_token, headers_base, stats,
                scheduled=scheduled, step_id=step_id)
    finally:
        client.close()


def rps_scheduler_phased(task_queue, traffic, plan, rps, start_perf, workers, stop_event):
    """开环派发：按 plan 的阶段因子调节 RPS，延迟从计划发出时间起算。"""
    end_perf = start_perf + plan.total_seconds
    t_next = start_perf
    while not stop_event.is_set():
        now = time.perf_counter()
        if now >= end_perf:
            break
        elapsed = now - start_perf
        _, factor = plan.factor_at(elapsed)
        rate = rps * factor
        if rate <= 0:
            t_next = max(t_next, now)
            time.sleep(0.02)
            continue
        if now < t_next:
            time.sleep(min(0.01, t_next - now))
            continue
        task_queue.put((t_next, traffic.pick_endpoint()))
        t_next += 1.0 / rate
        if now - t_next > 0.25:
            t_next = now
    for _ in range(workers):
        task_queue.put(None)


class Session:
    """登录 + 探测后的压测上下文。"""

    def __init__(self, base_url, insecure, timeout, username, password, token, user, role,
                 cid, endpoints, traffic, profile=None, profile_source='',
                 accounts=None, samples=None):
        self.base_url = base_url
        self.insecure = insecure
        self.timeout = timeout
        self.username = username
        self.password = password
        self.token = token
        self.user = user
        self.role = role
        self.cid = cid
        self.endpoints = endpoints
        self.traffic = traffic
        self.profile = profile
        self.profile_source = profile_source
        self.accounts = accounts or []
        self.samples = samples or {}


def resolve_report_dir(report_dir: str) -> str:
    """确保报告目录可写；不可写时退回用户目录，保证「放哪都能跑」。"""
    try:
        os.makedirs(report_dir, exist_ok=True)
        probe_file = os.path.join(report_dir, '.write_test')
        with open(probe_file, 'w', encoding='utf-8') as fh:
            fh.write('')
        os.remove(probe_file)
        return report_dir
    except OSError:
        fallback = os.path.join(os.path.expanduser('~'), 'bcm_loadtest_reports')
        os.makedirs(fallback, exist_ok=True)
        return fallback


def build_traffic_model(args, endpoints, profile, profile_source, reporter) -> TrafficModel:
    if getattr(args, 'weights', None):
        weights = load_weights(args.weights, endpoints)
        journeys = [Journey(e['label'], w, [e['label']], 1.0)
                    for e, w in zip(endpoints, weights) if w > 0]
        endpoint_weights = [float(w) for w in weights]
        label = f'接口权重（{os.path.basename(args.weights)}）'
        source = 'weights'
    elif getattr(args, 'journeys', None):
        journeys = load_journeys_file(args.journeys, endpoints)
        endpoint_weights = derive_endpoint_weights(journeys, endpoints)
        label = f'自定义页面动作（{os.path.basename(args.journeys)}）'
        source = 'journeys'
    else:
        journeys = build_default_journeys(endpoints)
        endpoint_weights = derive_endpoint_weights(journeys, endpoints)
        avg_size = sum(len(j.requests) for j in journeys) / max(1, len(journeys))
        label = f'页面行为流（{len(journeys)} 个动作，平均 {avg_size:.1f} 请求/动作）'
        source = 'default'
    if profile is not None:
        weighted, profile_weights, matched = apply_profile_to_traffic(journeys, endpoints, profile)
        if weighted:
            journeys = weighted
            endpoint_weights = profile_weights
            label = f'{profile_source}，匹配 {matched}/{len(endpoints)} 个接口，{len(journeys)} 个动作'
            source = 'profile'
        else:
            reporter.log('[警告] 流量画像没有匹配到已探测接口，回退使用默认流量模型')
    reporter.log(f'✓ 流量模型：{label}')
    return TrafficModel(journeys, endpoints, endpoint_weights, label, source)


def prepare_session(args, reporter, stop_event=None) -> Session:
    client = HttpClient(args.base_url, insecure=args.insecure, timeout=args.timeout)
    try:
        reporter.log('正在登录…')
        login_data = api_login(client, args.username, args.password)
        token = login_data['access']
        user = login_data.get('user') or {}
        role = '超级管理员' if user.get('isSuperuser') else (user.get('username') or '已登录用户')
        reporter.log(f'✓ 登录成功：{user.get("username") or args.username}（{role}）')
        accounts: list[dict] = []
        if getattr(args, 'accounts', None):
            accounts = login_pool_accounts(client, load_accounts_file(args.accounts), reporter)
            names = '、'.join(a['username'] for a in accounts[:5])
            more = '…' if len(accounts) > 5 else ''
            reporter.log(f'✓ 账号池：{len(accounts)} 个账号可用（{names}{more}）')
        probe_token = accounts[0]['token'] if accounts else token
        cid = pick_competition(client, probe_token, args.cid)
        if cid is None and accounts:
            cid = pick_competition(client, token, args.cid)
        reporter.log(f'✓ 比赛范围：{cid or "未指定（仅全局接口）"}')

        if getattr(args, 'mode', None) == 'ws':
            reporter.log('WebSocket 模式：跳过接口探测与流量模型构建')
            traffic = TrafficModel([], [], [], 'WebSocket 长连接（不探测接口）', 'ws')
            return Session(
                base_url=args.base_url, insecure=args.insecure, timeout=args.timeout,
                username=args.username, password=args.password, token=token, user=user,
                role=role, cid=cid, endpoints=[], traffic=traffic,
                accounts=accounts, samples={})

        profile = None
        profile_source = ''
        if getattr(args, 'learn_logs', None):
            reporter.log(f'正在从网络日志学习流量画像（近 {int(args.learn_logs)} 天）…')
            profile = learn_profile_from_logs(
                client, token, cid, int(args.learn_logs),
                int(getattr(args, 'log_max_rows', None) or 3000), reporter)
            profile_source = f'网络日志（近 {profile["days"]} 天，{profile["samples"]} 条样本）'
            save_path = getattr(args, 'profile_out', None)
            if not save_path:
                stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                save_path = os.path.join(resolve_report_dir(args.report_dir), f'profile_{stamp}.json')
            try:
                parent = os.path.dirname(os.path.abspath(save_path))
                os.makedirs(parent, exist_ok=True)
                with open(save_path, 'w', encoding='utf-8') as fh:
                    json.dump(profile, fh, ensure_ascii=False, indent=1)
                reporter.log(f'✓ 已保存流量画像：{save_path}')
            except OSError as exc:
                reporter.log(f'[警告] 流量画像保存失败：{exc}')
            roles = profile.get('roles') or {}
            if roles:
                reporter.log(f'  日志角色占比：{roles_text(roles)}')
        elif getattr(args, 'profile', None):
            profile = load_profile(args.profile)
            profile_source = f'画像文件（{args.profile}）'

        reporter.log('探测接口：')
        reporter.log('  （先取列表首条，用于详情类接口）')
        static_paths = _parse_static_paths(args)

        def _with_static(candidates: list[dict]) -> list[dict]:
            for static_path in static_paths:
                if not any(item.get('path') == static_path for item in candidates):
                    candidates.append({
                        'label': f'静态资源({static_path})', 'method': 'GET',
                        'path': static_path, 'scope': False})
            return candidates

        samples = discover_samples(client, probe_token, cid) if cid else {}
        candidates = _with_static(build_endpoints(cid, samples))
        endpoints = probe(client, probe_token, candidates, cid, reporter)
        if not endpoints and accounts:
            reporter.log('[提示] 账号池首个账号探测不到可用接口，回退用管理员权限探测')
            samples = discover_samples(client, token, cid) if cid else {}
            candidates = _with_static(build_endpoints(cid, samples))
            endpoints = probe(client, token, candidates, cid, reporter)
        if not endpoints:
            raise SystemExit('没有可用的只读接口，终止')
        if getattr(args, 'writes', False):
            if not samples.get('company_id'):
                reporter.log('[警告] --writes 需要比赛内至少有一个公司样本，已禁用写路径')
                args.writes = False
        traffic = build_traffic_model(args, endpoints, profile, profile_source, reporter)
        return Session(
            base_url=args.base_url, insecure=args.insecure, timeout=args.timeout,
            username=args.username, password=args.password, token=token, user=user,
            role=role, cid=cid, endpoints=endpoints, traffic=traffic,
            profile=profile, profile_source=profile_source,
            accounts=accounts, samples=samples)
    finally:
        client.close()


def _capacity_unit(dimension: str | None) -> str:
    return '并发用户' if dimension == 'users' else 'RPS'


def _step_target_value(step: dict) -> float:
    if step.get('target_users') is not None:
        return float(step['target_users'])
    if step.get('target_rps') is not None:
        return float(step['target_rps'])
    return float(step.get('target') or 0)


def step_target_label(step: dict) -> str:
    if step.get('target_users') is not None:
        return f'{float(step["target_users"]):g} 用户'
    return f'{_step_target_value(step):g} RPS'


def _step_kind_label(step: dict) -> str:
    return {'refine': '细化', 'confirm': '复测', 'warmup': '预热',
            'baseline': '基线'}.get(step.get('kind'), '粗扫')


def _bottleneck_label(reason: str | None) -> str:
    if not reason:
        return '未触发阈值'
    if '压测端' in reason:
        return '压测端瓶颈（客户端发压能力不足，可加 --client-procs）'
    if '429' in reason or '限流' in reason:
        return '触发限流'
    if 'P95' in reason:
        return '延迟超出 SLO（响应变慢/排队）'
    if '错误率' in reason:
        return '服务端错误增多'
    if '平台期' in reason:
        return '吞吐饱和（增加加压后 QPS 不再增长）'
    if '低于目标' in reason or '饱和' in reason or '排空超时' in reason:
        return '处理能力饱和（请求积压）'
    if '没有完成' in reason:
        return '无响应/不可用'
    if '手动停止' in reason:
        return '手动停止'
    return reason


def _evaluate_stage(metric: dict, qps: float, target: float, dimension: str, args,
                    *, drained: bool, aborted: bool, plateau_gain=None):
    count = metric['count']
    err_rate = (metric['errors'] / count) if count else 0.0
    status_429 = metric['statuses'].get(429, 0)
    slo_error_rate = getattr(args, 'slo_error_rate', None)
    slo_error_rate = float(slo_error_rate) if slo_error_rate is not None else 1.0
    slo_p95 = getattr(args, 'slo_p95', None)
    slo_p95 = float(slo_p95) if slo_p95 is not None else 1000.0
    reason = None
    if aborted:
        reason = '手动停止'
    elif not drained:
        reason = '队列排空超时（系统已饱和）'
    elif count == 0:
        reason = '本档没有完成请求'
    elif status_429 / count > 0.05:
        reason = '触发限流（429 占比过高）'
    elif err_rate * 100 > slo_error_rate:
        reason = f'错误率 {err_rate * 100:.2f}% 超过阈值 {slo_error_rate:g}%'
    elif metric['p95'] > slo_p95:
        reason = f'P95 {metric["p95"]:.0f}ms 超过阈值 {slo_p95:g}ms'
    elif dimension == 'rps' and qps < target * 0.9:
        if metric['p95'] <= 150 and metric['errors'] == 0:
            reason = (f'实际吞吐 {qps:.1f} 低于目标的 90%（延迟仍低 P95 {metric["p95"]:.0f}ms，'
                      '疑似压测端瓶颈：可加 --client-procs 或 --users）')
        else:
            reason = f'实际吞吐 {qps:.1f} 低于目标的 90%（系统饱和）'
    elif (dimension == 'users' and plateau_gain is not None
          and plateau_gain < PLATEAU_MIN_GAIN):
        reason = f'吞吐进入平台期（QPS 较上一档仅提升 {plateau_gain * 100:.1f}%）'
    return reason, err_rate


def _build_step_info(kind, dimension, target, effective, produced, metric, qps,
                     err_rate, reason) -> dict:
    info = {
        'kind': kind,
        'dimension': dimension,
        'target': round(target, 2) if dimension == 'rps' else int(round(target)),
        'seconds': round(effective, 2),
        'count': metric['count'],
        'qps': round(qps, 2),
        'p50': round(metric['p50'], 1),
        'p95': round(metric['p95'], 1),
        'p99': round(metric['p99'], 1),
        'max': round(metric['max'], 1),
        'errors': metric['errors'],
        'error_rate': round(err_rate, 5),
        'statuses': {str(k): v for k, v in metric['statuses'].items()},
        'passed': reason is None,
        'stop_reason': reason,
    }
    if produced is not None:
        info['produced'] = produced
    if dimension == 'users':
        info['target_users'] = int(round(target))
    else:
        info['target_rps'] = round(target, 2)
    return info


def _log_auto_step(reporter, index, info: dict):
    kind_label = '复测' if info.get('kind') == 'confirm' else (
        '细化' if info.get('kind') == 'refine' else '阶梯')
    tail = '通过' if info.get('passed') else f'未通过（{info.get("stop_reason")}）'
    if info.get('stragglers'):
        tail += f'（{info["stragglers"]} 个请求挂起未返回，已忽略）'
    reporter.log(
        f'  {kind_label} {index + 1}：目标 {step_target_label(info)} → 实际 {info["qps"]:.1f} QPS，'
        f'P50 {info["p50"]:.0f}ms / P95 {info["p95"]:.0f}ms，'
        f'错误率 {info["error_rate"] * 100:.2f}%  {tail}')


def _run_rps_stage(session, args, stats, token_holder, reporter, stop_event,
                   stage_id, kind, target_rps, duration, progress_tag,
                   accounts=None, account_offset=0):
    """开环 RPS 档位：按 target_rps 派发请求并评估一档结果。"""
    traffic = session.traffic
    pool = max(1, int(args.users))
    stats.begin_step(stage_id)
    step_start_wall = time.time()
    step_stop = threading.Event()
    task_queue: queue.Queue = queue.Queue()
    workers = [
        threading.Thread(
            target=rps_worker,
            args=(task_queue, session.base_url, session.insecure, token_holder,
                  stats, session.cid, args.timeout, step_stop, stage_id,
                  accounts, account_offset + index),
            daemon=True)
        for index in range(pool)
    ]
    for thread in workers:
        thread.start()
    perf_start = time.perf_counter()
    t_next = perf_start
    window_end = perf_start + duration
    produced = 0
    scheduled_all = True
    last_ui = 0.0
    while True:
        if stop_event.is_set() or step_stop.is_set():
            scheduled_all = False
            break
        now = time.perf_counter()
        if now >= window_end:
            break
        if now < t_next:
            if now - last_ui >= 0.15:
                last_ui = now
                total_now, errors_now = stats.snapshot()
                reporter.progress(
                    min(now - perf_start, duration), duration,
                    f'{progress_tag} 目标 {target_rps:g} RPS  已发 {produced}  '
                    f'完成 {total_now}  错误 {errors_now}', label='压测')
                reporter.status({
                    'mode': 'auto', 'kind': kind, 'target_rps': target_rps,
                    'elapsed': time.time() - stats.started_at,
                    'total': total_now, 'errors': errors_now})
            time.sleep(min(0.01, t_next - now))
            continue
        task_queue.put((t_next, traffic.pick_endpoint()))
        produced += 1
        t_next += 1.0 / target_rps
        if now - t_next > 0.25:
            t_next = now
    sentinels_ok = True
    for _ in range(pool):
        while True:
            if stop_event.is_set():
                sentinels_ok = False
                break
            try:
                task_queue.put(None, timeout=0.2)
                break
            except queue.Full:
                continue
        if not sentinels_ok:
            break
    drain_timeout = max(3.0, min(duration, 10.0))
    drain_start = time.perf_counter()
    drained = True
    stragglers = 0
    while any(t.is_alive() for t in workers):
        if stop_event.is_set():
            drained = False
            break
        if time.perf_counter() - drain_start >= drain_timeout:
            metric_now = stats.step_summary(stage_id)
            outstanding = max(0, produced - metric_now['count'])
            step_stop.set()
            # 单个挂起连接（偶发丢包/代理挂起）不判为系统饱和；队列积压才算饱和
            if outstanding <= max(2, int(produced * 0.05)):
                stragglers = outstanding
            else:
                drained = False
            break
        time.sleep(0.05)
    if not drained:
        step_stop.set()
    wall = max(1e-6, time.time() - step_start_wall)
    effective = wall if stop_event.is_set() else min(wall, duration)
    effective = max(effective, 1e-6)
    metric = stats.step_summary(stage_id)
    count = metric['count']
    qps = count / effective
    reason, err_rate = _evaluate_stage(
        metric, qps, target_rps, 'rps', args, drained=drained,
        aborted=(stop_event.is_set() or not scheduled_all or not sentinels_ok))
    info = _build_step_info(
        kind, 'rps', target_rps, effective, produced, metric, qps, err_rate, reason)
    if stragglers:
        info['stragglers'] = stragglers
    return info


def _run_users_stage(session, args, stats, token_holder, reporter, stop_event,
                     stage_id, kind, target_users, duration, prev_passed_qps,
                     progress_tag, endpoints_by_label, accounts=None, account_offset=0,
                     write_ctx=None, write_ratio=0.0):
    """闭环并发用户档位：target_users 个虚拟用户按页面行为流运行一档。"""
    traffic = session.traffic
    pool = max(1, int(round(target_users)))
    if pool > 800:
        reporter.log(f'[警告] 并发池 {pool} 个线程偏大，注意压测机自身 CPU/连接数限制')
    think_mean = getattr(args, 'think', None)
    think_mean = float(think_mean) if think_mean is not None else 1.0
    think_dist = getattr(args, 'think_dist', None) or 'lognormal'
    stats.begin_step(stage_id)
    stage_start_wall = time.time()
    stage_end = stage_start_wall + duration
    stage_stop = threading.Event()
    threads = [
        threading.Thread(
            target=users_stage_worker,
            args=(session.base_url, session.insecure, endpoints_by_label, traffic,
                  token_holder, stats, session.cid, args.timeout, think_mean, THINK_CV,
                  think_dist, stage_end, stage_stop, stage_id,
                  accounts, account_offset + index, write_ctx, write_ratio),
            daemon=True)
        for index in range(pool)
    ]
    for thread in threads:
        thread.start()
    aborted = False
    last_ui = 0.0
    while True:
        now = time.time()
        if stop_event.is_set():
            aborted = True
            stage_stop.set()
            break
        if now >= stage_end:
            break
        if now - last_ui >= 0.15:
            last_ui = now
            total_now, errors_now = stats.snapshot()
            reporter.progress(
                min(now - stage_start_wall, duration), duration,
                f'{progress_tag} 目标 {pool} 用户  完成 {total_now}  错误 {errors_now}',
                label='压测')
            reporter.status({
                'mode': 'auto', 'kind': kind, 'target_users': pool,
                'elapsed': time.time() - stats.started_at,
                'total': total_now, 'errors': errors_now})
        time.sleep(0.05)
    drain_timeout = max(3.0, min(duration, 10.0))
    drain_start = time.perf_counter()
    drained = True
    stragglers = 0
    while any(t.is_alive() for t in threads):
        if stop_event.is_set():
            drained = False
            stage_stop.set()
            break
        if time.perf_counter() - drain_start >= drain_timeout:
            alive_now = sum(1 for t in threads if t.is_alive())
            stage_stop.set()
            if alive_now <= max(1, int(pool * 0.05)):
                stragglers = alive_now
            else:
                drained = False
            break
        time.sleep(0.05)
    wall = max(1e-6, time.time() - stage_start_wall)
    effective = wall if aborted else min(wall, duration)
    effective = max(effective, 1e-6)
    metric = stats.step_summary(stage_id)
    count = metric['count']
    qps = count / effective
    plateau_gain = None
    if prev_passed_qps and prev_passed_qps > 0 and count > 0:
        plateau_gain = (qps - prev_passed_qps) / prev_passed_qps
    reason, err_rate = _evaluate_stage(
        metric, qps, target_users, 'users', args, drained=drained,
        aborted=(aborted or stop_event.is_set()), plateau_gain=plateau_gain)
    info = _build_step_info(
        kind, 'users', target_users, effective, None, metric, qps, err_rate, reason)
    if stragglers:
        info['stragglers'] = stragglers
    return info


class _NullReporter:
    """子进程/多进程里静默输出。"""

    def log(self, message: str = '') -> None:
        pass

    def progress(self, *args, **kwargs) -> None:
        pass

    def finish_progress(self, detail: str = '') -> None:
        pass

    def status(self, info: dict) -> None:
        pass


def _shard_session(session):
    """子进程用的轻量 Session（只含压测所需字段，可 pickle）。"""
    return types.SimpleNamespace(
        base_url=session.base_url, insecure=session.insecure, timeout=session.timeout,
        cid=session.cid, endpoints=session.endpoints, traffic=session.traffic)


class _ChildLiveReporter:
    """子进程实时增量回传：定时把每秒计数增量发给父进程，供实时曲线/进度展示。"""

    def __init__(self, conn, stats, interval: float = 0.25):
        self.conn = conn
        self.stats = stats
        self.interval = interval
        self.stop_event = threading.Event()
        self.thread = None
        self.sent_counts: dict[int, int] = {}
        self.sent_errors: dict[int, int] = {}
        self.sent_total = 0
        self.sent_err_total = 0
        self.failed = False

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while not self.stop_event.wait(self.interval):
            self._send_delta()

    def _send_delta(self) -> None:
        if self.failed:
            return
        try:
            with self.stats.lock:
                counts = dict(self.stats.bucket_counts)
                errors = dict(self.stats.bucket_errors)
                total = self.stats.total
                err_total = sum(self.stats.errors.values())
            delta_counts = {}
            for sec, value in counts.items():
                prev = self.sent_counts.get(sec, 0)
                if value > prev:
                    delta_counts[sec] = value - prev
            delta_errors = {}
            for sec, value in errors.items():
                prev = self.sent_errors.get(sec, 0)
                if value > prev:
                    delta_errors[sec] = value - prev
            delta_total = max(0, total - self.sent_total)
            delta_err_total = max(0, err_total - self.sent_err_total)
            if not delta_counts and not delta_errors and not delta_total and not delta_err_total:
                return
            self.sent_counts = counts
            self.sent_errors = errors
            self.sent_total = total
            self.sent_err_total = err_total
            self.conn.send({'live': {
                'counts': delta_counts, 'errors': delta_errors,
                'total': delta_total, 'errors_total': delta_err_total}})
        except Exception:
            self.failed = True

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
        self._send_delta()


def _apply_live_message(stats: Stats, msg) -> bool:
    live = msg.get('live') if isinstance(msg, dict) else None
    if not isinstance(live, dict):
        return False
    stats.add_live_counts(live.get('counts'), live.get('errors'),
                          live.get('total'), live.get('errors_total'))
    return True


def _mp_rps_child(conn, shard_session, args_shard, plan, started_at, token_payload,
                  accounts=None):
    """多进程 rps 模式子进程：按 rps/进程数 跑完整个阶段曲线，回传 Stats 快照。"""
    try:
        cpu_start = time.process_time()
        token_holder = {
            'token': token_payload.get('token') or '',
            'lock': threading.Lock(),
            'credentials': token_payload.get('credentials'),
        }
        stats = Stats()
        stats.started_at = started_at
        endpoints_by_label = {e['label']: e for e in shard_session.endpoints}
        target_requests = max(1, int(round(float(args_shard.rps) * plan.integral())))
        live = _ChildLiveReporter(conn, stats)
        live.start()
        try:
            _run_rps_mode(shard_session, args_shard, stats, token_holder, _NullReporter(),
                          threading.Event(), plan, target_requests, endpoints_by_label,
                          accounts=accounts)
        finally:
            live.stop()
            stats.ended_at = time.time()
        conn.send({'wire': stats.to_wire(),
                   'cpu_seconds': time.process_time() - cpu_start})
    except BaseException as exc:  # noqa: BLE001
        try:
            conn.send({'error': f'{type(exc).__name__}: {exc}'})
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _run_rps_mode_with_procs(session, args, stats, token_holder, reporter, stop_event,
                             plan, target_requests, endpoints_by_label, procs,
                             diag=None, accounts=None):
    """多进程发压（rps 模式）：每个子进程跑 rps/进程数，父进程合并统计。"""
    ctx = multiprocessing.get_context('spawn')
    shard_session = _shard_session(session)
    token_payload = {'token': token_holder.get('token') or '',
                     'credentials': token_holder.get('credentials')}
    children = []
    try:
        for index in range(procs):
            recv, send = ctx.Pipe(duplex=False)
            args_shard = copy.copy(args)
            args_shard.rps = float(args.rps) / procs
            args_shard.users = max(1, int(math.ceil(max(1, int(args.users)) / procs)))
            proc = ctx.Process(
                target=_mp_rps_child,
                args=(send, shard_session, args_shard, plan, stats.started_at, token_payload,
                      accounts),
                daemon=True)
            proc.start()
            send.close()
            children.append({'proc': proc, 'conn': recv, 'result': None, 'index': index})
        done = 0
        while done < procs:
            if stop_event.is_set():
                break
            for child in children:
                if child['result'] is not None:
                    continue
                if child['conn'].poll():
                    try:
                        msg = child['conn'].recv()
                    except EOFError:
                        msg = {'error': '子进程提前退出（无返回）'}
                    if _apply_live_message(stats, msg):
                        continue
                    child['result'] = msg
                    done += 1
            elapsed = time.time() - stats.started_at
            total_now, errors_now = stats.snapshot()
            reporter.progress(
                min(elapsed, plan.total_seconds), plan.total_seconds,
                f'多进程发压 ×{procs}  已用 {elapsed:.1f}s  完成 {total_now}  错误 {errors_now}',
                label='压测')
            reporter.status({'mode': 'rps', 'elapsed': elapsed, 'procs': procs})
            time.sleep(0.1)
    finally:
        for child in children:
            proc = child['proc']
            if proc.is_alive() and child['result'] is not None:
                proc.join(timeout=0.5)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=1.0)
            try:
                child['conn'].close()
            except Exception:
                pass
    errors = [child['result'].get('error') for child in children
              if isinstance(child['result'], dict) and child['result'].get('error')]
    if errors and not stop_event.is_set():
        raise SystemExit(f'多进程发压子进程出错：{errors[0]}')
    cpu_total = 0.0
    for child in children:
        result = child['result'] or {}
        if result.get('wire'):
            stats.merge_wire(result['wire'])
        cpu_total += float(result.get('cpu_seconds') or 0.0)
    if diag is not None:
        diag['child_cpu_seconds'] = diag.get('child_cpu_seconds', 0.0) + cpu_total


def _mp_auto_worker(conn, shard_session, args, token_payload, accounts=None):
    """多进程自动容量探测子进程：常驻，按父进程指令逐档执行并回传该档 Stats 快照。"""
    endpoints_by_label = {e['label']: e for e in shard_session.endpoints}
    try:
        while True:
            try:
                cmd = conn.recv()
            except EOFError:
                break
            if cmd is None:
                break
            try:
                cpu_start = time.process_time()
                token_holder = {
                    'token': token_payload.get('token') or '',
                    'lock': threading.Lock(),
                    'credentials': token_payload.get('credentials'),
                }
                stats = Stats()
                stats.started_at = cmd.get('started_at')
                stage_id = int(cmd['stage_id'])
                kind = cmd.get('kind') or 'coarse'
                duration = float(cmd['duration'])
                dimension = cmd.get('dimension') or 'rps'
                shard_index = int(cmd['shard_index'])
                shards = max(1, int(cmd['shards']))
                target = float(cmd['target'])
                args_shard = copy.copy(args)
                if cmd.get('slo_p95') is not None:
                    args_shard.slo_p95 = float(cmd['slo_p95'])
                if cmd.get('slo_error_rate') is not None:
                    args_shard.slo_error_rate = float(cmd['slo_error_rate'])
                if dimension == 'users':
                    total_users = max(0, int(round(target)))
                    base, rem = divmod(total_users, shards)
                    shard_users = base + (1 if shard_index < rem else 0)
                    if shard_users <= 0:
                        conn.send({'wire': stats.to_wire(), 'produced': 0,
                                   'cpu_seconds': 0.0})
                        continue
                    live = _ChildLiveReporter(conn, stats)
                    live.start()
                    try:
                        info = _run_users_stage(
                            shard_session, args_shard, stats, token_holder, _NullReporter(),
                            threading.Event(), stage_id, kind, float(shard_users), duration,
                            None, '', endpoints_by_label, accounts=accounts,
                            account_offset=shard_index)
                    finally:
                        live.stop()
                else:
                    shard_rps = target / shards
                    args_shard.users = max(
                        1, int(math.ceil(max(1, int(args.users)) / shards)))
                    live = _ChildLiveReporter(conn, stats)
                    live.start()
                    try:
                        info = _run_rps_stage(
                            shard_session, args_shard, stats, token_holder, _NullReporter(),
                            threading.Event(), stage_id, kind, shard_rps, duration, '',
                            accounts=accounts, account_offset=shard_index)
                    finally:
                        live.stop()
                conn.send({
                    'wire': stats.to_wire(),
                    'produced': info.get('produced', info.get('count', 0)),
                    'child_reason': info.get('stop_reason'),
                    'cpu_seconds': time.process_time() - cpu_start,
                })
            except BaseException as exc:  # noqa: BLE001
                try:
                    conn.send({'error': f'{type(exc).__name__}: {exc}'})
                except Exception:
                    pass
                break
    finally:
        try:
            conn.close()
        except Exception:
            pass


class _InProcessAutoRunner:
    """单进程档位执行器（复用现有 in-process 档位函数）。"""

    def __init__(self, session, args, stats, token_holder, reporter, stop_event,
                 dimension, endpoints_by_label, accounts=None, write_ctx=None,
                 write_ratio=0.0):
        self.session = session
        self.args = args
        self.stats = stats
        self.token_holder = token_holder
        self.reporter = reporter
        self.stop_event = stop_event
        self.dimension = dimension
        self.endpoints_by_label = endpoints_by_label
        self.accounts = accounts
        self.write_ctx = write_ctx
        self.write_ratio = write_ratio
        self.counter = 0

    def run_stage(self, kind, target, duration, prev_passed_qps, progress_tag):
        stage_id = self.counter
        self.counter += 1
        if self.dimension == 'users':
            return _run_users_stage(
                self.session, self.args, self.stats, self.token_holder, self.reporter,
                self.stop_event, stage_id, kind, target, duration, prev_passed_qps,
                progress_tag, self.endpoints_by_label, accounts=self.accounts,
                account_offset=0, write_ctx=self.write_ctx, write_ratio=self.write_ratio)
        return _run_rps_stage(
            self.session, self.args, self.stats, self.token_holder, self.reporter,
            self.stop_event, stage_id, kind, target, duration, progress_tag,
            accounts=self.accounts, account_offset=0)

    def close(self):
        pass


class _MultiProcAutoRunner:
    """多进程档位执行器：每个档位按进程数分片（RPS 拆分 / 用户数拆分），父进程合并评估。"""

    def __init__(self, session, args, stats, token_holder, reporter, stop_event,
                 dimension, endpoints_by_label, procs, diag=None, accounts=None):
        self.args = args
        self.stats = stats
        self.reporter = reporter
        self.stop_event = stop_event
        self.dimension = dimension
        self.procs = max(1, int(procs))
        self.diag = diag
        self.counter = 0
        self.closed = False
        self.ctx = multiprocessing.get_context('spawn')
        shard_session = _shard_session(session)
        token_payload = {'token': token_holder.get('token') or '',
                         'credentials': token_holder.get('credentials')}
        self.workers = []
        for _ in range(self.procs):
            parent_conn, child_conn = self.ctx.Pipe()
            proc = self.ctx.Process(
                target=_mp_auto_worker,
                args=(child_conn, shard_session, args, token_payload, accounts),
                daemon=True)
            proc.start()
            child_conn.close()
            self.workers.append({'proc': proc, 'conn': parent_conn})

    def run_stage(self, kind, target, duration, prev_passed_qps, progress_tag):
        stage_id = self.counter
        self.counter += 1
        unit_txt = '用户' if self.dimension == 'users' else 'RPS'
        stage_start_wall = time.time()
        for index, worker in enumerate(self.workers):
            try:
                worker['conn'].send({
                    'stage_id': stage_id, 'kind': kind, 'target': float(target),
                    'duration': float(duration), 'dimension': self.dimension,
                    'shard_index': index, 'shards': self.procs,
                    'started_at': self.stats.started_at,
                    'slo_p95': getattr(self.args, 'slo_p95', None),
                    'slo_error_rate': getattr(self.args, 'slo_error_rate', None),
                })
            except (BrokenPipeError, OSError) as exc:
                raise SystemExit(f'多进程档位指令发送失败：{exc}') from None
        replies = [None] * self.procs
        aborted = False
        last_ui = 0.0
        while any(reply is None for reply in replies):
            if self.stop_event.is_set():
                aborted = True
                break
            for index, worker in enumerate(self.workers):
                if replies[index] is not None:
                    continue
                if worker['conn'].poll():
                    try:
                        msg = worker['conn'].recv()
                    except EOFError:
                        msg = {'error': '子进程提前退出（无返回）'}
                    if _apply_live_message(self.stats, msg):
                        continue
                    replies[index] = msg
            now = time.time()
            if now - last_ui >= 0.15:
                last_ui = now
                elapsed_step = now - stage_start_wall
                total_now, errors_now = self.stats.snapshot()
                self.reporter.progress(
                    min(elapsed_step, duration), duration,
                    f'{progress_tag} 目标 {float(target):g} {unit_txt}（{self.procs} 进程）  '
                    f'完成 {total_now}  错误 {errors_now}', label='压测')
                self.reporter.status({
                    'mode': 'auto', 'kind': kind,
                    'elapsed': now - self.stats.started_at,
                    'total': total_now, 'errors': errors_now, 'procs': self.procs})
            time.sleep(0.05)
        if aborted:
            for worker in self.workers:
                if worker['proc'].is_alive():
                    worker['proc'].terminate()
            empty_metric = self.stats.step_summary(stage_id)
            return _build_step_info(
                kind, self.dimension, target, max(1e-6, time.time() - stage_start_wall),
                0, empty_metric, 0.0, 0.0, '手动停止')
        errors = []
        drained = True
        produced_total = 0
        cpu_total = 0.0
        for reply in replies:
            if not isinstance(reply, dict):
                errors.append('子进程返回异常')
                continue
            if reply.get('error'):
                errors.append(str(reply['error']))
                continue
            if reply.get('wire'):
                self.stats.merge_wire(reply['wire'])
            produced_total += int(reply.get('produced') or 0)
            cpu_total += float(reply.get('cpu_seconds') or 0.0)
            if '排空超时' in str(reply.get('child_reason') or ''):
                drained = False
        if self.diag is not None:
            self.diag['child_cpu_seconds'] = (
                self.diag.get('child_cpu_seconds', 0.0) + cpu_total)
        if errors:
            raise SystemExit(f'多进程档位执行失败：{errors[0]}')
        wall = max(1e-6, time.time() - stage_start_wall)
        effective = max(1e-6, min(wall, duration))
        metric = self.stats.step_summary(stage_id)
        count = metric['count']
        qps = count / effective
        plateau_gain = None
        if (self.dimension == 'users' and prev_passed_qps
                and prev_passed_qps > 0 and count > 0):
            plateau_gain = (qps - prev_passed_qps) / prev_passed_qps
        reason, err_rate = _evaluate_stage(
            metric, qps, target, self.dimension, self.args, drained=drained,
            aborted=False, plateau_gain=plateau_gain)
        return _build_step_info(
            kind, self.dimension, target, effective,
            produced_total if self.dimension == 'rps' else None,
            metric, qps, err_rate, reason)

    def close(self):
        if self.closed:
            return
        self.closed = True
        for worker in self.workers:
            try:
                worker['conn'].send(None)
            except Exception:
                pass
        deadline = time.time() + 1.0
        for worker in self.workers:
            proc = worker['proc']
            remaining = max(0.0, deadline - time.time())
            try:
                proc.join(timeout=remaining)
            except Exception:
                pass
            if proc.is_alive():
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.join(timeout=1.0)
                except Exception:
                    pass
            try:
                worker['conn'].close()
            except Exception:
                pass


def run_auto_mode(session, args, stats, token_holder, reporter, stop_event,
                  diag=None, accounts=None, write_ctx=None, write_ratio=0.0) -> list[dict]:
    """自动容量探测：预热 → 逐档升压粗扫 → 在临界区间二分细化，返回全部档位结果。"""
    dimension = getattr(args, 'auto_dimension', None) or 'rps'
    refine_raw = getattr(args, 'auto_refine', None)
    refine_steps = int(refine_raw) if refine_raw is not None else 2
    warmup_raw = getattr(args, 'auto_warmup_seconds', None)
    warmup_seconds = float(warmup_raw) if warmup_raw is not None else 0.0
    step_seconds = float(args.auto_step_seconds)
    factor = float(args.auto_factor)
    max_target = float(args.auto_max)
    start_target = float(args.auto_start)
    unit = _capacity_unit(dimension)
    endpoints_by_label = {e['label']: e for e in session.endpoints}
    steps: list[dict] = []
    last_passed: dict | None = None
    procs = int(getattr(args, 'client_procs', None) or 1)
    if procs > 1:
        reporter.log(f'多进程发压：{procs} 个进程（按档位分片，合并统计）')
        runner = _MultiProcAutoRunner(
            session, args, stats, token_holder, reporter, stop_event, dimension,
            endpoints_by_label, procs, diag=diag, accounts=accounts)
    else:
        runner = _InProcessAutoRunner(
            session, args, stats, token_holder, reporter, stop_event, dimension,
            endpoints_by_label, accounts=accounts, write_ctx=write_ctx,
            write_ratio=write_ratio)
    try:
        slo_auto = getattr(args, 'slo_p95', None) is None
        baseline_p95 = None
        if not stop_event.is_set() and (warmup_seconds > 0 or slo_auto):
            w_seconds = warmup_seconds if warmup_seconds > 0 else float(
                getattr(args, 'auto_baseline_seconds', None) or 2.0)
            tag = '预热' if warmup_seconds > 0 else '基线采样'
            note_txt = '不计入档位结果' + ('；用于自动推导 P95 阈值' if slo_auto else '')
            reporter.log(f'{tag} {w_seconds:g}s（基准 {start_target:g} {unit}，{note_txt}）')
            warmup_info = runner.run_stage('warmup', start_target, w_seconds, None, tag)
            if slo_auto:
                base_p95 = float((warmup_info or {}).get('p95') or 0.0)
                if base_p95 > 0:
                    baseline_p95 = base_p95
                    args.slo_p95 = max(200.0, float(math.ceil(base_p95 * 3.0)))
                    reporter.log(
                        f'✓ SLO 自动推导：基线 P95 {base_p95:.0f}ms ×3 → '
                        f'停止阈值 P95 = {args.slo_p95:g}ms（错误率阈值 {args.slo_error_rate:g}%）')
                else:
                    args.slo_p95 = 1000.0
                    reporter.log('  [提示] 基线无有效延迟样本，P95 阈值回退 1000ms')
        if diag is not None:
            diag['slo_p95_auto'] = slo_auto
            diag['baseline_p95'] = baseline_p95
        target = start_target
        first_failed = None
        while (len(steps) < AUTO_MAX_STEPS and target <= max_target + 1e-9
               and not stop_event.is_set()):
            index = len(steps)
            prev_qps = last_passed['qps'] if last_passed is not None else None
            info = runner.run_stage('coarse', target, step_seconds, prev_qps, f'阶梯 {index + 1}')
            steps.append(info)
            _log_auto_step(reporter, index, info)
            if not info['passed']:
                first_failed = info
                break
            last_passed = info
            next_target = target * factor
            if next_target > max_target + 1e-9:
                info['reached_max'] = True
                break
            target = next_target
        if (first_failed is not None and last_passed is not None
                and refine_steps > 0 and not stop_event.is_set()):
            low = _step_target_value(last_passed)
            high = _step_target_value(first_failed)
            for _ in range(min(refine_steps, 6)):
                if stop_event.is_set() or len(steps) >= AUTO_MAX_STEPS:
                    break
                if low <= 0 or high <= 0 or high / low <= 1.1:
                    break
                mid = (low + high) / 2.0
                if dimension == 'users':
                    mid = float(round(mid))
                    if mid <= low or mid >= high:
                        break
                else:
                    mid = round(mid, 1)
                    if mid <= low or mid >= high:
                        break
                index = len(steps)
                info = runner.run_stage('refine', mid, step_seconds,
                                        last_passed['qps'], f'细化 {index + 1}')
                info['refine_range'] = [round(low, 2), round(high, 2)]
                steps.append(info)
                _log_auto_step(reporter, index, info)
                if info['passed']:
                    low = mid
                    last_passed = info
                else:
                    high = mid
        if (last_passed is not None and not stop_event.is_set()
                and getattr(args, 'auto_confirm', True) is not False):
            confirm_target = _step_target_value(last_passed)
            index = len(steps)
            reporter.log(
                f'复测确认：在最后通过档位 {confirm_target:g} {unit} 再跑一档验证稳定性')
            info = runner.run_stage('confirm', confirm_target, step_seconds, None,
                                    f'复测 {index + 1}')
            steps.append(info)
            _log_auto_step(reporter, index, info)
            if info['passed']:
                last_passed = info
    finally:
        runner.close()
    if last_passed is not None:
        reporter.log(
            f'✓ 自动容量探测完成：服务器性能上限约 '
            f'{_step_target_value(last_passed):g} {unit}，共 {len(steps)} 档')
    else:
        reporter.log('✓ 自动容量探测完成：没有任何通过的档位')
    return steps


def capacity_summary(steps: list[dict] | None, config: dict | None) -> dict | None:
    """从自动模式档位结果汇总容量结论：稳定上限、临界档位、瓶颈信号、建议安全水位、复测确认。"""
    if not steps or (config or {}).get('mode') != 'auto':
        return None
    auto = (config or {}).get('auto') or {}
    dimension = auto.get('dimension')
    if dimension not in ('rps', 'users'):
        dimension = 'users' if any(s.get('target_users') is not None for s in steps) else 'rps'
    unit = _capacity_unit(dimension)
    passed = [s for s in steps if s.get('passed')]
    total_stages = len(steps)
    confirm_steps = [s for s in steps if s.get('kind') == 'confirm']
    confirmed = bool(confirm_steps[-1].get('passed')) if confirm_steps else None

    def _fmt_target(value: float):
        return round(value, 2) if dimension == 'rps' else int(round(value))

    def _pack(best, best_target, limit, *, reject_reason=None, reached_max=False):
        limit_target = None
        if limit is not None:
            limit_target = _fmt_target(_step_target_value(limit))
        safe = best_target * 0.8
        return {
            'dimension': dimension,
            'supported': True,
            'stages_total': total_stages,
            'best_target': _fmt_target(best_target),
            'best_qps': best.get('qps', 0) if best else 0,
            'best_p95': best.get('p95', 0) if best else 0,
            'best_p50': best.get('p50', 0) if best else 0,
            'best_error_rate': best.get('error_rate', 0) if best else 0,
            'limit_target': limit_target,
            'limit_reason': limit.get('stop_reason') if limit is not None else None,
            'bottleneck': _bottleneck_label(limit.get('stop_reason')) if limit is not None
                          else '已达最高档位仍未触顶',
            'safe_target': round(safe, 1) if dimension == 'rps' else int(safe),
            'reached_max': limit is None,
            'confirmed': confirmed,
            'confirm_reason': reject_reason,
        }

    if confirmed is False:
        cfail = confirm_steps[-1]
        confirm_target = _step_target_value(cfail)
        lower = [s for s in passed if _step_target_value(s) < confirm_target - 1e-9]
        if not lower:
            return {
                'dimension': dimension, 'supported': False, 'stages_total': total_stages,
                'best_target': None, 'limit_target': _fmt_target(confirm_target),
                'limit_reason': cfail.get('stop_reason'), 'confirmed': False,
                'reason': f'上限档 {confirm_target:g} {unit} 复测未通过'
                          f'（{cfail.get("stop_reason") or "超出阈值"}）',
            }
        best = max(lower, key=_step_target_value)
        best_target = _step_target_value(best)
        info = _pack(best, best_target, cfail, reject_reason=cfail.get('stop_reason'))
        info['confirmed'] = False
        return info
    if not passed:
        first = steps[0]
        first_target = _step_target_value(first)
        return {
            'dimension': dimension, 'supported': False, 'stages_total': total_stages,
            'best_target': None, 'limit_target': first_target,
            'limit_reason': first.get('stop_reason'),
            'reason': f'首档 {first_target:g} {unit} 即未通过'
                      f'（{first.get("stop_reason") or "超出阈值"}）',
            'confirmed': confirmed,
        }
    best = passed[-1]
    best_target = _step_target_value(best)
    failing = [s for s in steps
               if not s.get('passed') and s.get('kind') != 'confirm'
               and _step_target_value(s) > best_target + 1e-9]
    failing.sort(key=_step_target_value)
    limit = failing[0] if failing else None
    return _pack(best, best_target, limit)


def _run_closed_loop(session, args, stats, token_holder, reporter, stop_event, plan,
                     endpoints_by_label, budget_total, accounts=None, write_ctx=None,
                     write_ratio=0.0):
    traffic = session.traffic
    budget = RequestBudget(budget_total) if budget_total is not None else None
    base_users = max(1, int(args.users))
    pool = base_users
    if plan is not None:
        pool = max(base_users, int(math.ceil(base_users * plan.max_factor - 1e-9)))
    if pool > 500:
        reporter.log(f'[警告] 并发池 {pool} 个线程偏大，注意压测机自身 CPU/连接数限制')
    threads = [
        threading.Thread(
            target=closed_loop_worker,
            args=(session.base_url, session.insecure, endpoints_by_label, traffic,
                  token_holder, stats, session.cid, args.timeout,
                  float(args.think or 0), THINK_CV,
                  getattr(args, 'think_dist', None) or 'lognormal',
                  budget, plan, base_users, index, stop_event,
                  accounts, 0, write_ctx, write_ratio),
            daemon=True)
        for index in range(pool)
    ]
    for thread in threads:
        thread.start()
    total_for_bar = float(budget_total) if budget is not None else (
        plan.total_seconds if plan is not None else float(args.duration or 1))
    label_total = max(total_for_bar, 0.001)
    while True:
        now = time.time()
        elapsed = now - stats.started_at
        total, errors = stats.snapshot()
        if budget is not None:
            reporter.progress(
                min(total, label_total), label_total,
                f'{total}/{int(budget_total)} 请求  已用 {elapsed:.1f}s  错误 {errors}  '
                f'QPS {total / max(elapsed, 0.5):.1f}', label='压测')
            reporter.status({
                'mode': 'requests', 'elapsed': elapsed, 'total': total,
                'errors': errors, 'qps': total / max(elapsed, 0.5)})
            if total >= budget_total or not any(t.is_alive() for t in threads) or stop_event.is_set():
                break
        else:
            clamped = min(elapsed, plan.total_seconds)
            phase_name, factor = plan.factor_at(clamped)
            reporter.progress(
                clamped, plan.total_seconds,
                f'{clamped:0.0f}/{plan.total_seconds:.0f}s  阶段 {phase_name}×{factor:.2f}  '
                f'请求 {total}  错误 {errors}  QPS {total / max(clamped, 0.5):.1f}',
                label='压测')
            reporter.status({
                'mode': 'duration', 'elapsed': elapsed, 'total': total,
                'errors': errors, 'qps': total / max(clamped, 0.5),
                'phase': phase_name, 'factor': factor})
            if stop_event.is_set() or (elapsed >= plan.total_seconds
                                       and not any(t.is_alive() for t in threads)):
                break
        time.sleep(0.1 if budget is not None else 0.15)
    for thread in threads:
        while thread.is_alive() and not stop_event.is_set():
            thread.join(timeout=0.1)


def _run_rps_mode(session, args, stats, token_holder, reporter, stop_event, plan,
                  target_requests, endpoints_by_label, accounts=None):
    traffic = session.traffic
    workers_count = max(1, int(args.users))
    task_queue: queue.Queue = queue.Queue()
    threads = [
        threading.Thread(
            target=rps_worker,
            args=(task_queue, session.base_url, session.insecure, token_holder,
                  stats, session.cid, args.timeout, stop_event, None,
                  accounts, index),
            daemon=True)
        for index in range(workers_count)
    ]
    for thread in threads:
        thread.start()
    perf_start = time.perf_counter()
    scheduler = threading.Thread(
        target=rps_scheduler_phased,
        args=(task_queue, traffic, plan, float(args.rps), perf_start, workers_count, stop_event),
        daemon=True)
    scheduler.start()
    total_for_bar = max(1, int(target_requests))
    while True:
        elapsed = time.time() - stats.started_at
        total, errors = stats.snapshot()
        phase_name, factor = plan.factor_at(min(elapsed, plan.total_seconds))
        reporter.progress(
            min(total, total_for_bar), total_for_bar,
            f'{total}/{total_for_bar} 请求  已用 {elapsed:.1f}s  阶段 {phase_name}×{factor:.2f}  '
            f'错误 {errors}  目标 {float(args.rps):.1f}/s', label='压测')
        reporter.status({
            'mode': 'rps', 'elapsed': elapsed, 'total': total, 'errors': errors,
            'qps': total / max(elapsed, 0.5), 'phase': phase_name, 'factor': factor,
            'target_rps': float(args.rps) * factor})
        if stop_event.is_set():
            break
        if not scheduler.is_alive() and not any(t.is_alive() for t in threads):
            break
        time.sleep(0.1)
    while scheduler.is_alive() and not stop_event.is_set():
        scheduler.join(timeout=0.1)
    for thread in threads:
        while thread.is_alive() and not stop_event.is_set():
            thread.join(timeout=0.1)


def build_timeline(stats: Stats) -> list[dict]:
    with stats.lock:
        if not stats.bucket_counts:
            return []
        max_t = max(stats.bucket_counts)
        timeline = []
        for t in range(0, max_t + 1):
            latencies = stats.bucket_latencies.get(t, [])
            timeline.append({
                't': t,
                'count': stats.bucket_counts.get(t, 0),
                'qps': float(stats.bucket_counts.get(t, 0)),
                'errors': stats.bucket_errors.get(t, 0),
                'p50': round(percentile(latencies, 50), 1) if latencies else 0.0,
                'p95': round(percentile(latencies, 95), 1) if latencies else 0.0,
                'p99': round(percentile(latencies, 99), 1) if latencies else 0.0,
            })
        return timeline


def summarize(stats: Stats) -> dict:
    duration = (stats.ended_at - stats.started_at) if stats.started_at and stats.ended_at else 0
    with stats.lock:
        latency_items = {k: list(v) for k, v in stats.latencies.items()}
        status_items = {k: dict(v) for k, v in stats.statuses.items()}
        error_items = dict(stats.errors)
        total = stats.total
    rows = []
    all_latencies = []
    for label, latencies in latency_items.items():
        all_latencies.extend(latencies)
        statuses = status_items.get(label, {})
        rows.append({
            'label': label,
            'count': len(latencies),
            'qps': len(latencies) / duration if duration else 0,
            'p50': percentile(latencies, 50),
            'p95': percentile(latencies, 95),
            'p99': percentile(latencies, 99),
            'max': max(latencies) if latencies else 0,
            'errors': error_items.get(label, 0),
            'statuses': statuses,
        })
    rows.sort(key=lambda row: row['p95'], reverse=True)
    total_errors = sum(error_items.values())
    return {
        'duration': duration,
        'total': total,
        'qps': total / duration if duration else 0,
        'errors': total_errors,
        'error_rate': total_errors / total if total else 0,
        'p50': percentile(all_latencies, 50),
        'p95': percentile(all_latencies, 95),
        'p99': percentile(all_latencies, 99),
        'rows': rows,
        'timeline': build_timeline(stats),
    }


def run_loadtest(session, args, reporter, stop_event=None, live_holder=None) -> dict:
    """执行一次压测，返回 summary/timeline/steps/config 等（不写报告）。"""
    stop_event = stop_event or threading.Event()
    endpoints = session.endpoints
    endpoints_by_label = {e['label']: e for e in endpoints}
    stats = Stats()
    if live_holder is not None:
        live_holder['stats'] = stats
    token_holder = {'token': session.token, 'lock': threading.Lock(),
                    'credentials': (session.username, session.password)}
    mode = args.mode
    accounts = getattr(session, 'accounts', None) or None
    writes_enabled = bool(getattr(args, 'writes', False))
    write_ctx = None
    write_ratio = 0.1
    if writes_enabled:
        ratio_raw = getattr(args, 'write_ratio', None)
        write_ratio = float(ratio_raw) if ratio_raw is not None else 0.1
        auto_dim = getattr(args, 'auto_dimension', None) or 'rps'
        if mode not in ('duration', 'requests') and not (mode == 'auto' and auto_dim == 'users'):
            reporter.log('[提示] --writes 仅用于 duration / requests / auto(users) 模式，本次忽略写路径')
            writes_enabled = False
        elif not (getattr(session, 'samples', {}) or {}).get('company_id'):
            reporter.log('[警告] 未找到公司样本（company_id），本次忽略写路径')
            writes_enabled = False
        else:
            write_ctx = {'cid': session.cid,
                         'company_id': session.samples.get('company_id'),
                         'prefix': '[loadtest]', 'leftovers': []}
    plan = None
    steps = None
    target_requests = 0
    if mode in ('duration', 'rps'):
        phases = parse_phases(args.phases) if getattr(args, 'phases', None) else None
        plan = PhasePlan.from_parts(phases, args.duration)
        if live_holder is not None:
            live_holder['plan'] = plan
        if mode == 'rps':
            target_requests = max(1, int(round(float(args.rps) * plan.integral())))
    elif mode == 'requests':
        target_requests = int(args.requests)

    stats.started_at = time.time()
    procs = int(getattr(args, 'client_procs', None) or 1)
    if procs > 1 and mode not in ('rps', 'auto'):
        reporter.log('[提示] --client-procs 目前仅用于 rps / auto 模式，本次按 1 个进程运行')
        procs = 1
    if write_ctx and procs > 1:
        reporter.log('[提示] --writes 与多进程发压暂不并用，本次按 1 个进程运行')
        procs = 1
    diag: dict = {}
    cpu_start = time.process_time()
    interrupted = False
    ws_metrics = None
    try:
        if mode == 'ws':
            ws_metrics = _run_ws_mode(session, args, stats, reporter, stop_event)
        elif mode == 'auto':
            steps = run_auto_mode(session, args, stats, token_holder, reporter, stop_event,
                                  diag=diag, accounts=accounts, write_ctx=write_ctx,
                                  write_ratio=write_ratio)
        elif mode == 'rps':
            if procs > 1:
                reporter.log(f'多进程发压：{procs} 个进程（RPS 按进程均分）')
                _run_rps_mode_with_procs(
                    session, args, stats, token_holder, reporter, stop_event, plan,
                    target_requests, endpoints_by_label, procs, diag=diag, accounts=accounts)
            else:
                _run_rps_mode(session, args, stats, token_holder, reporter, stop_event,
                              plan, target_requests, endpoints_by_label, accounts=accounts)
        else:
            _run_closed_loop(session, args, stats, token_holder, reporter, stop_event,
                             plan, endpoints_by_label,
                             target_requests if mode == 'requests' else None,
                             accounts=accounts, write_ctx=write_ctx, write_ratio=write_ratio)
    except KeyboardInterrupt:
        interrupted = True
        stop_event.set()
        reporter.log('\n收到中断信号，正在停止并保存已采集数据…')
    finally:
        stats.ended_at = time.time()
    if write_ctx:
        cleanup_write_leftovers(session, write_ctx, reporter)
    reporter.finish_progress(f'{stats.total} 请求 / {stats.ended_at - stats.started_at:.1f}s 完成')
    summary = summarize(stats)
    wall = max(1e-6, stats.ended_at - stats.started_at)
    cpu_seconds = (time.process_time() - cpu_start) + float(diag.get('child_cpu_seconds') or 0.0)
    cpu_ratio = cpu_seconds / wall
    if mode in ('auto', 'ws'):
        duration_config = stats.ended_at - stats.started_at
    elif plan is not None:
        duration_config = plan.total_seconds
    else:
        duration_config = float(args.duration) if getattr(args, 'duration', None) else 0
    config = {
        'version': VERSION,
        'base_url': session.base_url,
        'username': session.username,
        'role': session.role,
        'cid': session.cid,
        'started_at': datetime.fromtimestamp(stats.started_at).astimezone().isoformat(
            timespec='seconds'),
        'users': args.users,
        'think': getattr(args, 'think', None),
        'think_dist': getattr(args, 'think_dist', None) or 'lognormal',
        'mode': mode,
        'requests': target_requests if mode in ('requests', 'rps') else 0,
        'rps': float(args.rps) if mode == 'rps' else 0,
        'duration': duration_config,
        'weights': getattr(args, 'weights', None) or '',
        'journeys_file': getattr(args, 'journeys', None) or '',
        'profile': session.profile_source or '',
        'traffic': session.traffic.description,
        'from_analysis': getattr(args, 'from_analysis', None) or '',
        'client_procs': procs,
        'client_cpu_seconds': round(cpu_seconds, 2),
        'client_cpu_ratio': round(cpu_ratio, 2),
        'accounts_count': len(accounts or []),
        'account_usernames': [a.get('username') for a in (accounts or [])][:50],
        'writes': bool(write_ctx),
        'write_ratio': write_ratio if write_ctx else 0,
        'static_paths': _parse_static_paths(args),
        'endpoints': [{'label': e['label'], 'method': e.get('method', 'GET'),
                       'path': normalize_path(e.get('path', ''))} for e in endpoints],
        'phases': plan.to_config() if plan else [],
        'auto': {
            'start': float(args.auto_start), 'factor': float(args.auto_factor),
            'max': float(args.auto_max), 'step_seconds': float(args.auto_step_seconds),
            'slo_p95': (float(args.slo_p95) if getattr(args, 'slo_p95', None) is not None
                        else 0.0),
            'slo_error_rate': float(args.slo_error_rate),
            'dimension': getattr(args, 'auto_dimension', None) or 'rps',
            'refine': int(getattr(args, 'auto_refine', None)
                          if getattr(args, 'auto_refine', None) is not None else 2),
            'warmup_seconds': float(getattr(args, 'auto_warmup_seconds', None) or 0),
            'slo_p95_auto': bool(diag.get('slo_p95_auto')),
            'baseline_p95': diag.get('baseline_p95'),
            'auto_confirm': getattr(args, 'auto_confirm', None) is not False,
        } if mode == 'auto' else None,
        'ws': ws_metrics,
        'stopped': bool(stop_event.is_set()),
        'interrupted': interrupted,
    }
    return {
        'summary': summary,
        'timeline': summary['timeline'],
        'steps': steps,
        'plan': plan.to_config() if plan else [],
        'config': config,
        'traffic_summary': session.traffic.journey_summary(),
        'report_dir': getattr(args, 'report_dir', 'reports/loadtest'),
    }


# ---------------------------------------------------------------- 结论 / 对比
def _auto_notes(steps: list[dict], notes: list[str], capacity: dict | None = None) -> None:
    if not steps:
        return
    if capacity is None:
        capacity = capacity_summary(steps, {'mode': 'auto'})
    if not capacity:
        return
    unit = _capacity_unit(capacity.get('dimension'))
    if not capacity.get('supported'):
        reason_txt = capacity.get('reason') or '首档即未通过'
        if '复测' in reason_txt:
            notes.append(reason_txt + '：上限不够稳定，建议降低目标或延长每档时间复测。')
        else:
            notes.append(f'{reason_txt}：当前环境连起始档位都撑不住，降低 --auto-start 后重试。')
        return
    best_target = float(capacity.get('best_target') or 0)
    best_qps = float(capacity.get('best_qps') or 0)
    best_p95 = float(capacity.get('best_p95') or 0)
    notes.append(
        f'服务器性能上限约 {best_target:g} {unit}（实际 {best_qps:.1f} QPS，'
        f'P95 {best_p95:.0f}ms）：这是当前环境、当前 SLO 阈值下的稳定上限。')
    if capacity.get('limit_target') is not None:
        notes.append(
            f'下一档 {float(capacity["limit_target"]):g} {unit} 未通过'
            f'（{capacity.get("limit_reason") or "超出阈值"}）；'
            f'瓶颈信号：{capacity.get("bottleneck")}。')
        if capacity.get('dimension') == 'users':
            notes.append(
                '并发用户模式的瓶颈为延迟/错误时，优先查 DB 连接池、慢 SQL 与 worker 线程数；'
                '出现平台期多为整体吞吐已打满。')
        else:
            notes.append(
                '瓶颈为延迟/错误时优先查 DB 连接池、慢 SQL 与 worker 线程数；'
                '实际吞吐达不到目标多为整体处理能力打满。')
    else:
        notes.append(
            f'已达最高档位 {best_target:g} {unit} 仍未触顶，可调高 --auto-max 继续探测。')
    if capacity.get('confirmed') is True:
        notes.append('上限档已复测确认通过，结果稳定性 OK。')
    elif capacity.get('confirmed') is False:
        notes.append(
            f'上限档复测确认未通过（{capacity.get("confirm_reason") or "超出阈值"}）：'
            f'上限已下调为 {best_target:g} {unit}。')
    notes.append(
        f'建议日常按 ≤ {float(capacity.get("safe_target") or 0):g} {unit}'
        '（约上限的 80%）运行，留出突发余量。')


def verdict(summary: dict, steps: list[dict] | None = None, compare: dict | None = None,
            capacity: dict | None = None, config: dict | None = None) -> list[str]:
    notes: list[str] = []
    timeouts = sum(row['statuses'].get(504, 0) for row in summary['rows'])
    limited = sum(row['statuses'].get(429, 0) for row in summary['rows'])
    if summary['total'] == 0:
        notes.append('没有完成任何请求：检查目标服务是否可达、账号权限与超时设置。')
    if timeouts:
        notes.append(f'出现 {timeouts} 个 504：上游排队超时，先降并发/查慢请求，不要只调大超时。')
    if limited:
        notes.append(f'出现 {limited} 个 429：触发限流（非超管账号或阈值偏低），吞吐受限于限流而非服务能力。')
    if summary['p99'] >= 30_000:
        notes.append('P99 ≥ 30s：大概率是代理超时或线程队列积压，按「容量问题」处理。')
    if summary['errors']:
        notes.append(f'出现 {summary["errors"]} 个错误（5xx/连接失败），先查服务端日志与数据库连接数。')
    if summary['total'] > 0:
        if summary['p95'] > 500:
            notes.append(f'整体 P95 = {summary["p95"]:.0f}ms，偏高：检查慢 SQL、N+1 与 DB 并发预算。')
        elif summary['p95'] > 200:
            notes.append(f'整体 P95 = {summary["p95"]:.0f}ms，可接受但接近阈值（建议 <200ms）。')
        else:
            notes.append(f'整体 P95 = {summary["p95"]:.0f}ms，处于健康区间（<200ms）。')
    if summary['total'] >= 300 and summary['p50'] > 0 and summary['p99'] / summary['p50'] > 5:
        notes.append('P99 远高于 P50（>5×）：存在排队/长尾，优先看连接池、线程数与锁等待。')
    if summary['qps'] and summary['total'] > 0:
        notes.append(f'稳态吞吐约 {summary["qps"]:.1f} QPS（本次口径）。')
    ws = (config or {}).get('ws') if config else None
    if ws:
        ws_fails = int(ws.get('connect_failures') or 0)
        ws_attempts = int(ws.get('attempts') or 0)
        if ws_fails:
            notes.append(
                f'WebSocket 连接失败 {ws_fails}/{ws_attempts} 次：检查 WS 进程、通道层与代理超时。')
        elif ws_attempts:
            notes.append(
                f'WebSocket 握手全部成功（{ws.get("connected", 0)} 次，P95 {summary["p95"]:.0f}ms）。')
        if ws.get('messages'):
            notes.append(
                f'压测期间收到 WS 推送消息 {ws["messages"]} 条'
                f'（ping {ws.get("pings", 0)} / pong {ws.get("pongs", 0)}）。')
        if ws.get('reconnects'):
            notes.append(
                f'出现 {ws["reconnects"]} 次重连：连接可能被服务端/代理断开，检查心跳与超时配置。')
    if config:
        procs = int(config.get('client_procs') or 1)
        cpu_ratio = float(config.get('client_cpu_ratio') or 0.0)
        if summary.get('total', 0) > 0 and cpu_ratio >= 0.85 * procs:
            more = min(32, max(2, procs * 2))
            notes.append(
                f'压测端 CPU 接近饱和（约 {cpu_ratio:.1f} 核·秒/秒，{procs} 个进程）：'
                f'当前结果可能受压测端能力限制，建议提高 --client-procs（如 {more}）或换独立压测机复测。')
    _auto_notes(steps or [], notes, capacity)
    if compare:
        for metric in compare.get('metrics') or []:
            if metric.get('state') == 'worse':
                name = metric['name']
                if metric['percent']:
                    notes.append(
                        f'较上次基线：{name} 变差（{metric["before"] * 100:.2f}% → '
                        f'{metric["after"] * 100:.2f}%）。')
                else:
                    pct = metric.get('delta_pct')
                    sign = f'{pct:+.1f}%' if pct is not None else '明显变化'
                    notes.append(f'较上次基线：{name} 变差（{sign}），注意性能回归。')
        config_diffs = compare.get('config_diffs') or []
        if config_diffs:
            notes.append('与上次基线参数不一致（' + '；'.join(config_diffs[:4]) + '），对比仅供参考。')
    return notes


def load_report_json(path: str) -> dict | None:
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('summary'), dict):
        return None
    return data


def find_latest_baseline(report_dir: str, mode: str | None):
    """在报告目录里找同模式的上一份 JSON 报告（文件名按时间戳倒序）。"""
    try:
        names = sorted(
            (n for n in os.listdir(report_dir)
             if n.startswith('loadtest_') and n.endswith('.json')),
            reverse=True)
    except OSError:
        return None
    for name in names:
        path = os.path.join(report_dir, name)
        data = load_report_json(path)
        if not data:
            continue
        if (data.get('config') or {}).get('mode') == mode:
            return path, data
    return None


def _metric_delta(before: float, after: float, higher_better) -> dict:
    before = float(before or 0)
    after = float(after or 0)
    pct = ((after - before) / before * 100.0) if before > 0 else None
    if higher_better is None:
        state = 'neutral'
    elif pct is None:
        if after == before:
            state = 'neutral'
        else:
            state = 'better' if (after > before) == higher_better else 'worse'
    elif abs(pct) < 1.0:
        state = 'neutral'
    else:
        state = 'better' if (pct > 0) == higher_better else 'worse'
    return {'before': before, 'after': after, 'delta': after - before,
            'delta_pct': pct, 'state': state}


def compare_with_baseline(summary: dict, config: dict, steps: list[dict] | None,
                          baseline: dict, baseline_path: str = '') -> dict:
    base_cfg = baseline.get('config') or {}
    base_sum = baseline.get('summary') or {}
    metric_defs = [
        ('吞吐 QPS', 'qps', True),
        ('错误率', 'error_rate', False),
        ('P50 (ms)', 'p50', False),
        ('P95 (ms)', 'p95', False),
        ('P99 (ms)', 'p99', False),
        ('总请求数', 'total', None),
    ]
    metrics = []
    for name, key, higher_better in metric_defs:
        item = _metric_delta(base_sum.get(key, 0) or 0, summary.get(key, 0) or 0, higher_better)
        item['name'] = name
        item['key'] = key
        item['percent'] = key == 'error_rate'
        metrics.append(item)
    labels = [
        ('mode', '模式'), ('users', '并发用户'), ('think', '思考时间'),
        ('think_dist', '思考时间分布'), ('duration', '时长'), ('requests', '请求数'),
        ('rps', '目标 RPS'), ('traffic', '流量模型'), ('phases', '阶段曲线'),
    ]
    diffs = []
    for key, label in labels:
        before = base_cfg.get(key)
        after = config.get(key)
        if key == 'phases':
            def _phase_sig(value):
                if not isinstance(value, list):
                    return value
                return [(p.get('name'), round(float(p.get('seconds', 0)), 1),
                         round(float(p.get('from', 0)), 2), round(float(p.get('to', 0)), 2))
                        for p in value if isinstance(p, dict)]
            before, after = _phase_sig(before), _phase_sig(after)
            if before != after:
                diffs.append(f'{label}不同')
            continue
        if before != after:
            diffs.append(f'{label}：{before} → {after}')
    base_rows = {r.get('label'): r for r in (base_sum.get('rows') or []) if isinstance(r, dict)}
    endpoint_deltas = []
    for row in summary.get('rows') or []:
        label = row.get('label')
        base = base_rows.get(label)
        if not base:
            continue
        before_p95 = float(base.get('p95') or 0)
        after_p95 = float(row.get('p95') or 0)
        before_qps = float(base.get('qps') or 0)
        after_qps = float(row.get('qps') or 0)
        endpoint_deltas.append({
            'label': label,
            'before_p95': before_p95, 'after_p95': after_p95,
            'p95_delta_pct': ((after_p95 - before_p95) / before_p95 * 100.0)
            if before_p95 > 0 else None,
            'before_qps': before_qps, 'after_qps': after_qps,
            'qps_delta_pct': ((after_qps - before_qps) / before_qps * 100.0)
            if before_qps > 0 else None,
        })
    endpoint_deltas.sort(
        key=lambda e: -(e['p95_delta_pct'] if e['p95_delta_pct'] is not None else -1e9))
    return {
        'baseline_path': str(baseline_path or ''),
        'baseline_started_at': base_cfg.get('started_at') or '',
        'metrics': metrics,
        'config_diffs': diffs,
        'endpoints': endpoint_deltas,
    }


# ---------------------------------------------------------------- 报告
def _phase_desc(phases: list[dict]) -> str:
    parts = []
    for p in phases:
        start = float(p.get('from', 1)); end = float(p.get('to', start))
        if abs(start - end) < 1e-9:
            parts.append(f'{p["name"]} {_fmt_num(float(p.get("seconds", 0)))}s ×{_fmt_num(start)}')
        else:
            parts.append(f'{p["name"]} {_fmt_num(float(p.get("seconds", 0)))}s '
                         f'{_fmt_num(start)}→{_fmt_num(end)}')
    return ' | '.join(parts)


def _shows_think(config: dict) -> bool:
    mode = config.get('mode')
    if mode in ('duration', 'requests'):
        return True
    if mode == 'auto':
        auto = config.get('auto') or {}
        return (auto.get('dimension') or 'rps') == 'users'
    return False


def _auto_headline(auto: dict) -> str:
    dimension = auto.get('dimension') or 'rps'
    unit = _capacity_unit(dimension)
    dim_label = '并发用户（真实页面行为流）' if dimension == 'users' else '目标 RPS（开环）'
    extra = ''
    if auto.get('refine') is not None:
        extra += f'，临界细化 {int(auto.get("refine") or 0)} 次'
    if auto.get('warmup_seconds'):
        extra += f'，预热 {float(auto.get("warmup_seconds")):g}s'
    slo_part = f'P95>{float(auto.get("slo_p95") or 0):g}ms'
    if auto.get('slo_p95_auto'):
        base = auto.get('baseline_p95')
        slo_part += '（自动推导' + (f'：基线 P95 {float(base):.0f}ms×3' if base else '') + '）'
    if auto.get('auto_confirm') is not False:
        extra += '，上限档复测确认'
    return (
        f'加压方式 {dim_label}；{float(auto["start"]):g} → {float(auto["max"]):g} {unit}，'
        f'每档 ×{float(auto["factor"]):g}，每档 {float(auto["step_seconds"]):g}s{extra}；'
        f'停止阈值 {slo_part} / 错误率>{float(auto["slo_error_rate"]):g}%')


def _capacity_rows(capacity: dict) -> list[list[str]]:
    """容量探测结论表格行（markdown / HTML 共用）。"""
    if not capacity:
        return []
    unit = _capacity_unit(capacity.get('dimension'))
    rows: list[list[str]] = []
    if capacity.get('supported'):
        rows.append(['服务器性能上限', (
            f'约 {float(capacity["best_target"]):g} {unit}（实测 '
            f'{float(capacity["best_qps"]):.1f} QPS，P95 {float(capacity["best_p95"]):.0f}ms）')])
        if capacity.get('limit_target') is not None:
            rows.append(['临界档位', (
                f'{float(capacity["limit_target"]):g} {unit} 未通过：'
                f'{capacity.get("limit_reason") or "超出阈值"}')])
            rows.append(['瓶颈信号', str(capacity.get('bottleneck') or '—')])
        else:
            rows.append(['临界档位', '已达最高档位仍未触顶（可调高 --auto-max 继续探）'])
            rows.append(['瓶颈信号', '未触发（已达最高档位）'])
        rows.append(['建议安全水位', (
            f'≤ {float(capacity.get("safe_target") or 0):g} {unit}（约上限的 80%）')])
    else:
        rows.append(['服务器性能上限', f'未测出：{capacity.get("reason") or "首档即未通过"}'])
    rows.append(['探测过程', f'共 {capacity.get("stages_total", 0)} 档（粗扫 + 临界细化）'])
    return rows


def render_markdown(ctx: dict) -> str:
    config = ctx['config']
    summary = ctx['summary']
    steps = ctx.get('steps') or []
    compare = ctx.get('compare')
    notes = ctx.get('notes') or []
    endpoints = ctx.get('endpoints') or []
    journeys = ctx.get('journeys') or []
    mode = config.get('mode')
    lines = [
        '# 压测报告', '',
        f'- 目标地址：`{config["base_url"]}`',
        f'- 登录账号：`{config["username"]}`（{config["role"]}）',
        f'- 比赛范围：`{config.get("cid") or "未指定"}`',
        f'- 开始时间：{config["started_at"]}',
        f'- 模式：{MODE_LABELS.get(mode, mode)}',
        f'- 流量模型：{config.get("traffic") or "—"}',
    ]
    if config.get('accounts_count'):
        names = config.get('account_usernames') or []
        more = '…' if len(names) > 5 else ''
        lines.append(f'- 账号池：{config["accounts_count"]} 个账号（{"、".join(names[:5])}{more}）')
    if config.get('writes'):
        lines.append('- 写路径：已开启（股票资金账户创建/修改/删除，标记 [loadtest]，结束自动清理）')
    if config.get('static_paths'):
        lines.append(f'- 静态资源：{"、".join(config["static_paths"])}')
    if _shows_think(config):
        think = config.get('think')
        dist = THINK_DIST_LABELS.get(config.get('think_dist'), config.get('think_dist'))
        lines.append(f'- 思考时间：{think}s（{dist}）')
    phases = config.get('phases') or []
    if phases:
        lines.append(f'- 阶段曲线：{_phase_desc(phases)}')
    if mode == 'auto' and config.get('auto'):
        lines.append(f'- 自动阶梯（容量探测）：{_auto_headline(config["auto"])}')
    if mode in ('duration', 'rps'):
        lines.append(f'- 计划时长：{_fmt_num(float(config["duration"]))}s')
    if mode in ('requests', 'rps'):
        lines.append(f'- 目标请求数：{config["requests"]}')
    if mode == 'rps':
        lines.append(f'- 目标 RPS：{config["rps"]:.1f}')
    if mode == 'ws':
        lines.append(f'- 并发连接：{config["users"]}')
    elif mode != 'auto':
        lines.append(f'- 并发用户：{config["users"]}')
    if config.get('client_procs') is not None:
        cpu_ratio = config.get('client_cpu_ratio')
        cpu_txt = (f'，压测端 CPU 约 {float(cpu_ratio):.2f} 核·秒/秒'
                   if cpu_ratio is not None else '')
        lines.append(f'- 发压方式：{int(config["client_procs"])} 个进程{cpu_txt}')
    if config.get('interrupted'):
        lines.append('- 备注：手动中断（已保存已采集的数据）')
    elif config.get('stopped'):
        lines.append('- 备注：手动提前停止')
    lines.append(f'- 实际耗时：{summary["duration"]:.1f}s')
    lines.append(
        f'- 可用接口：{len(endpoints)} 个（{"、".join(e["label"] for e in endpoints)}）')
    lines += [
        '', '## 总体', '', '| 指标 | 数值 |', '| --- | --- |',
        f'| 总请求数 | {summary["total"]} |',
        f'| 吞吐 QPS | {summary["qps"]:.1f} |',
        f'| 错误数 / 错误率 | {summary["errors"]} / {summary["error_rate"] * 100:.2f}% |',
        f'| P50 | {summary["p50"]:.1f} ms |',
        f'| P95 | {summary["p95"]:.1f} ms |',
        f'| P99 | {summary["p99"]:.1f} ms |', '',
    ]
    ws = config.get('ws')
    if ws:
        lines += ['', '## WebSocket 结果', '', '| 指标 | 数值 |', '| --- | --- |',
                  f'| 并发连接数 | {ws.get("users", config["users"])} |',
                  f'| 连接尝试 / 成功 / 失败 | {ws.get("attempts", 0)} / '
                  f'{ws.get("connected", 0)} / {ws.get("connect_failures", 0)} |',
                  f'| 最大同时在线 | {ws.get("max_active", 0)} |',
                  f'| 收到推送消息 / Ping / Pong | {ws.get("messages", 0)} / '
                  f'{ws.get("pings", 0)} / {ws.get("pongs", 0)} |',
                  f'| 重连次数 / 连接关闭 | {ws.get("reconnects", 0)} / {ws.get("closes", 0)} |']
    if steps:
        lines += ['## 阶梯结果', '',
                  '| 档位 | 目标 | 实际 QPS | P50 | P95 | P99 | 错误率 | 结果 |',
                  '| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |']
        for index, step in enumerate(steps, start=1):
            text = '通过' if step.get('passed') else f'未通过：{step.get("stop_reason") or "超阈值"}'
            if step.get('reached_max'):
                text += '（已达最高档位）'
            kind_text = _step_kind_label(step)
            lines.append(
                f'| {index}（{kind_text}） | {step_target_label(step)} | {step["qps"]:.1f} | '
                f'{step["p50"]:.1f} | {step["p95"]:.1f} | {step["p99"]:.1f} | '
                f'{step["error_rate"] * 100:.2f}% | {text} |')
        lines.append('')
    capacity = ctx.get('capacity')
    if capacity:
        lines += ['## 容量探测结论', '', '| 项目 | 结论 |', '| --- | --- |']
        for key, value in _capacity_rows(capacity):
            lines.append(f'| {key} | {value} |')
        lines.append('')
    lines += [
        '## 分接口', '',
        '| 接口 | 请求数 | QPS | P50 | P95 | P99 | Max | 错误 | 状态码 |',
        '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |',
    ]
    for row in summary['rows']:
        statuses = ', '.join(f'{code}×{count}' for code, count in sorted(row['statuses'].items()))
        lines.append(
            f'| {row["label"]} | {row["count"]} | {row["qps"]:.1f} | '
            f'{row["p50"]:.1f} | {row["p95"]:.1f} | {row["p99"]:.1f} | '
            f'{row["max"]:.1f} | {row["errors"]} | {statuses} |')
    if journeys:
        lines += ['', '## 流量模型', '', '| 动作/页面 | 权重占比 | 思考倍率 | 接口 |',
                  '| --- | ---: | ---: | --- |']
        for journey in journeys:
            lines.append(
                f'| {journey["label"]} | {journey["share"] * 100:.1f}% | '
                f'×{journey["think"]:g} | {"、".join(journey["requests"])} |')
    if compare:
        lines += ['', '## 与上次对比', '',
                  f'- 基线：`{compare.get("baseline_path") or "?"}`'
                  f'（{compare.get("baseline_started_at") or "开始时间未知"}）']
        diffs = compare.get('config_diffs') or []
        lines.append('- 参数差异：' + ('；'.join(diffs) if diffs else '无'))
        lines += ['', '| 指标 | 上次 | 本次 | 变化 |', '| --- | ---: | ---: | ---: |']
        for metric in compare.get('metrics') or []:
            if metric['percent']:
                before = f'{metric["before"] * 100:.2f}%'
                after = f'{metric["after"] * 100:.2f}%'
                delta = f'{metric["delta"] * 100:+.2f}pp'
            elif metric['key'] == 'total':
                before = f'{metric["before"]:.0f}'
                after = f'{metric["after"]:.0f}'
                delta = f'{metric["delta"]:+.0f}'
            else:
                before = f'{metric["before"]:.1f}'
                after = f'{metric["after"]:.1f}'
                delta = f'{metric["delta_pct"]:+.1f}%' if metric['delta_pct'] is not None else '—'
            tag = {'better': '改善', 'worse': '变差'}.get(metric['state'], '')
            lines.append(f'| {metric["name"]} | {before} | {after} | {delta} {tag} |')
        changed = [e for e in compare.get('endpoints') or [] if e.get('p95_delta_pct') is not None]
        if changed:
            lines += ['', '接口 P95 变化（Top 5）：', '',
                      '| 接口 | 上次 P95 | 本次 P95 | 变化 |', '| --- | ---: | ---: | ---: |']
            for item in changed[:5]:
                lines.append(
                    f'| {item["label"]} | {item["before_p95"]:.1f} | '
                    f'{item["after_p95"]:.1f} | {item["p95_delta_pct"]:+.1f}% |')
    lines += ['', '## 结论与建议', '']
    lines += [f'- {note}' for note in notes]
    lines += ['', f'> 生成时间：{datetime.now().astimezone().isoformat(timespec="seconds")}', '']
    return '\n'.join(lines)


def write_reports(session, args, result, notes, compare, report_dir: str) -> dict:
    summary = result['summary']
    config = result['config']
    if getattr(args, 'anonymize', False):
        config = dict(config)
        config['username'] = '***'
        if config.get('account_usernames'):
            config['account_usernames'] = [
                f'账号{i + 1}' for i in range(len(config['account_usernames']))]
    report_dir = resolve_report_dir(report_dir)
    if os.path.abspath(report_dir) != os.path.abspath(getattr(args, 'report_dir', report_dir)):
        print(f'[警告] 报告目录不可写，改写到：{report_dir}')
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    md_path = os.path.join(report_dir, f'loadtest_{stamp}.md')
    json_path = os.path.join(report_dir, f'loadtest_{stamp}.json')
    ctx = {
        'config': config,
        'summary': summary,
        'steps': result.get('steps') or [],
        'capacity': result.get('capacity'),
        'journeys': result.get('traffic_summary') or [],
        'endpoints': session.endpoints,
        'notes': notes,
        'compare': compare,
    }
    with open(md_path, 'w', encoding='utf-8') as fh:
        fh.write(render_markdown(ctx))
    json_data = {
        'version': 2,
        'tool': 'bcm-loadtest',
        'config': config,
        'summary': summary,
        'steps': result.get('steps') or [],
        'capacity': result.get('capacity'),
        'journeys': result.get('traffic_summary') or [],
        'notes': notes,
    }
    with open(json_path, 'w', encoding='utf-8') as fh:
        json.dump(json_data, fh, ensure_ascii=False)
    html_path = None
    if not getattr(args, 'no_html', False):
        html_path = os.path.join(report_dir, f'loadtest_{stamp}.html')
        with open(html_path, 'w', encoding='utf-8') as fh:
            fh.write(render_html(ctx))
    return {'markdown': md_path, 'html': html_path, 'json': json_path, 'dir': report_dir}


def _print_summary(reporter, result, paths, compare, notes, capacity=None):
    summary = result['summary']
    reporter.log('\n=== 压测结果 ===')
    reporter.log(
        f'总请求 {summary["total"]}　QPS {summary["qps"]:.1f}　'
        f'错误 {summary["errors"]}（{summary["error_rate"] * 100:.2f}%）')
    reporter.log(
        f'P50 {summary["p50"]:.1f}ms　P95 {summary["p95"]:.1f}ms　P99 {summary["p99"]:.1f}ms')
    reporter.log(f'{"接口":<18}{"请求":>7}{"QPS":>8}{"P50":>9}{"P95":>9}{"P99":>9}{"错误":>6}')
    for row in summary['rows']:
        reporter.log(
            f'{row["label"]:<18}{row["count"]:>7}{row["qps"]:>8.1f}'
            f'{row["p50"]:>9.1f}{row["p95"]:>9.1f}{row["p99"]:>9.1f}{row["errors"]:>6}')
    if capacity:
        reporter.log('\n=== 容量探测结论 ===')
        unit = _capacity_unit(capacity.get('dimension'))
        if capacity.get('supported'):
            reporter.log(
                f'  服务器性能上限：约 {float(capacity["best_target"]):g} {unit}'
                f'（实测 {float(capacity["best_qps"]):.1f} QPS，'
                f'P95 {float(capacity["best_p95"]):.0f}ms）')
            if capacity.get('limit_target') is not None:
                reporter.log(
                    f'  临界档位：{float(capacity["limit_target"]):g} {unit} 未通过'
                    f'（{capacity.get("limit_reason") or "超出阈值"}）')
                reporter.log(f'  瓶颈信号：{capacity.get("bottleneck")}')
            else:
                reporter.log('  临界档位：已达最高档位仍未触顶（可调高 --auto-max 继续探）')
            reporter.log(
                f'  建议安全水位：≤ {float(capacity.get("safe_target") or 0):g} {unit}'
                '（约上限的 80%）')
        else:
            reporter.log(f'  未测出稳定上限：{capacity.get("reason") or "首档即未通过"}')
    if compare:
        reporter.log('\n=== 与上次对比 ===')
        reporter.log(
            f'基线：{compare.get("baseline_path") or "?"}'
            f'（{compare.get("baseline_started_at") or "开始时间未知"}）')
        if compare.get('config_diffs'):
            reporter.log('参数差异：' + '；'.join(compare['config_diffs']))
        for metric in compare.get('metrics') or []:
            if metric['percent']:
                before = f'{metric["before"] * 100:.2f}%'
                after = f'{metric["after"] * 100:.2f}%'
                delta = f'{metric["delta"] * 100:+.2f}pp'
            elif metric['key'] == 'total':
                before, after = f'{metric["before"]:.0f}', f'{metric["after"]:.0f}'
                delta = f'{metric["delta"]:+.0f}'
            else:
                before, after = f'{metric["before"]:.1f}', f'{metric["after"]:.1f}'
                delta = f'{metric["delta_pct"]:+.1f}%' if metric['delta_pct'] is not None else '—'
            tag = {'better': ' [改善]', 'worse': ' [变差]'}.get(metric['state'], '')
            reporter.log(f'  {metric["name"]}: {before} → {after}（{delta}）{tag}')
    reporter.log('\n结论：')
    for note in notes:
        reporter.log(f'  - {note}')
    reporter.log(f'\n报告已生成：\n  {paths["markdown"]}')
    if paths.get('html'):
        reporter.log(f'  {paths["html"]}')
    reporter.log(f'  {paths["json"]}')


def finalize_run(session, args, result, reporter):
    """基线对比 + 结论 + 写报告 + 控制台汇总。"""
    summary = result['summary']
    config = result['config']
    steps = result.get('steps')
    report_dir = resolve_report_dir(getattr(args, 'report_dir', 'reports/loadtest'))
    compare = None
    if not getattr(args, 'no_compare', False):
        baseline_path = getattr(args, 'baseline', None)
        baseline_data = None
        if baseline_path:
            baseline_data = load_report_json(baseline_path)
            if baseline_data is None:
                reporter.log(f'[警告] 基线报告不可用：{baseline_path}')
        else:
            found = find_latest_baseline(report_dir, config.get('mode'))
            if found:
                baseline_path, baseline_data = found
        if baseline_data is not None:
            try:
                compare = compare_with_baseline(
                    summary, config, steps, baseline_data, baseline_path or '')
            except Exception as exc:
                logger.debug('基线对比失败', exc_info=True)
                reporter.log(f'[警告] 基线对比失败：{exc}')
                compare = None
    capacity = capacity_summary(steps, config)
    notes = verdict(summary, steps=steps, compare=compare, capacity=capacity, config=config)
    result['verdict'] = notes
    result['compare'] = compare
    result['capacity'] = capacity
    paths = write_reports(session, args, result, notes, compare, report_dir)
    _print_summary(reporter, result, paths, compare, notes, capacity)
    return {
        'paths': paths, 'summary': summary, 'steps': steps,
        'compare': compare, 'verdict': notes, 'config': config,
        'capacity': capacity,
    }


def _downsample_timeline(timeline: list[dict], max_points: int = 360) -> list[dict]:
    if not timeline:
        return []
    if len(timeline) <= max_points:
        return [{
            't': item.get('t', index),
            'count': float(item.get('count', 0) or 0),
            'qps': float(item.get('qps', item.get('count', 0)) or 0),
            'errors': int(item.get('errors', 0) or 0),
            'p50': float(item.get('p50', 0) or 0),
            'p95': float(item.get('p95', 0) or 0),
            'span': 1,
        } for index, item in enumerate(timeline)]
    size = int(math.ceil(len(timeline) / max_points))
    points = []
    for start in range(0, len(timeline), size):
        chunk = timeline[start:start + size]
        n = len(chunk)
        points.append({
            't': chunk[0].get('t', start),
            'count': sum(float(c.get('count', 0) or 0) for c in chunk) / n,
            'qps': sum(float(c.get('qps', c.get('count', 0)) or 0) for c in chunk) / n,
            'errors': sum(int(c.get('errors', 0) or 0) for c in chunk),
            'p50': sum(float(c.get('p50', 0) or 0) for c in chunk) / n,
            'p95': max(float(c.get('p95', 0) or 0) for c in chunk),
            'span': n,
        })
    return points


def _nice_ticks(max_value: float, target: int = 4):
    """返回 (刻度列表, 上界)；间隔取 1/2/2.5/5×10^k 的整数倍，刻度不重复。"""
    max_value = float(max_value)
    if max_value <= 0:
        return [0.0, 1.0], 1.0
    rough = max_value / max(1, target)
    magnitude = 10 ** math.floor(math.log10(rough)) if rough > 0 else 1
    step = magnitude
    for mult in (1, 2, 2.5, 5, 10):
        candidate = mult * magnitude
        if candidate * target >= max_value:
            step = candidate
            break
    top = math.ceil(max_value / step - 1e-9) * step
    if top <= 0:
        top = step
    count = int(round(top / step))
    ticks = [round(i * step, 10) for i in range(count + 1)]
    return ticks, top


def _tick_decimals(step: float) -> int:
    for decimals in range(0, 4):
        scaled = step * (10 ** decimals)
        if abs(scaled - round(scaled)) < 1e-6:
            return decimals
    return 4


def _fmt_tick(value: float, step: float) -> str:
    decimals = _tick_decimals(step)
    if decimals == 0:
        return f'{value:.0f}'
    return f'{value:.{decimals}f}'.rstrip('0').rstrip('.')


def _fmt_ms(value: float) -> str:
    value = float(value or 0)
    return f'{value:.1f} ms' if value < 10 else f'{value:.0f} ms'


def _time_ticks(total_seconds: float, max_ticks: int = 6) -> list[float]:
    total = max(1.0, float(total_seconds))
    candidates = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200]
    step = candidates[-1]
    for candidate in candidates:
        if total / candidate <= max_ticks - 1 + 1e-9:
            step = candidate
            break
    ticks = []
    value = 0.0
    while value <= total + 1e-9:
        ticks.append(value)
        value += step
    if len(ticks) == 1:
        ticks.append(total)
    return ticks


def render_throughput_svg(timeline: list[dict], phases: list[dict] | None = None,
                          width: int = 960, height: int = 250) -> str:
    points = _downsample_timeline(timeline)
    if not points:
        return '<div class="chart-empty">没有时序数据</div>'
    left, right, top, bottom = 54, 18, 36, 30
    plot_w = width - left - right
    plot_h = height - top - bottom
    span = sum(p['span'] for p in points) or 1
    phase_total = sum(float(p.get('seconds', 0) or 0) for p in (phases or []))
    total_time = max(float(span), float(phase_total), 1.0)
    max_count = max(p['count'] for p in points) or 1.0
    ticks_y, y_top = _nice_ticks(max_count * 1.05, 4)
    step_y = (ticks_y[1] - ticks_y[0]) if len(ticks_y) > 1 else y_top
    parts = [
        f'<svg viewBox="0 0 {width} {height}" class="chart-svg" role="img" '
        'aria-label="吞吐时序图" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="18" font-size="12" font-weight="600" fill="#1f2937">'
        '吞吐（每秒完成请求数）</text>',
        f'<rect x="{width - right - 98}" y="10" width="10" height="10" rx="2" fill="#3b82f6"/>',
        f'<text x="{width - right - 84}" y="19" font-size="11" fill="#64748b">完成 QPS</text>',
    ]
    cursor = 0.0
    for index, phase in enumerate(phases or []):
        seconds = float(phase.get('seconds', 0) or 0)
        x0 = left + plot_w * min(1.0, cursor / total_time)
        x1 = left + plot_w * min(1.0, (cursor + seconds) / total_time)
        fill = '#f8fafc' if index % 2 == 0 else '#eff6ff'
        parts.append(
            f'<rect x="{x0:.1f}" y="{top}" width="{max(0.0, x1 - x0):.1f}" '
            f'height="{plot_h}" fill="{fill}"/>')
        label = html_lib.escape(str(phase.get('name') or ''))
        if seconds > 2 and x1 - x0 > 34 and label:
            parts.append(
                f'<text x="{x0 + 5:.1f}" y="{top + 14:.1f}" font-size="10" fill="#94a3b8">'
                f'{label}</text>')
        cursor += seconds
    for tick in ticks_y:
        y = top + plot_h * (1 - tick / y_top)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            'stroke="#eef2f7" stroke-width="1"/>')
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" font-size="11" fill="#94a3b8" '
            f'text-anchor="end">{_fmt_tick(tick, step_y)}</text>')
    cursor_t = 0.0
    for point in points:
        x0 = left + plot_w * (cursor_t / total_time)
        bar_w = max(1.6, plot_w * (point['span'] / total_time) - 1.2)
        bar_h = plot_h * min(1.0, point['count'] / y_top)
        y = top + plot_h - bar_h
        start_label = int(round(cursor_t))
        parts.append(
            f'<rect x="{x0:.1f}" y="{y:.1f}" width="{bar_w:.1f}" '
            f'height="{max(0.0, bar_h):.1f}" rx="1.5" fill="#3b82f6" fill-opacity="0.82">'
            f'<title>{start_label}s: {point["count"]:g} QPS，错误 {point["errors"]}</title></rect>')
        cursor_t += point['span']
    base_y = top + plot_h
    parts.append(
        f'<line x1="{left}" y1="{base_y:.1f}" x2="{left + plot_w}" y2="{base_y:.1f}" '
        'stroke="#cbd5e1" stroke-width="1"/>')
    for tick in _time_ticks(total_time):
        x = left + plot_w * min(1.0, tick / total_time)
        parts.append(
            f'<line x1="{x:.1f}" y1="{base_y:.1f}" x2="{x:.1f}" y2="{base_y + 4:.1f}" '
            'stroke="#cbd5e1"/>')
        parts.append(
            f'<text x="{x:.1f}" y="{height - 8}" font-size="11" fill="#64748b" '
            f'text-anchor="middle">{tick:g}s</text>')
    parts.append('</svg>')
    return ''.join(parts)


def render_latency_svg(timeline: list[dict], width: int = 960, height: int = 250) -> str:
    points = _downsample_timeline(timeline)
    if not points:
        return '<div class="chart-empty">没有时序数据</div>'
    max_p95 = max(p['p95'] for p in points)
    max_p50 = max(p['p50'] for p in points)
    peak = max(max_p95, max_p50)
    if peak <= 0:
        return '<div class="chart-empty">没有延迟数据</div>'
    left, right, top, bottom = 54, 18, 36, 30
    plot_w = width - left - right
    plot_h = height - top - bottom
    span = sum(p['span'] for p in points) or 1
    ticks_y, y_top = _nice_ticks(peak * 1.05, 4)
    step_y = (ticks_y[1] - ticks_y[0]) if len(ticks_y) > 1 else y_top
    parts = [
        f'<svg viewBox="0 0 {width} {height}" class="chart-svg" role="img" '
        'aria-label="延迟时序图" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="18" font-size="12" font-weight="600" fill="#1f2937">'
        '延迟（毫秒，每秒 P50 / P95）</text>',
        f'<circle cx="{width - right - 140}" cy="15" r="4" fill="#ef4444"/>'
        f'<text x="{width - right - 130}" y="19" font-size="11" fill="#64748b">P95</text>',
        f'<circle cx="{width - right - 84}" cy="15" r="4" fill="#2563eb"/>'
        f'<text x="{width - right - 74}" y="19" font-size="11" fill="#64748b">P50</text>',
    ]
    for tick in ticks_y:
        y = top + plot_h * (1 - tick / y_top)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            'stroke="#eef2f7" stroke-width="1"/>')
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" font-size="11" fill="#94a3b8" '
            f'text-anchor="end">{_fmt_tick(tick, step_y)}</text>')
    base_y = top + plot_h
    parts.append(
        f'<line x1="{left}" y1="{base_y:.1f}" x2="{left + plot_w}" y2="{base_y:.1f}" '
        'stroke="#cbd5e1" stroke-width="1"/>')
    for tick in _time_ticks(span):
        x = left + plot_w * min(1.0, tick / span)
        parts.append(
            f'<text x="{x:.1f}" y="{height - 8}" font-size="11" fill="#64748b" '
            f'text-anchor="middle">{tick:g}s</text>')
    cursor_t = 0.0
    p50_pts, p95_pts, dots = [], [], []
    for point in points:
        x = left + plot_w * ((cursor_t + point['span'] / 2.0) / span)
        y50 = top + plot_h * (1 - min(1.0, point['p50'] / y_top))
        y95 = top + plot_h * (1 - min(1.0, point['p95'] / y_top))
        p50_pts.append(f'{x:.1f},{y50:.1f}')
        p95_pts.append(f'{x:.1f},{y95:.1f}')
        if len(points) <= 40:
            dots.append(
                f'<circle cx="{x:.1f}" cy="{y95:.1f}" r="2.4" fill="#ef4444"/>'
                f'<circle cx="{x:.1f}" cy="{y50:.1f}" r="2.4" fill="#2563eb"/>')
        cursor_t += point['span']
    parts.append(
        f'<polyline points="{" ".join(p50_pts)}" fill="none" stroke="#2563eb" '
        'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    parts.append(
        f'<polyline points="{" ".join(p95_pts)}" fill="none" stroke="#ef4444" '
        'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    parts.extend(dots)
    parts.append('</svg>')
    return ''.join(parts)


REPORT_CSS = """
:root{--bg:#f3f6fb;--card:#fff;--text:#1f2937;--muted:#6b7280;--border:#e2e8f0;--accent:#2563eb;--ok:#16a34a;--warn:#d97706;--bad:#dc2626}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.55;font-size:14px}
.wrap{max-width:1120px;margin:0 auto;padding:24px 18px 40px}
.hero{background:linear-gradient(135deg,#1e3a8a,#2563eb);color:#fff;border-radius:14px;padding:20px 24px;display:flex;gap:16px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:14px}
.hero h1{margin:0;font-size:22px;letter-spacing:.3px}
.hero .sub{margin:4px 0 0;font-size:13px;opacity:.85}
.hero .pill{background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.28);border-radius:999px;padding:4px 12px;font-size:12px;white-space:nowrap}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:16px 18px;margin:14px 0;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.card h2{margin:0 0 12px;font-size:15px;display:flex;align-items:center;gap:8px}
.card h2::before{content:"";display:inline-block;width:4px;height:15px;border-radius:2px;background:var(--accent)}
.card h3{margin:16px 0 8px;font-size:13.5px;color:#334155}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.kpi{background:#f8fafc;border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.kpi .label{font-size:12px;color:var(--muted)}
.kpi .value{font-size:22px;font-weight:700;margin-top:2px;color:#0f172a}
.kpi .sub{font-size:12px;color:var(--muted);margin-top:2px}
.kpi.good .value{color:var(--ok)} .kpi.warn .value{color:var(--warn)} .kpi.bad .value{color:var(--bad)}
.params{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:8px 22px;margin:0}
.params>div{display:flex;gap:8px;align-items:baseline;font-size:13px;min-width:0}
.params .k{color:var(--muted);white-space:nowrap;flex:0 0 auto}
.params .v{font-weight:600;word-break:break-word;min-width:0}
.table-wrap{overflow-x:auto;border:1px solid var(--border);border-radius:10px}
table{border-collapse:collapse;width:100%;margin:0;font-size:12.5px}
th,td{border-bottom:1px solid #edf1f6;padding:8px 10px;text-align:right;white-space:nowrap}
th{background:#f8fafc;color:#475569;font-weight:600;position:sticky;top:0}
td:first-child,th:first-child{text-align:left}
tbody tr:nth-child(even){background:#fbfcfe}
tbody tr:hover{background:#f1f6ff}
tbody tr:last-child td{border-bottom:0}
.chart-card{background:#fff;border:1px solid var(--border);border-radius:10px;padding:8px 10px;margin:10px 0}
.chart-svg{width:100%;height:auto;display:block}
.chart-empty{padding:28px 0;text-align:center;color:#94a3b8;font-size:13px}
.muted{color:var(--muted);font-size:12.5px}
ul{padding-left:20px;margin:8px 0} li{margin:5px 0}
.findings{list-style:none;padding:0;margin:0}
.findings li{border-left:3px solid #cbd5e1;background:#f8fafc;border-radius:8px;padding:9px 12px;margin:8px 0}
.findings li.high{border-left-color:var(--bad);background:#fef2f2}
.findings li.mid{border-left-color:var(--warn);background:#fffbeb}
.findings li.info{border-left-color:var(--accent);background:#eff6ff}
.badge{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:700;margin-right:6px}
.badge.high{background:#fee2e2;color:#b91c1c}.badge.mid{background:#fef3c7;color:#b45309}.badge.info{background:#dbeafe;color:#1d4ed8}
.footer{color:#94a3b8;font-size:12px;text-align:center;margin-top:18px}
@media (max-width:640px){.wrap{padding:14px 10px 28px}.hero{padding:16px}.kpi .value{font-size:19px}}
@media print{body{background:#fff}.card,.chart-card{box-shadow:none}}
"""


def render_html(ctx: dict) -> str:
    config = ctx['config']
    summary = ctx['summary']
    steps = ctx.get('steps') or []
    compare = ctx.get('compare')
    notes = ctx.get('notes') or []
    endpoints = ctx.get('endpoints') or []
    journeys = ctx.get('journeys') or []
    mode = config.get('mode')
    esc = html_lib.escape
    params = [
        ('目标地址', config['base_url']),
        ('登录账号', f'{config["username"]}（{config["role"]}）'),
        ('比赛范围', config.get('cid') or '未指定'),
        ('开始时间', config['started_at']),
        ('模式', MODE_LABELS.get(mode, str(mode))),
        ('流量模型', config.get('traffic') or '—'),
    ]
    if config.get('accounts_count'):
        names = config.get('account_usernames') or []
        more = '…' if len(names) > 5 else ''
        params.append(('账号池', f'{config["accounts_count"]} 个账号（{"、".join(names[:5])}{more}）'))
    if config.get('writes'):
        params.append(('写路径', '已开启（股票资金账户 CRUD，自动清理）'))
    if config.get('static_paths'):
        params.append(('静态资源', '、'.join(config['static_paths'])))
    if _shows_think(config):
        params.append(('思考时间', f'{config.get("think")}s（'
                       f'{THINK_DIST_LABELS.get(config.get("think_dist"), config.get("think_dist"))}）'))
    if config.get('phases'):
        params.append(('阶段曲线', _phase_desc(config['phases'])))
    if mode == 'auto' and config.get('auto'):
        params.append(('自动阶梯（容量探测）', _auto_headline(config['auto'])))
    if mode in ('duration', 'rps'):
        params.append(('计划时长', f'{_fmt_num(float(config["duration"]))}s'))
    if mode in ('requests', 'rps'):
        params.append(('目标请求数', str(config['requests'])))
    if mode == 'rps':
        params.append(('目标 RPS', f'{config["rps"]:.1f}'))
    if mode == 'ws':
        params.append(('并发连接', str(config['users'])))
    elif mode != 'auto':
        params.append(('并发用户', str(config['users'])))
    if config.get('client_procs') is not None:
        cpu_ratio = config.get('client_cpu_ratio')
        cpu_txt = (f'，压测端 CPU 约 {float(cpu_ratio):.2f} 核·秒/秒'
                   if cpu_ratio is not None else '')
        params.append(('发压方式', f'{int(config["client_procs"])} 个进程{cpu_txt}'))
    params.append(('实际耗时', f'{summary["duration"]:.1f}s'))
    params.append(('可用接口', f'{len(endpoints)} 个'))
    if config.get('interrupted'):
        params.append(('备注', '手动中断（已保存部分数据）'))
    elif config.get('stopped'):
        params.append(('备注', '手动提前停止'))
    params_html = ''.join(
        f'<div><span class="k">{esc(str(k))}</span><span class="v">{esc(str(v))}</span></div>'
        for k, v in params)

    def table(headers, rows):
        head = ''.join(f'<th>{esc(str(h))}</th>' for h in headers)
        body = ''.join(
            '<tr>' + ''.join(f'<td>{esc(str(cell))}</td>' for cell in row) + '</tr>'
            for row in rows)
        return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead>' \
               f'<tbody>{body}</tbody></table></div>'

    p95_cls = 'bad' if summary['p95'] > 500 else ('warn' if summary['p95'] > 200 else 'good')
    err_cls = 'good' if summary['errors'] == 0 else 'bad'
    kpi_html = (
        '<div class="kpi-grid">'
        f'<div class="kpi"><div class="label">总请求数</div>'
        f'<div class="value">{summary["total"]}</div>'
        f'<div class="sub">错误 {summary["errors"]}（{summary["error_rate"] * 100:.2f}%）</div></div>'
        f'<div class="kpi"><div class="label">吞吐 QPS</div>'
        f'<div class="value">{summary["qps"]:.1f}</div>'
        f'<div class="sub">实际耗时 {summary["duration"]:.1f}s</div></div>'
        f'<div class="kpi"><div class="label">P50</div>'
        f'<div class="value">{_fmt_ms(summary["p50"])}</div>'
        '<div class="sub">中位数</div></div>'
        f'<div class="kpi {p95_cls}"><div class="label">P95</div>'
        f'<div class="value">{_fmt_ms(summary["p95"])}</div>'
        '<div class="sub">95% 请求不超过</div></div>'
        f'<div class="kpi"><div class="label">P99</div>'
        f'<div class="value">{_fmt_ms(summary["p99"])}</div>'
        '<div class="sub">99% 请求不超过</div></div>'
        f'<div class="kpi {err_cls}"><div class="label">错误数</div>'
        f'<div class="value">{summary["errors"]}</div>'
        f'<div class="sub">错误率 {summary["error_rate"] * 100:.2f}%</div></div>'
        '</div>')
    sections = [f'<section class="card"><h2>总体</h2>{kpi_html}</section>']

    ws = config.get('ws')
    if ws:
        ws_rows = [
            ['并发连接数', str(ws.get('users', config.get('users', 0)))],
            ['连接尝试 / 成功 / 失败',
             f'{ws.get("attempts", 0)} / {ws.get("connected", 0)} / {ws.get("connect_failures", 0)}'],
            ['最大同时在线', str(ws.get('max_active', 0))],
            ['收到推送消息 / Ping / Pong',
             f'{ws.get("messages", 0)} / {ws.get("pings", 0)} / {ws.get("pongs", 0)}'],
            ['重连次数 / 连接关闭', f'{ws.get("reconnects", 0)} / {ws.get("closes", 0)}'],
        ]
        sections.append('<section class="card"><h2>WebSocket 结果</h2>'
                        + table(['指标', '数值'], ws_rows) + '</section>')

    sections.append(
        '<section class="card"><h2>时序图</h2>'
        f'<div class="chart-card">{render_throughput_svg(summary.get("timeline") or [], config.get("phases") or [])}</div>'
        f'<div class="chart-card">{render_latency_svg(summary.get("timeline") or [])}</div>'
        '</section>')

    if steps:
        step_rows = []
        for index, step in enumerate(steps, start=1):
            text = '通过' if step.get('passed') else f'未通过：{step.get("stop_reason") or "超阈值"}'
            if step.get('reached_max'):
                text += '（已达最高档位）'
            step_rows.append([
                f'{index}（{_step_kind_label(step)}）', step_target_label(step),
                f'{step["qps"]:.1f}', f'{step["p50"]:.1f}', f'{step["p95"]:.1f}',
                f'{step["p99"]:.1f}', f'{step["error_rate"] * 100:.2f}%', text,
            ])
        sections.append('<section class="card"><h2>阶梯结果</h2>' + table(
            ['档位', '目标', '实际 QPS', 'P50', 'P95', 'P99', '错误率', '结果'],
            step_rows) + '</section>')
    capacity = ctx.get('capacity')
    if capacity:
        sections.append('<section class="card"><h2>容量探测结论</h2>'
                        + table(['项目', '结论'], _capacity_rows(capacity)) + '</section>')

    endpoint_rows = []
    for row in summary['rows']:
        statuses = ', '.join(f'{code}×{count}' for code, count in sorted(row['statuses'].items()))
        endpoint_rows.append([
            row['label'], row['count'], f'{row["qps"]:.1f}', f'{row["p50"]:.1f}',
            f'{row["p95"]:.1f}', f'{row["p99"]:.1f}', f'{row["max"]:.1f}',
            row['errors'], statuses,
        ])
    sections.append('<section class="card"><h2>分接口</h2>' + table(
        ['接口', '请求数', 'QPS', 'P50', 'P95', 'P99', 'Max', '错误', '状态码'],
        endpoint_rows) + '</section>')

    if journeys:
        journey_rows = [[
            j['label'], f'{j["share"] * 100:.1f}%', f'×{j["think"]:g}',
            '、'.join(j['requests']),
        ] for j in journeys]
        sections.append('<section class="card"><h2>流量模型</h2>' + table(
            ['动作/页面', '权重占比', '思考倍率', '接口'], journey_rows) + '</section>')

    if compare:
        parts = ['<section class="card"><h2>与上次对比</h2>']
        parts.append(
            f'<p class="muted">基线：{esc(str(compare.get("baseline_path") or "?"))}'
            f'（{esc(str(compare.get("baseline_started_at") or "开始时间未知"))}）<br>'
            f'参数差异：{esc("；".join(compare.get("config_diffs") or []) or "无")}</p>')
        metric_rows = []
        for metric in compare.get('metrics') or []:
            if metric['percent']:
                before = f'{metric["before"] * 100:.2f}%'
                after = f'{metric["after"] * 100:.2f}%'
                delta = f'{metric["delta"] * 100:+.2f}pp'
            elif metric['key'] == 'total':
                before = f'{metric["before"]:.0f}'
                after = f'{metric["after"]:.0f}'
                delta = f'{metric["delta"]:+.0f}'
            else:
                before = f'{metric["before"]:.1f}'
                after = f'{metric["after"]:.1f}'
                delta = (f'{metric["delta_pct"]:+.1f}%'
                         if metric['delta_pct'] is not None else '—')
            tag = {'better': ' 改善', 'worse': ' 变差'}.get(metric['state'], '')
            metric_rows.append([metric['name'], before, after, delta + tag])
        parts.append(table(['指标', '上次', '本次', '变化'], metric_rows))
        changed = [e for e in compare.get('endpoints') or [] if e.get('p95_delta_pct') is not None]
        if changed:
            parts.append('<h3>接口 P95 变化（Top 5）</h3>' + table(
                ['接口', '上次 P95', '本次 P95', '变化'],
                [[e['label'], f'{e["before_p95"]:.1f}', f'{e["after_p95"]:.1f}',
                  f'{e["p95_delta_pct"]:+.1f}%'] for e in changed[:5]]))
        parts.append('</section>')
        sections.append(''.join(parts))

    sections.append('<section class="card"><h2>结论与建议</h2><ul>'
                    + ''.join(f'<li>{esc(str(note))}</li>' for note in notes)
                    + '</ul></section>')
    hero = (
        '<header class="hero"><div><h1>压测报告</h1>'
        f'<p class="sub">{esc(str(MODE_LABELS.get(mode, mode)))} · '
        f'{esc(str(config.get("started_at") or ""))}</p></div>'
        f'<span class="pill">bcm-loadtest v{esc(VERSION)}</span></header>')
    params_section = ('<section class="card"><h2>基本信息</h2>'
                      f'<div class="params">{params_html}</div></section>')
    footer = (f'<p class="footer">生成时间：'
              f'{esc(datetime.now().astimezone().isoformat(timespec="seconds"))}'
              f' · bcm-loadtest v{esc(VERSION)}</p>')
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<title>压测报告</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<style>{REPORT_CSS}</style></head><body><div class="wrap">'
        + hero + params_section + ''.join(sections) + footer +
        '</div></body></html>')


# ---------------------------------------------------------------- WebSocket 压测
class _WSConnection:
    """极简 WebSocket 客户端连接（RFC6455：握手、帧解析、客户端掩码发送）。"""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()

    def _read_exact(self, size: int, stop_event=None) -> bytes:
        while len(self.buf) < size:
            try:
                chunk = self.sock.recv(max(4096, size - len(self.buf)))
            except socket.timeout:
                if stop_event is not None and stop_event.is_set():
                    raise EOFError('停止') from None
                continue
            if not chunk:
                raise EOFError('连接已关闭')
            self.buf.extend(chunk)
        data = bytes(self.buf[:size])
        del self.buf[:size]
        return data

    def read_frame(self, stop_event=None):
        header = self._read_exact(2, stop_event)
        opcode = header[0] & 0x0F
        masked = bool(header[1] & 0x80)
        length = header[1] & 0x7F
        if length == 126:
            length = struct.unpack('!H', self._read_exact(2, stop_event))[0]
        elif length == 127:
            length = struct.unpack('!Q', self._read_exact(8, stop_event))[0]
        mask = self._read_exact(4, stop_event) if masked else b''
        payload = self._read_exact(length, stop_event) if length else b''
        if masked:
            payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        return opcode, payload

    def send_frame(self, opcode: int, payload: bytes = b'') -> None:
        mask = os.urandom(4)
        header = bytearray([0x80 | (opcode & 0x0F)])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack('!H', length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack('!Q', length))
        header.extend(mask)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)


def _ws_handshake(sock, host, port, path, token, timeout):
    key = base64.b64encode(os.urandom(16)).decode('ascii')
    query = urlencode({'token': token}) if token else ''
    target = f'{path}?{query}' if query else path
    request = (
        f'GET {target} HTTP/1.1\r\n'
        f'Host: {host}:{port}\r\n'
        'Upgrade: websocket\r\n'
        'Connection: Upgrade\r\n'
        f'Sec-WebSocket-Key: {key}\r\n'
        'Sec-WebSocket-Version: 13\r\n'
        '\r\n'
    ).encode('ascii')
    sock.sendall(request)
    sock.settimeout(timeout)
    header_buf = b''
    while b'\r\n\r\n' not in header_buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError('握手期间连接关闭')
        header_buf += chunk
        if len(header_buf) > 65536:
            raise ValueError('握手响应过大')
    head, leftover = header_buf.split(b'\r\n\r\n', 1)
    lines = head.decode('latin-1').split('\r\n')
    status_parts = lines[0].split() if lines else []
    if len(status_parts) < 2 or status_parts[1] != '101':
        raise ValueError(f'WebSocket 升级失败：{lines[0] if lines else "无响应"}')
    headers = {}
    for line in lines[1:]:
        if ':' in line:
            name, value = line.split(':', 1)
            headers[name.strip().lower()] = value.strip()
    expected = base64.b64encode(hashlib.sha1(
        (key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode('ascii')).digest()).decode('ascii')
    accept = headers.get('sec-websocket-accept')
    if accept and accept != expected:
        raise ValueError('Sec-WebSocket-Accept 校验失败')
    conn = _WSConnection(sock)
    if leftover:
        conn.buf.extend(leftover)
    return conn


def _ws_connect(host, port, path, token, use_ssl, insecure, timeout):
    started = time.perf_counter()
    sock = socket.create_connection((host, port), timeout=timeout)
    if use_ssl:
        context = ssl.create_default_context()
        if insecure:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        sock = context.wrap_socket(sock, server_hostname=host)
    try:
        conn = _ws_handshake(sock, host, port, path, token, timeout)
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise
    return conn, max(0.0, (time.perf_counter() - started) * 1000.0)


class _WSMetrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.attempts = 0
        self.connected = 0
        self.connect_failures = 0
        self.reconnects = 0
        self.messages = 0
        self.pings = 0
        self.pongs = 0
        self.active = 0
        self.max_active = 0
        self.closes = 0

    def inc(self, name: str, delta: int = 1) -> None:
        with self.lock:
            value = getattr(self, name) + delta
            setattr(self, name, value)
            if name == 'active' and value > self.max_active:
                self.max_active = value

    def snapshot(self) -> dict:
        with self.lock:
            return {
                'attempts': self.attempts, 'connected': self.connected,
                'connect_failures': self.connect_failures, 'reconnects': self.reconnects,
                'messages': self.messages, 'pings': self.pings, 'pongs': self.pongs,
                'active': self.active, 'max_active': self.max_active, 'closes': self.closes,
            }


def _ws_client_worker(host, port, use_ssl, insecure, path, token, timeout, stats, metrics,
                      stop_event):
    while not stop_event.is_set():
        metrics.inc('attempts')
        started = time.perf_counter()
        try:
            conn, latency_ms = _ws_connect(host, port, path, token, use_ssl, insecure, timeout)
        except Exception:
            metrics.inc('connect_failures')
            stats.record('WebSocket 握手', max(0.0, (time.perf_counter() - started) * 1000), 0)
            if stop_event.wait(0.5):
                break
            continue
        stats.record('WebSocket 握手', latency_ms, 101)
        metrics.inc('connected')
        metrics.inc('active')
        try:
            conn.sock.settimeout(0.5)
            while not stop_event.is_set():
                try:
                    opcode, payload = conn.read_frame(stop_event)
                except EOFError:
                    metrics.inc('closes')
                    break
                except (OSError, ValueError):
                    metrics.inc('closes')
                    break
                if opcode in (0x1, 0x2):
                    metrics.inc('messages')
                elif opcode == 0x9:
                    metrics.inc('pings')
                    try:
                        conn.send_frame(0xA, payload)
                        metrics.inc('pongs')
                    except Exception:
                        metrics.inc('closes')
                        break
                elif opcode == 0x8:
                    metrics.inc('closes')
                    try:
                        conn.send_frame(0x8, payload[:2])
                    except Exception:
                        pass
                    break
        finally:
            metrics.inc('active', -1)
            try:
                conn.sock.close()
            except Exception:
                pass
        if not stop_event.is_set():
            metrics.inc('reconnects')
            if stop_event.wait(0.2):
                break


def _run_ws_mode(session, args, stats, reporter, stop_event) -> dict:
    parsed = urlparse(session.base_url)
    use_ssl = parsed.scheme == 'https'
    host = parsed.hostname or '127.0.0.1'
    port = parsed.port or (443 if use_ssl else 80)
    path = getattr(args, 'ws_path', None) or '/ws/notifications'
    ws_url = getattr(args, 'ws_url', None)
    if ws_url:
        ws_parsed = urlparse(ws_url)
        if ws_parsed.scheme not in ('ws', 'wss') or not ws_parsed.hostname:
            raise SystemExit(f'--ws-url 不合法：{ws_url}（示例 ws://127.0.0.1:8001/ws/notifications）')
        use_ssl = ws_parsed.scheme == 'wss'
        host = ws_parsed.hostname
        port = ws_parsed.port or (443 if use_ssl else 80)
        path = ws_parsed.path or '/ws/notifications'
    if not path.startswith('/'):
        path = '/' + path
    users = max(1, int(args.users))
    duration = float(args.duration)
    metrics = _WSMetrics()
    ws_stop = threading.Event()
    reporter.log(
        f'WebSocket 压测：{users} 个连接 → ws{"s" if use_ssl else ""}://{host}:{port}{path}，'
        f'{duration:g}s')
    threads = [
        threading.Thread(
            target=_ws_client_worker,
            args=(host, port, use_ssl, bool(getattr(args, 'insecure', False)), path,
                  session.token, float(args.timeout), stats, metrics, ws_stop),
            daemon=True)
        for _ in range(users)
    ]
    for thread in threads:
        thread.start()
    while True:
        elapsed = time.time() - stats.started_at
        snap = metrics.snapshot()
        reporter.progress(
            min(elapsed, duration), duration,
            f'WS 在线 {snap["active"]}/{users}  连接 {snap["connected"]}  '
            f'失败 {snap["connect_failures"]}  消息 {snap["messages"]}  重连 {snap["reconnects"]}',
            label='压测')
        reporter.status({'mode': 'ws', 'elapsed': elapsed, 'active': snap['active'],
                         'connected': snap['connected'], 'messages': snap['messages']})
        if stop_event.is_set() or elapsed >= duration:
            break
        time.sleep(0.2)
    ws_stop.set()
    deadline = time.time() + 2.0
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.time()))
    snap = metrics.snapshot()
    snap['users'] = users
    snap['duration'] = round(time.time() - stats.started_at, 2)
    snap['path'] = path
    return snap


# ---------------------------------------------------------------- 网络日志智能分析
def _parse_iso_dt(value):
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    text = str(value)
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed


def _percentile_stats(durations: list[float]) -> dict:
    if not durations:
        return {'p50': 0.0, 'p95': 0.0, 'p99': 0.0, 'max': 0.0, 'avg': 0.0}
    return {
        'p50': round(percentile(durations, 50), 1),
        'p95': round(percentile(durations, 95), 1),
        'p99': round(percentile(durations, 99), 1),
        'max': round(max(durations), 1),
        'avg': round(sum(durations) / len(durations), 1),
    }


def _hour_entry(hour_key: datetime, data: dict | None) -> dict:
    if not data:
        return {
            'hour': hour_key.isoformat(timespec='minutes'),
            'label': hour_key.strftime('%m-%d %H:00'),
            'label_short': hour_key.strftime('%m-%d %H时'),
            'count': 0, 'e4xx': 0, 'e5xx': 0, 'e429': 0, 'p95': 0.0,
        }
    stats = _percentile_stats(data['durations'])
    return {
        'hour': hour_key.isoformat(timespec='minutes'),
        'label': hour_key.strftime('%m-%d %H:00'),
        'label_short': hour_key.strftime('%m-%d %H时'),
        'count': data['count'], 'e4xx': data['e4xx'], 'e5xx': data['e5xx'],
        'e429': data['e429'], 'p95': stats['p95'],
    }


def analyze_log_rows(rows: list[dict], *, role_map: dict | None = None, days: int | None = None,
                     scanned: int = 0, truncated: bool = False,
                     slow_threshold_ms: float = 1000.0) -> dict:
    """纯函数：对网络日志行做聚合分析（慢接口/热点/错误/时段/异常/建议），不依赖网络。"""
    slow_threshold_ms = float(slow_threshold_ms or 1000.0)
    records = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = str(row.get('path') or '')
        if not path:
            continue
        method = str(row.get('method') or 'GET').upper()
        try:
            status = int(row.get('status'))
        except (TypeError, ValueError):
            status = 0
        raw_duration = row.get('durationMs')
        duration = float(raw_duration) if isinstance(raw_duration, (int, float)) else None
        snap = row.get('deviceSnapshot') if isinstance(row.get('deviceSnapshot'), dict) else {}
        uid = row.get('userId')
        try:
            uid = int(uid) if uid is not None else None
        except (TypeError, ValueError):
            uid = None
        comp = row.get('competitionId')
        try:
            comp = int(comp) if comp is not None else None
        except (TypeError, ValueError):
            comp = None
        records.append({
            'method': method, 'path': path, 'norm': normalize_path(path),
            'status': status, 'duration': duration, 't': _parse_iso_dt(row.get('occurredAt')),
            'userId': uid, 'username': row.get('username'), 'competitionId': comp,
            'browser': str(snap.get('browser') or '').strip(),
            'ip': row.get('ip') or snap.get('ip') or '',
        })
    total = len(records)
    generated_at = datetime.now().astimezone().isoformat(timespec='seconds')
    if total == 0:
        return {
            'generated_at': generated_at, 'days': days, 'samples': 0, 'scanned': scanned,
            'truncated': bool(truncated),
            'range': {'from': '', 'to': '', 'span_seconds': 0.0},
            'overview': {
                'total': 0, 'distinct_users': 0, 'anonymous_requests': 0,
                'distinct_paths': 0, 'distinct_ips': 0, 'qps_avg': 0.0, 'span_seconds': 0.0,
                'peak_minute': {'bucket': '', 'count': 0, 'qps': 0.0},
                'status_groups': {'2xx': 0, '3xx': 0, '4xx': 0, '5xx': 0, 'other': 0},
                'methods': {}, 'write_share': 0.0, 'write_count': 0, 'roles': {},
            },
            'latency': {'p50': 0.0, 'p95': 0.0, 'p99': 0.0, 'max': 0.0, 'avg': 0.0,
                        'slow_count': 0, 'slow_share': 0.0,
                        'slow_threshold_ms': slow_threshold_ms, 'sample_count': 0},
            'status_codes': [], 'top_paths': [], 'slow_paths': [], 'error_paths': [],
            'all_paths': [],
            'users': [], 'competitions': [], 'browsers': [], 'hourly': [],
            'anomalies': [{'level': '提示', 'title': '没有可分析的日志', 'detail': '样本为空。'}],
            'suggestions': ['增大 --analyze-logs 天数或检查服务端是否开启网络日志。'],
        }

    status_counter: dict[int, int] = {}
    status_groups = {'2xx': 0, '3xx': 0, '4xx': 0, '5xx': 0, 'other': 0}
    method_counter: dict[str, int] = {}
    browsers: dict[str, int] = {}
    competitions: dict[str, int] = {}
    users: dict[str, dict] = {}
    have_roles = bool(role_map)
    role_counts = {'PLAYER': 0, 'ADMIN': 0, 'SUPERUSER': 0, 'OTHER': 0, 'UNKNOWN': 0}
    path_groups: dict[tuple[str, str], dict] = {}
    by_status_paths: dict[int, dict[str, int]] = {}
    times: list[datetime] = []
    ips: set[str] = set()
    user_ids: set[int] = set()
    write_count = 0
    all_durations: list[float] = []
    slow_count = 0
    anonymous = 0

    for rec in records:
        status = rec['status']
        status_counter[status] = status_counter.get(status, 0) + 1
        group = f'{status // 100}xx' if 100 <= status < 600 else 'other'
        status_groups[group] = status_groups.get(group, 0) + 1
        method = rec['method']
        method_counter[method] = method_counter.get(method, 0) + 1
        if method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            write_count += 1
        label = f'{method} {rec["norm"]}'
        by_status_paths.setdefault(status, {})
        by_status_paths[status][label] = by_status_paths[status].get(label, 0) + 1
        if rec['browser'] and rec['browser'] not in ('未知', 'Unknown'):
            browsers[rec['browser']] = browsers.get(rec['browser'], 0) + 1
        if rec['competitionId'] is not None:
            key = str(rec['competitionId'])
            competitions[key] = competitions.get(key, 0) + 1
        if rec['userId'] is not None:
            user_ids.add(rec['userId'])
            if have_roles:
                role = role_map.get(rec['userId']) if role_map else None
                role_counts[role if role in role_counts else 'UNKNOWN'] += 1
            uname = rec['username'] or f'#{rec["userId"]}'
            info = users.setdefault(uname, {
                'username': uname, 'userId': rec['userId'],
                'count': 0, 'e5xx': 0, 'e4xx': 0,
            })
            info['count'] += 1
            if status >= 500:
                info['e5xx'] += 1
            elif status >= 400:
                info['e4xx'] += 1
        else:
            anonymous += 1
            if have_roles:
                role_counts['UNKNOWN'] += 1
        if rec['ip']:
            ips.add(rec['ip'])
        if rec['t'] is not None:
            times.append(rec['t'])
        duration = rec['duration']
        if duration is not None:
            all_durations.append(duration)
            if duration > slow_threshold_ms:
                slow_count += 1
        key = (method, rec['norm'])
        grp = path_groups.setdefault(key, {
            'method': method, 'path': rec['norm'], 'count': 0, 'durations': [],
            'e5xx': 0, 'e4xx': 0, 'e429': 0, 'slow': 0,
        })
        grp['count'] += 1
        if duration is not None:
            grp['durations'].append(duration)
            if duration > slow_threshold_ms:
                grp['slow'] += 1
        if status >= 500:
            grp['e5xx'] += 1
        elif status >= 400:
            grp['e4xx'] += 1
        if status == 429:
            grp['e429'] += 1

    path_rows = []
    for grp in path_groups.values():
        stats = _percentile_stats(grp['durations'])
        path_rows.append({
            'method': grp['method'], 'path': grp['path'],
            'label': f'{grp["method"]} {grp["path"]}',
            'count': grp['count'], 'share': grp['count'] / total,
            'p50': stats['p50'], 'p95': stats['p95'], 'p99': stats['p99'],
            'max': stats['max'], 'avg': stats['avg'],
            'e5xx': grp['e5xx'], 'e4xx': grp['e4xx'], 'e429': grp['e429'],
            'error_rate': (grp['e5xx'] + grp['e4xx']) / grp['count'] if grp['count'] else 0.0,
            'e5xx_rate': grp['e5xx'] / grp['count'] if grp['count'] else 0.0,
            'slow': grp['slow'],
            'slow_share': (grp['slow'] / grp['count']) if grp['count'] else 0.0,
        })
    top_paths = sorted(path_rows, key=lambda r: (-r['count'], r['label']))[:15]
    slow_paths = sorted(
        [r for r in path_rows if r['p95'] > 0],
        key=lambda r: (-r['p95'], -r['count'], r['label']))[:10]
    error_rows = [r for r in path_rows if r['e4xx'] or r['e5xx']]
    error_paths = sorted(
        error_rows, key=lambda r: (-r['e5xx'], -r['e4xx'], -r['count']))[:10]

    status_rows = []
    for code, count in sorted(status_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:15]:
        tops = sorted(by_status_paths.get(code, {}).items(),
                      key=lambda kv: (-kv[1], kv[0]))[:3]
        status_rows.append({
            'code': code, 'count': count, 'share': count / total,
            'top_paths': [{'label': label, 'count': n} for label, n in tops],
        })

    latency = _percentile_stats(all_durations)
    latency.update({
        'slow_count': slow_count,
        'slow_share': (slow_count / total) if total else 0.0,
        'slow_threshold_ms': slow_threshold_ms,
        'sample_count': len(all_durations),
    })

    minute_counts: dict[datetime, int] = {}
    hourly_raw: dict[datetime, dict] = {}
    for rec in records:
        if rec['t'] is None:
            continue
        local_t = rec['t'].astimezone()
        minute_key = local_t.replace(second=0, microsecond=0)
        minute_counts[minute_key] = minute_counts.get(minute_key, 0) + 1
        hour_key = local_t.replace(minute=0, second=0, microsecond=0)
        bucket = hourly_raw.setdefault(hour_key, {
            'count': 0, 'e4xx': 0, 'e5xx': 0, 'e429': 0, 'durations': [],
        })
        bucket['count'] += 1
        if rec['status'] >= 500:
            bucket['e5xx'] += 1
        elif rec['status'] >= 400:
            bucket['e4xx'] += 1
        if rec['status'] == 429:
            bucket['e429'] += 1
        if rec['duration'] is not None:
            bucket['durations'].append(rec['duration'])

    span_seconds = 0.0
    range_from = range_to = ''
    if times:
        min_t, max_t = min(times), max(times)
        span_seconds = max(1.0, (max_t - min_t).total_seconds() + 1.0)
        range_from = min_t.astimezone().isoformat(timespec='seconds')
        range_to = max_t.astimezone().isoformat(timespec='seconds')
    qps_avg = (total / span_seconds) if span_seconds else 0.0
    peak_minute = {'bucket': '', 'count': 0, 'qps': 0.0}
    if minute_counts:
        peak_key, peak_count = max(minute_counts.items(), key=lambda kv: (kv[1], kv[0]))
        peak_minute = {'bucket': peak_key.isoformat(timespec='minutes'),
                       'count': peak_count, 'qps': round(peak_count / 60.0, 2)}

    hourly_rows: list[dict] = []
    if hourly_raw:
        start_hour, end_hour = min(hourly_raw), max(hourly_raw)
        total_hours = int((end_hour - start_hour).total_seconds() // 3600) + 1
        if total_hours <= 24 * 14:
            cursor = start_hour
            while cursor <= end_hour:
                hourly_rows.append(_hour_entry(cursor, hourly_raw.get(cursor)))
                cursor += timedelta(hours=1)
        else:
            for key in sorted(hourly_raw):
                hourly_rows.append(_hour_entry(key, hourly_raw[key]))

    top_users = sorted(users.values(), key=lambda u: (-u['count'], u['username']))[:5]
    for user in top_users:
        user['share'] = user['count'] / total
    top_competitions = [
        {'competitionId': key, 'count': value, 'share': value / total}
        for key, value in sorted(competitions.items(), key=lambda kv: -kv[1])[:5]]
    top_browsers = [
        {'browser': key, 'count': value, 'share': value / total}
        for key, value in sorted(browsers.items(), key=lambda kv: -kv[1])[:5]]
    roles_shares = ({key: round(value / total, 4) for key, value in role_counts.items()}
                    if have_roles else {})

    anomalies: list[dict] = []
    total_4xx = status_groups.get('4xx', 0)
    total_5xx = status_groups.get('5xx', 0)
    total_429 = status_counter.get(429, 0)
    if total_5xx:
        rate5 = total_5xx / total
        level = '高' if (rate5 >= 0.01 or total_5xx >= 5) else '中'
        worst = [r for r in sorted(path_rows, key=lambda r: (-r['e5xx'], -r['count']))
                 if r['e5xx'] > 0][:3]
        detail = '；'.join(
            f'{r["method"]} {r["path"]}（{r["e5xx"]} 次，5xx 率 {r["e5xx_rate"] * 100:.1f}%）'
            for r in worst)
        anomalies.append({
            'level': level,
            'title': f'服务端错误 5xx 共 {total_5xx} 次（占 {rate5 * 100:.1f}%）',
            'detail': detail,
        })
    if total_429:
        worst = [r for r in sorted(path_rows, key=lambda r: -r['e429']) if r['e429'] > 0][:3]
        anomalies.append({
            'level': '中',
            'title': f'触发限流 429 共 {total_429} 次（占 {total_429 / total * 100:.1f}%）',
            'detail': '；'.join(f'{r["method"]} {r["path"]}（{r["e429"]} 次）' for r in worst),
        })
    auth_count = status_counter.get(401, 0) + status_counter.get(403, 0)
    if auth_count and auth_count / total >= 0.02:
        anomalies.append({
            'level': '中' if auth_count / total >= 0.05 else '提示',
            'title': f'鉴权/权限失败 401+403 共 {auth_count} 次（占 {auth_count / total * 100:.1f}%）',
            'detail': '检查登录态过期/刷新逻辑，或角色权限配置与前端菜单是否一致。',
        })
    not_found = status_counter.get(404, 0)
    if not_found:
        top_404 = max(by_status_paths.get(404, {}).items(), key=lambda kv: kv[1], default=None)
        if top_404 and top_404[1] >= max(3, total * 0.01):
            anomalies.append({
                'level': '提示',
                'title': f'404 未找到共 {not_found} 次，集中在 {top_404[0]}（{top_404[1]} 次）',
                'detail': '可能是旧版前端路由、已删除资源或错误拼接的 URL。',
            })
    slow_candidates = [r for r in path_rows
                       if r['p95'] >= 500 and r['count'] >= max(2, int(total * 0.005))]
    if slow_candidates:
        slow_candidates.sort(key=lambda r: (-r['p95'], -r['count']))
        worst = slow_candidates[:3]
        anomalies.append({
            'level': '高' if worst[0]['p95'] >= 1000 else '中',
            'title': f'{len(slow_candidates)} 个接口 P95 ≥ 500ms（最慢 P95 {worst[0]["p95"]:.0f}ms）',
            'detail': '；'.join(
                f'{r["method"]} {r["path"]}（P95 {r["p95"]:.0f}ms，{r["count"]} 次）'
                for r in worst),
        })
    if latency['p50'] > 0 and latency['p99'] / latency['p50'] > 5 and latency['p99'] > 200:
        anomalies.append({
            'level': '中',
            'title': f'长尾明显：P99 是 P50 的 {latency["p99"] / latency["p50"]:.1f} 倍',
            'detail': f'P50 {latency["p50"]:.0f}ms，P99 {latency["p99"]:.0f}ms：'
                      '存在排队、慢查询、锁等待或个别极慢请求。',
        })
    if latency['slow_count'] and latency['slow_share'] >= 0.01:
        slow_worst = sorted([r for r in path_rows if r['slow'] > 0],
                            key=lambda r: (-r['slow'], -r['slow_share']))[:3]
        anomalies.append({
            'level': '中',
            'title': f'慢请求（>{slow_threshold_ms:.0f}ms）{latency["slow_count"]} 个，'
                     f'占 {latency["slow_share"] * 100:.1f}%',
            'detail': '；'.join(f'{r["method"]} {r["path"]}（{r["slow"]} 个）' for r in slow_worst),
        })
    if peak_minute['count'] and span_seconds > 60:
        avg_per_min = total / (span_seconds / 60.0)
        ratio = (peak_minute['count'] / avg_per_min) if avg_per_min > 0 else 0.0
        if ratio >= 3 and peak_minute['count'] >= 5:
            anomalies.append({
                'level': '提示',
                'title': f'流量突发：峰值分钟 {peak_minute["bucket"]} 共 {peak_minute["count"]} 次'
                         f'（约 {peak_minute["qps"]:.1f} QPS）',
                'detail': f'约为平均分钟请求数的 {ratio:.1f} 倍，容量规划要按峰值而非均值。',
            })
    if top_paths and top_paths[0]['share'] >= 0.4:
        anomalies.append({
            'level': '提示',
            'title': f'流量集中：{top_paths[0]["label"]} 占 {top_paths[0]["share"] * 100:.0f}%',
            'detail': '该接口是热点：优先做缓存/索引优化，也是压测与容量探测的重点接口。',
        })
    if not anomalies:
        anomalies.append({
            'level': '提示', 'title': '未发现明显异常',
            'detail': '样本内无 5xx/429，延迟与流量分布未见突出风险。',
        })
    level_order = {'高': 0, '中': 1, '提示': 2}
    anomalies.sort(key=lambda item: level_order.get(item.get('level'), 9))

    suggestions: list[str] = []
    if total_5xx or total_4xx:
        suggestions.append('结合 traceId 查服务端日志，优先定位 5xx/4xx 最集中的接口（见「状态码分布」「错误接口」）。')
    if slow_candidates:
        labels = '、'.join(f'{r["method"]} {r["path"]}' for r in slow_candidates[:3])
        suggestions.append(f'优先优化慢接口：{labels} —— 查慢 SQL/索引、N+1 查询、响应体大小与连接池等待。')
    if peak_minute['count'] and peak_minute['qps'] > 0:
        peak_qps = peak_minute['qps']
        start = max(1, int(round(peak_qps / 2.0))) if peak_qps >= 2 else 1
        target_max = max(10, int(math.ceil(peak_qps * 2)))
        slo_p95 = max(200, int(math.ceil(latency['p95'])) if latency['p95'] > 0 else 500)
        suggestions.append(
            f'按观测峰值（约 {peak_qps:.1f} QPS）做容量探测：建议上限至少覆盖 2× 峰值，可运行 '
            f'`--mode auto --auto-dimension rps --auto-start {start} --auto-max {target_max} '
            f'--slo-p95 {slo_p95}`（阈值可参考日志 P95≈{latency["p95"]:.0f}ms 调整）。')
    suggestions.append(
        f'如需按真实接口占比重放压测流量，可运行 `--learn-logs {days}` 生成流量画像后配合压测。'
        if days else '如需按真实接口占比重放压测流量，可运行 `--learn-logs 7` 生成流量画像后配合压测。')
    if truncated:
        suggestions.append('本次只分析到采样上限：可调大 `--analyze-max-rows` 或缩短 `--analyze-logs` 天数以覆盖完整窗口。')

    return {
        'generated_at': generated_at,
        'days': days,
        'samples': total,
        'scanned': scanned,
        'truncated': bool(truncated),
        'range': {'from': range_from, 'to': range_to, 'span_seconds': round(span_seconds, 1)},
        'overview': {
            'total': total,
            'distinct_users': len(user_ids),
            'anonymous_requests': anonymous,
            'distinct_paths': len(path_rows),
            'distinct_ips': len(ips),
            'qps_avg': round(qps_avg, 2),
            'span_seconds': round(span_seconds, 1),
            'peak_minute': peak_minute,
            'status_groups': status_groups,
            'methods': method_counter,
            'write_count': write_count,
            'write_share': (write_count / total) if total else 0.0,
            'roles': roles_shares,
        },
        'latency': latency,
        'status_codes': status_rows,
        'top_paths': top_paths,
        'slow_paths': slow_paths,
        'error_paths': error_paths,
        'all_paths': sorted(path_rows, key=lambda r: (-r['count'], r['label'])),
        'users': top_users,
        'competitions': top_competitions,
        'browsers': top_browsers,
        'hourly': hourly_rows,
        'anomalies': anomalies,
        'suggestions': suggestions,
    }


def load_analysis_json(path: str) -> dict | None:
    """读取 logs_analysis_*.json 分析报告（供对比与 --from-analysis 复用）。"""
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('analysis'), dict):
        return None
    return data


def find_latest_analysis(report_dir: str):
    """在报告目录里找上一份日志分析 JSON（文件名按时间戳倒序）。"""
    try:
        names = sorted(
            (n for n in os.listdir(report_dir)
             if n.startswith('logs_analysis_') and n.endswith('.json')),
            reverse=True)
    except OSError:
        return None
    for name in names:
        path = os.path.join(report_dir, name)
        data = load_analysis_json(path)
        if data:
            return path, data
    return None


def compare_analysis(analysis: dict, config: dict, baseline: dict,
                     baseline_path: str = '') -> dict:
    """对比两次日志分析：健康指标变化、参数差异、接口 P95/错误变化 Top。"""
    base_analysis = baseline.get('analysis') if isinstance(baseline.get('analysis'), dict) else baseline
    base_cfg = baseline.get('config') or {}
    cur_ov = analysis.get('overview') or {}
    base_ov = base_analysis.get('overview') or {}
    cur_lat = analysis.get('latency') or {}
    base_lat = base_analysis.get('latency') or {}

    def rate(ov: dict, key: str) -> float:
        total = float(ov.get('total') or 0)
        value = float((ov.get('status_groups') or {}).get(key) or 0)
        return (value / total) if total else 0.0

    cur_peak = float((cur_ov.get('peak_minute') or {}).get('qps') or 0)
    base_peak = float((base_ov.get('peak_minute') or {}).get('qps') or 0)
    metric_defs = [
        ('平均 QPS', cur_ov.get('qps_avg', 0), base_ov.get('qps_avg', 0), None, False),
        ('峰值分钟 QPS', cur_peak, base_peak, None, False),
        ('P50 (ms)', cur_lat.get('p50', 0), base_lat.get('p50', 0), False, False),
        ('P95 (ms)', cur_lat.get('p95', 0), base_lat.get('p95', 0), False, False),
        ('P99 (ms)', cur_lat.get('p99', 0), base_lat.get('p99', 0), False, False),
        ('5xx 率', rate(cur_ov, '5xx'), rate(base_ov, '5xx'), False, True),
        ('4xx 率', rate(cur_ov, '4xx'), rate(base_ov, '4xx'), False, True),
        ('慢请求占比', cur_lat.get('slow_share', 0), base_lat.get('slow_share', 0), False, True),
    ]
    metrics = []
    for name, after, before, higher_better, percent in metric_defs:
        item = _metric_delta(before, after, higher_better)
        item.update({'name': name, 'percent': percent, 'key': name})
        metrics.append(item)
    diffs = []
    for key, label in (('days', '分析天数'), ('max_rows', '采样上限'),
                       ('slow_threshold_ms', '慢请求阈值')):
        before = base_cfg.get(key)
        after = (config or {}).get(key)
        if before != after:
            diffs.append(f'{label}：{before} → {after}')

    def collect_paths(data: dict) -> dict:
        collected = {}
        for section in ('top_paths', 'slow_paths', 'error_paths'):
            for row in data.get(section) or []:
                if isinstance(row, dict) and row.get('label'):
                    collected.setdefault(row['label'], row)
        return collected

    base_paths = collect_paths(base_analysis)
    endpoints = []
    for label, row in collect_paths(analysis).items():
        base = base_paths.get(label)
        if not base:
            continue
        before_p95 = float(base.get('p95') or 0)
        after_p95 = float(row.get('p95') or 0)
        before_share = float(base.get('share') or 0)
        after_share = float(row.get('share') or 0)
        endpoints.append({
            'label': label,
            'before_p95': before_p95, 'after_p95': after_p95,
            'p95_delta_pct': ((after_p95 - before_p95) / before_p95 * 100.0)
            if before_p95 > 0 else None,
            'before_share': before_share, 'after_share': after_share,
            'share_delta': after_share - before_share,
            'before_e5xx': int(base.get('e5xx') or 0),
            'after_e5xx': int(row.get('e5xx') or 0),
        })
    endpoints.sort(
        key=lambda e: -(e['p95_delta_pct'] if e['p95_delta_pct'] is not None else -1e9))

    notes = []
    for metric in metrics:
        if metric['state'] != 'worse':
            continue
        if metric['percent']:
            notes.append(
                f'{metric["name"]} 变差（{metric["before"] * 100:.2f}% → '
                f'{metric["after"] * 100:.2f}%）')
        else:
            pct = metric['delta_pct']
            suffix = f'，{pct:+.1f}%' if pct is not None else ''
            notes.append(
                f'{metric["name"]} 变差（{metric["before"]:.1f} → '
                f'{metric["after"]:.1f}{suffix}）')
    if diffs:
        notes.append('与上次分析参数不一致（' + '；'.join(diffs) + '），趋势仅供参考。')
    return {
        'baseline_path': str(baseline_path or ''),
        'baseline_generated_at': base_analysis.get('generated_at') or '',
        'config_diffs': diffs,
        'metrics': metrics,
        'endpoints': endpoints,
        'notes': notes,
    }


def apply_from_analysis(args) -> None:
    """--from-analysis：把日志分析报告里的峰值 QPS / P95 建议填到未显式指定的压测参数上。"""
    path = getattr(args, 'from_analysis', None)
    if not path:
        return
    data = load_analysis_json(path)
    if not data:
        raise SystemExit(f'--from-analysis 报告不可用：{path}（需要 logs_analysis_*.json）')
    analysis = data.get('analysis') or {}
    cfg = data.get('config') or {}
    ov = analysis.get('overview') or {}
    latency = analysis.get('latency') or {}
    peak = ov.get('peak_minute') or {}
    filled = []
    if not getattr(args, 'base_url', None) and cfg.get('base_url'):
        args.base_url = cfg['base_url']
        filled.append('目标网址')
    if not getattr(args, 'username', None) and cfg.get('username'):
        args.username = cfg['username']
        filled.append('账号')
    if getattr(args, 'cid', None) is None and cfg.get('cid') is not None:
        args.cid = int(cfg['cid'])
        filled.append('比赛 ID')
    if args.mode is None:
        args.mode = 'auto'
        filled.append('模式=auto')
    if args.mode == 'auto':
        peak_qps = float(peak.get('qps') or 0)
        if args.auto_dimension is None:
            args.auto_dimension = 'rps'
        if args.auto_start is None:
            args.auto_start = float(max(1, int(round(peak_qps / 2.0))) if peak_qps >= 2 else 1)
            filled.append(f'起始档位={args.auto_start:g}')
        if args.auto_max is None:
            args.auto_max = float(max(10, int(math.ceil(peak_qps * 2))) if peak_qps > 0 else 100)
            filled.append(f'最高档位={args.auto_max:g}')
        if args.slo_p95 is None and float(latency.get('p95') or 0) > 0:
            args.slo_p95 = float(max(200, int(math.ceil(float(latency['p95'])))))
            filled.append(f'P95 阈值={args.slo_p95:g}ms')
    print(f'已从日志分析报告载入建议：{path}')
    print(f'  观测峰值 {float(peak.get("qps") or 0):.1f} QPS / P95 '
          f'{float(latency.get("p95") or 0):.0f}ms；填充：{"、".join(filled) or "无（参数均已显式指定）"}')


def _keep_analysis_row(item: dict) -> bool:
    """分析口径：带浏览器 UA 的真实 API 请求；排除压测流量与日志查询自身。"""
    if not isinstance(item, dict):
        return False
    path = str(item.get('path') or '')
    if not path.startswith('/api/'):
        return False
    if path.startswith('/api/logs/network'):
        return False
    snap = item.get('deviceSnapshot') if isinstance(item.get('deviceSnapshot'), dict) else {}
    if not _is_browser_ua(str(snap.get('ua') or '')):
        return False
    return True


def resolve_analyze_user(client, token: str, value):
    """--analyze-user：纯数字=userId；否则按用户名查 /api/users 精确匹配 id，查不到返回客户端模糊过滤值。"""
    text = (value or '').strip()
    if not text:
        return None, ''
    if text.isdigit():
        return int(text), ''
    try:
        query = urlencode({'q': text, 'page': 1, 'pageSize': 20})
        status, raw = client.request('GET', f'/api/users?{query}', token=token)
        if status == 200:
            data = json.loads(raw.decode('utf-8', errors='replace'))
            for row in data.get('items') or []:
                if str(row.get('username') or '').lower() == text.lower():
                    return int(row.get('id')), ''
    except Exception:
        logger.debug('按用户名解析 userId 失败', exc_info=True)
    return None, text


def compare_analysis_with_loadtest(analysis: dict, loadtest_report: dict) -> dict | None:
    """把日志真实流量/延迟与某次压测报告对照：覆盖偏差、压测偏重、延迟差异。"""
    load_cfg = loadtest_report.get('config') or {}
    load_sum = loadtest_report.get('summary') or {}
    load_endpoints = load_cfg.get('endpoints') or []
    if not load_endpoints:
        return None
    load_rows = {row.get('label'): row for row in (load_sum.get('rows') or [])
                 if isinstance(row, dict)}
    load_total = sum(int(row.get('count') or 0) for row in load_rows.values())
    if load_total <= 0:
        load_total = int(load_sum.get('total') or 0) or 1
    ep_by_pattern = {}
    for endpoint in load_endpoints:
        if not isinstance(endpoint, dict):
            continue
        pattern = normalize_path(endpoint.get('path') or '')
        ep_by_pattern[(str(endpoint.get('method') or 'GET').upper(), pattern)] = endpoint.get('label')
    items = []
    covered_share = 0.0
    for row in analysis.get('all_paths') or []:
        method = str(row.get('method') or 'GET').upper()
        pattern = normalize_path(row.get('path') or '')
        label = ep_by_pattern.get((method, pattern))
        load_row = load_rows.get(label) if label else None
        log_share = float(row.get('share') or 0)
        if label:
            covered_share += log_share
        load_share = ((float(load_row.get('count') or 0) / load_total)
                      if load_row else 0.0)
        items.append({
            'label': label or row.get('label') or pattern,
            'log_label': row.get('label') or pattern,
            'in_loadtest': bool(label),
            'log_share': log_share,
            'load_share': load_share,
            'log_p95': float(row.get('p95') or 0),
            'load_p95': float((load_row or {}).get('p95') or 0),
            'log_count': int(row.get('count') or 0),
            'load_count': int((load_row or {}).get('count') or 0),
        })
    if not items:
        return None
    under = sorted(
        [i for i in items if i['log_share'] >= 0.02 and i['load_share'] < i['log_share'] * 0.5],
        key=lambda i: -(i['log_share'] - i['load_share']))[:5]
    over = sorted(
        [i for i in items if i['load_share'] >= 0.05 and i['log_share'] <= 0.002],
        key=lambda i: -i['load_share'])[:5]
    latency_diff = sorted(
        [i for i in items if i['in_loadtest'] and i['load_p95'] > 0 and i['log_p95'] > 0],
        key=lambda i: -abs(i['load_p95'] - i['log_p95']))[:5]
    covered = sum(1 for i in items if i['in_loadtest'])
    return {
        'config': {'mode': load_cfg.get('mode'), 'started_at': load_cfg.get('started_at'),
                   'base_url': load_cfg.get('base_url')},
        'log_endpoints': len(items),
        'covered_endpoints': covered,
        'uncovered_endpoints': len(items) - covered,
        'log_covered_share': covered_share,
        'loadtest_endpoints': len(load_endpoints),
        'under_covered': under,
        'over_weighted': over,
        'latency_diff': latency_diff,
    }


def fetch_analysis_rows(client: HttpClient, token: str, days: int, max_rows: int,
                        reporter, stop_event=None, filters: dict | None = None,
                        uniform: bool = True) -> tuple[list[dict], dict]:
    """分页拉取网络日志（排除压测 UA）；默认按时间分片均匀抽样，避免只取到最近一段。"""
    filters = filters or {}
    max_rows = max(1, int(max_rows))
    now_utc = datetime.now(timezone.utc)
    from_dt = filters.get('from') or (now_utc - timedelta(days=max(1, int(days))))
    to_dt = filters.get('to') or now_utc
    if from_dt.tzinfo is None:
        from_dt = from_dt.replace(tzinfo=timezone.utc)
    if to_dt.tzinfo is None:
        to_dt = to_dt.replace(tzinfo=timezone.utc)
    base_extra = {}
    if filters.get('comp_id'):
        base_extra['competitionId'] = filters['comp_id']
    if filters.get('path'):
        base_extra['path'] = filters['path']
    if filters.get('user_id'):
        base_extra['userId'] = filters['user_id']
    username_filter = str(filters.get('username') or '').lower()
    window_seconds = max(1.0, (to_dt - from_dt).total_seconds())
    slices = []
    if uniform and window_seconds > 3600:
        count = min(24, max(2, int(math.ceil(window_seconds / 6.0 / 3600.0))))
        step = window_seconds / count
        per_quota = max(1, int(math.ceil(max_rows / count)))
        for i in range(count):
            s_from = from_dt + timedelta(seconds=i * step)
            s_to = (to_dt if i == count - 1
                    else from_dt + timedelta(seconds=(i + 1) * step - 0.001))
            slices.append((s_from, s_to, per_quota))
    else:
        slices.append((from_dt, to_dt, max_rows))
    rows: list[dict] = []
    scanned = 0
    total_reported = 0
    for slice_index, (s_from, s_to, quota) in enumerate(slices, start=1):
        if len(rows) >= max_rows:
            break
        if stop_event is not None and stop_event.is_set():
            raise SystemExit('已取消分析')
        offset = 0
        kept_in_slice = 0
        while kept_in_slice < quota and len(rows) < max_rows:
            if stop_event is not None and stop_event.is_set():
                raise SystemExit('已取消分析')
            params = {
                'limit': 200, 'offset': offset,
                'from': s_from.astimezone(timezone.utc).isoformat(),
                'to': s_to.astimezone(timezone.utc).isoformat(),
                'hasUa': 1, 'excludeUa': LOADTEST_UA_TAG,
            }
            params.update(base_extra)
            status, raw = client.request(
                'GET', f'/api/logs/network?{urlencode(params)}', token=token)
            if status != 200:
                raise SystemExit(f'网络日志读取失败（HTTP {status}）：{raw[:200]!r}')
            try:
                data = json.loads(raw.decode('utf-8', errors='replace'))
            except ValueError:
                raise SystemExit('网络日志响应不是合法 JSON')
            items = data.get('items') if isinstance(data, dict) else None
            if not items:
                break
            if offset == 0:
                try:
                    total_reported += int(data.get('total') or 0)
                except (TypeError, ValueError):
                    pass
            for item in items:
                scanned += 1
                if not _keep_analysis_row(item):
                    continue
                if username_filter:
                    if username_filter not in str(item.get('username') or '').lower():
                        continue
                rows.append(item)
                kept_in_slice += 1
                if kept_in_slice >= quota or len(rows) >= max_rows:
                    break
            offset += len(items)
            try:
                slice_total = int(data.get('total') or 0)
            except (TypeError, ValueError):
                slice_total = 0
            if slice_total and offset >= slice_total:
                break
            if kept_in_slice >= quota or offset >= max(200, quota * 4):
                break
        reporter.progress(min(slice_index, len(slices)), max(1, len(slices)),
                          f'分片 {slice_index}/{len(slices)}  已保留 {len(rows)} 条', label='分析日志')
    truncated = len(rows) >= max_rows
    reporter.finish_progress(f'日志采样：{len(rows)} 条')
    return rows, {
        'scanned': scanned, 'total_reported': total_reported, 'truncated': truncated,
        'slices': len(slices), 'uniform': bool(uniform),
        'from': from_dt.astimezone().isoformat(timespec='seconds'),
        'to': to_dt.astimezone().isoformat(timespec='seconds'),
    }


def render_hourly_svg(hourly: list[dict], width: int = 960, height: int = 250) -> str:
    if not hourly:
        return '<div class="chart-empty">没有时段数据</div>'
    left, right, top, bottom = 54, 18, 36, 30
    plot_w = width - left - right
    plot_h = height - top - bottom
    max_count = max((float(h.get('count', 0) or 0) for h in hourly), default=0.0) or 1.0
    ticks_y, y_top = _nice_ticks(max_count * 1.05, 4)
    step_y = (ticks_y[1] - ticks_y[0]) if len(ticks_y) > 1 else y_top
    n = len(hourly)
    slot = plot_w / n
    bar_w = min(max(2.0, slot - max(2.0, slot * 0.18)), 64.0)
    parts = [
        f'<svg viewBox="0 0 {width} {height}" class="chart-svg" role="img" '
        'aria-label="每小时请求数" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="18" font-size="12" font-weight="600" fill="#1f2937">'
        '每小时请求数</text>',
        f'<rect x="{width - right - 164}" y="10" width="10" height="10" rx="2" fill="#3b82f6"/>',
        f'<text x="{width - right - 150}" y="19" font-size="11" fill="#64748b">请求数</text>',
        f'<rect x="{width - right - 84}" y="10" width="10" height="10" rx="2" fill="#ef4444"/>',
        f'<text x="{width - right - 70}" y="19" font-size="11" fill="#64748b">5xx</text>',
    ]
    for tick in ticks_y:
        y = top + plot_h * (1 - tick / y_top)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            'stroke="#eef2f7" stroke-width="1"/>')
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" font-size="11" fill="#94a3b8" '
            f'text-anchor="end">{_fmt_tick(tick, step_y)}</text>')
    y_base = top + plot_h
    for index, item in enumerate(hourly):
        count = float(item.get('count', 0) or 0)
        e5xx = float(item.get('e5xx', 0) or 0)
        x0 = left + index * slot + max(0.0, (slot - bar_w) / 2)
        total_h = plot_h * min(1.0, count / y_top)
        red_h = plot_h * min(1.0, e5xx / y_top) if e5xx else 0.0
        label = html_lib.escape(str(item.get('label') or item.get('hour') or ''))
        if total_h > 0:
            parts.append(
                f'<rect x="{x0:.1f}" y="{y_base - total_h:.1f}" width="{bar_w:.1f}" '
                f'height="{total_h:.1f}" rx="1.5" fill="#3b82f6" fill-opacity="0.82">'
                f'<title>{label}: {int(count)} 次，5xx {int(e5xx)}</title></rect>')
        if red_h > 0:
            parts.append(
                f'<rect x="{x0:.1f}" y="{y_base - total_h:.1f}" width="{bar_w:.1f}" '
                f'height="{red_h:.1f}" rx="1.5" fill="#ef4444" fill-opacity="0.9"/>')
    parts.append(
        f'<line x1="{left}" y1="{y_base:.1f}" x2="{left + plot_w}" y2="{y_base:.1f}" '
        'stroke="#cbd5e1" stroke-width="1"/>')
    tick_count = min(6, n)
    indices = []
    for k in range(tick_count):
        idx = 0 if tick_count == 1 else round(k * (n - 1) / (tick_count - 1))
        if idx not in indices:
            indices.append(idx)
    for idx in indices:
        x = left + idx * slot + slot / 2
        label = html_lib.escape(str(hourly[idx].get('label_short')
                                    or hourly[idx].get('label') or ''))
        parts.append(
            f'<text x="{x:.1f}" y="{height - 8}" font-size="10.5" fill="#64748b" '
            f'text-anchor="middle">{label}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def render_analysis_markdown(analysis: dict, config: dict, compare: dict | None = None) -> str:
    ov = analysis.get('overview') or {}
    lat = analysis.get('latency') or {}
    rg = analysis.get('range') or {}
    status_groups = ov.get('status_groups') or {}
    peak = ov.get('peak_minute') or {}
    lines = [
        '# 网络日志分析报告', '',
        f'- 目标地址：`{config.get("base_url")}`',
        f'- 登录账号：`{config.get("username")}`（{config.get("role") or "已登录"}）',
        f'- 分析范围：近 {analysis.get("days")} 天（实际数据时间：{rg.get("from") or "—"} ~ '
        f'{rg.get("to") or "—"}）',
        (f'- 样本：{analysis.get("samples", 0)} 条（扫描 {analysis.get("scanned", 0)} 条'
         + ('，已受采样上限截断' if analysis.get('truncated') else '') + '）'),
        '- 统计口径：带浏览器 UA 的 API 请求（已排除压测流量 BCM-LoadTest 与日志查询自身）',
        f'- 生成时间：{analysis.get("generated_at")}', '',
        '## 关键发现', '',
    ]
    filter_parts = []
    if config.get('filter_cid'):
        filter_parts.append(f'仅比赛 #{config["filter_cid"]}')
    if config.get('analyze_path'):
        filter_parts.append(f'接口包含 {config["analyze_path"]}')
    if config.get('analyze_user'):
        filter_parts.append(f'用户 {config["analyze_user"]}')
    if filter_parts:
        lines.insert(7, '- 过滤条件：' + '；'.join(filter_parts))
    for item in analysis.get('anomalies') or []:
        lines.append(f'- **[{item.get("level", "提示")}] {item.get("title", "")}**：'
                     f'{item.get("detail", "")}')
    lines += ['', '## 概览', '', '| 指标 | 数值 |', '| --- | --- |',
              f'| 总请求数 | {ov.get("total", 0)} |',
              f'| 平均 QPS | {ov.get("qps_avg", 0):.2f} |',
              f'| 峰值分钟 | {peak.get("count", 0)} 次 / 约 {peak.get("qps", 0):.1f} QPS'
              f'（{peak.get("bucket") or "—"}） |',
              f'| 独立用户 / 匿名请求 | {ov.get("distinct_users", 0)} / '
              f'{ov.get("anonymous_requests", 0)} |',
              f'| 独立接口 / IP | {ov.get("distinct_paths", 0)} / {ov.get("distinct_ips", 0)} |',
              f'| 写请求占比 | {ov.get("write_share", 0) * 100:.1f}%'
              f'（{ov.get("write_count", 0)} 次） |',
              f'| 状态分布 | 2xx {status_groups.get("2xx", 0)} / 3xx {status_groups.get("3xx", 0)}'
              f' / 4xx {status_groups.get("4xx", 0)} / 5xx {status_groups.get("5xx", 0)} |',
              f'| 延迟 | P50 {lat.get("p50", 0):.0f}ms / P95 {lat.get("p95", 0):.0f}ms / '
              f'P99 {lat.get("p99", 0):.0f}ms / Max {lat.get("max", 0):.0f}ms |',
              f'| 慢请求（>{lat.get("slow_threshold_ms", 1000):.0f}ms） | '
              f'{lat.get("slow_count", 0)} 个（{lat.get("slow_share", 0) * 100:.1f}%） |']
    roles = ov.get('roles') or {}
    if roles:
        lines.append(f'| 角色占比 | {roles_text(roles)} |')
    if analysis.get('competitions'):
        lines.append('| 比赛分布 | ' + '、'.join(
            f'#{c["competitionId"]} {c["count"]} 次' for c in analysis['competitions']) + ' |')
    if analysis.get('browsers'):
        lines.append('| 浏览器分布 | ' + '、'.join(
            f'{b["browser"]} {b["share"] * 100:.0f}%' for b in analysis['browsers']) + ' |')

    profile_info = analysis.get('profile') or {}
    if profile_info.get('path'):
        lines += ['', f'- 已生成流量画像：`{profile_info["path"]}`（{profile_info.get("samples", 0)} 条 '
                      f'2xx GET，{profile_info.get("endpoints", 0)} 个接口）；'
                      '下次压测可直接加 `--profile 该文件` 按真实接口占比发压。']

    lines += ['', '## 慢接口 Top 10（按 P95 降序）', '']
    slow_paths = analysis.get('slow_paths') or []
    if slow_paths:
        lines += ['| 方法 | 接口 | 请求数 | P50 | P95 | P99 | Max | 慢请求 | 5xx |',
                  '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
        for r in slow_paths:
            lines.append(
                f'| {r["method"]} | `{r["path"]}` | {r["count"]} | {r["p50"]:.1f} | '
                f'{r["p95"]:.1f} | {r["p99"]:.1f} | {r["max"]:.1f} | {r["slow"]} | {r["e5xx"]} |')
    else:
        lines.append('（没有带耗时的样本）')

    lines += ['', '## 热点接口 Top 15（按请求数降序）', '',
              '| 方法 | 接口 | 请求数 | 占比 | P95 | 平均 | 5xx | 慢请求 |',
              '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for r in analysis.get('top_paths') or []:
        lines.append(
            f'| {r["method"]} | `{r["path"]}` | {r["count"]} | {r["share"] * 100:.1f}% | '
            f'{r["p95"]:.1f} | {r["avg"]:.1f} | {r["e5xx"]} | {r["slow"]} |')

    lines += ['', '## 状态码分布', '', '| 状态码 | 次数 | 占比 | 典型接口 |',
              '| ---: | ---: | ---: | --- |']
    for row in analysis.get('status_codes') or []:
        tops = '、'.join(f'{p["label"]}×{p["count"]}'
                        for p in row.get('top_paths') or [])
        lines.append(f'| {row["code"]} | {row["count"]} | {row["share"] * 100:.1f}% | {tops} |')

    lines += ['', '## 错误接口', '']
    error_paths = analysis.get('error_paths') or []
    if error_paths:
        lines += ['| 方法 | 接口 | 请求数 | 4xx | 5xx | 429 | 5xx 率 |',
                  '| --- | --- | ---: | ---: | ---: | ---: | ---: |']
        for r in error_paths:
            lines.append(
                f'| {r["method"]} | `{r["path"]}` | {r["count"]} | {r["e4xx"]} | '
                f'{r["e5xx"]} | {r["e429"]} | {r["e5xx_rate"] * 100:.1f}% |')
    else:
        lines.append('样本内没有 4xx/5xx 错误请求。')

    hourly = [h for h in (analysis.get('hourly') or []) if h.get('count')]
    lines += ['', '## 高峰时段', '']
    if hourly:
        top_hours = sorted(hourly, key=lambda h: -h['count'])[:8]
        lines += ['| 时段 | 请求数 | 4xx | 5xx | P95 |', '| --- | ---: | ---: | ---: | ---: |']
        for h in top_hours:
            lines.append(f'| {h.get("label") or h.get("hour")} | {h["count"]} | '
                         f'{h["e4xx"]} | {h["e5xx"]} | {h["p95"]:.0f} |')
    else:
        lines.append('（没有可用的时间字段）')

    users = analysis.get('users') or []
    if users:
        lines += ['', '## 活跃用户 Top 5', '', '| 用户 | 请求数 | 占比 | 5xx |',
                  '| --- | ---: | ---: | ---: |']
        for user in users:
            lines.append(f'| {user["username"]} | {user["count"]} | '
                         f'{user["share"] * 100:.1f}% | {user["e5xx"]} |')

    if compare:
        lines += ['', '## 与上次对比', '',
                  f'- 基线：`{compare.get("baseline_path") or "?"}`'
                  f'（{compare.get("baseline_generated_at") or "时间未知"}）']
        diffs = compare.get('config_diffs') or []
        lines.append('- 参数差异：' + ('；'.join(diffs) if diffs else '无'))
        lines += ['', '| 指标 | 上次 | 本次 | 变化 |', '| --- | ---: | ---: | ---: |']
        for metric in compare.get('metrics') or []:
            if metric['percent']:
                before = f'{metric["before"] * 100:.2f}%'
                after = f'{metric["after"] * 100:.2f}%'
                delta = f'{metric["delta"] * 100:+.2f}pp'
            else:
                before = f'{metric["before"]:.1f}'
                after = f'{metric["after"]:.1f}'
                delta = (f'{metric["delta_pct"]:+.1f}%'
                         if metric['delta_pct'] is not None else '—')
            tag = {'better': '改善', 'worse': '变差'}.get(metric['state'], '')
            lines.append(f'| {metric["name"]} | {before} | {after} | {delta} {tag} |')
        changed = [e for e in compare.get('endpoints') or []
                   if e.get('p95_delta_pct') is not None]
        if changed:
            lines += ['', '接口 P95 变化（Top 5）：', '',
                      '| 接口 | 上次 P95 | 本次 P95 | 变化 | 占比变化 |',
                      '| --- | ---: | ---: | ---: | ---: |']
            for item in changed[:5]:
                lines.append(
                    f'| {item["label"]} | {item["before_p95"]:.1f} | '
                    f'{item["after_p95"]:.1f} | {item["p95_delta_pct"]:+.1f}% | '
                    f'{item["share_delta"] * 100:+.1f}pp |')
        for note in compare.get('notes') or []:
            lines.append(f'- {note}')

    ltc = analysis.get('loadtest_compare')
    if ltc:
        lines += ['', '## 与压测结果对照', '',
                  f'- 对照压测：`{ltc["config"].get("mode")}` @ '
                  f'{ltc["config"].get("started_at") or "?"}；日志 {ltc["log_endpoints"]} 个接口中'
                  f'压测覆盖 {ltc["covered_endpoints"]} 个（覆盖日志流量 '
                  f'{ltc["log_covered_share"] * 100:.1f}%）']
        under = ltc.get('under_covered') or []
        if under:
            lines += ['', '真实流量高但压测覆盖不足：', '',
                      '| 接口 | 日志占比 | 压测占比 | 日志 P95 |', '| --- | ---: | ---: | ---: |']
            for it in under:
                lines.append(f'| {it["label"]} | {it["log_share"] * 100:.1f}% | '
                             f'{it["load_share"] * 100:.1f}% | {it["log_p95"]:.0f}ms |')
        over = ltc.get('over_weighted') or []
        if over:
            lines += ['', '压测偏重但真实几乎无流量：', '',
                      '| 接口 | 压测占比 | 日志占比 |', '| --- | ---: | ---: |']
            for it in over:
                lines.append(f'| {it["label"]} | {it["load_share"] * 100:.1f}% | '
                             f'{it["log_share"] * 100:.2f}% |')
        diff = ltc.get('latency_diff') or []
        if diff:
            lines += ['', '延迟差异较大（日志 P95 vs 压测 P95）：', '',
                      '| 接口 | 日志 P95 | 压测 P95 |', '| --- | ---: | ---: |']
            for it in diff:
                lines.append(f'| {it["label"]} | {it["log_p95"]:.0f}ms | '
                             f'{it["load_p95"]:.0f}ms |')
    lines += ['', '## 建议', '']
    lines += [f'- {s}' for s in (analysis.get('suggestions') or [])]
    lines += ['', f'> 说明：分析口径为带浏览器 UA 的 API 请求（采样 {analysis.get("samples", 0)} 条）；'
              '如需完整覆盖可增大 --analyze-max-rows 或缩短 --analyze-logs 天数。', '']
    return '\n'.join(lines)


def render_analysis_html(analysis: dict, config: dict, compare: dict | None = None) -> str:
    ov = analysis.get('overview') or {}
    lat = analysis.get('latency') or {}
    rg = analysis.get('range') or {}
    esc = html_lib.escape
    status_groups = ov.get('status_groups') or {}
    peak = ov.get('peak_minute') or {}

    def table(headers, rows):
        head = ''.join(f'<th>{esc(str(h))}</th>' for h in headers)
        body = ''.join(
            '<tr>' + ''.join(f'<td>{esc(str(cell))}</td>' for cell in row) + '</tr>'
            for row in rows)
        return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead>' \
               f'<tbody>{body}</tbody></table></div>'

    params = [
        ('目标地址', config.get('base_url') or ''),
        ('登录账号', f'{config.get("username") or ""}（{config.get("role") or "已登录"}）'),
        ('分析范围', f'近 {analysis.get("days")} 天（{rg.get("from") or "—"} ~ {rg.get("to") or "—"}）'),
        ('样本', f'{analysis.get("samples", 0)} 条（扫描 {analysis.get("scanned", 0)} 条'
                 + ('，已受采样上限截断' if analysis.get('truncated') else '') + '）'),
        ('生成时间', analysis.get('generated_at') or ''),
    ]
    filter_parts = []
    if config.get('filter_cid'):
        filter_parts.append(f'仅比赛 #{config["filter_cid"]}')
    if config.get('analyze_path'):
        filter_parts.append(f'接口包含 {config["analyze_path"]}')
    if config.get('analyze_user'):
        filter_parts.append(f'用户 {config["analyze_user"]}')
    if filter_parts:
        params.append(('过滤条件', '；'.join(filter_parts)))
    params_html = ''.join(
        f'<div><span class="k">{esc(str(k))}</span><span class="v">{esc(str(v))}</span></div>'
        for k, v in params)

    badge_class = {'高': 'high', '中': 'mid', '提示': 'info'}
    findings = ''.join(
        f'<li class="{badge_class.get(item.get("level"), "info")}">'
        f'<span class="badge {badge_class.get(item.get("level"), "info")}">'
        f'{esc(str(item.get("level", "提示")))}</span>'
        f'<b>{esc(str(item.get("title", "")))}</b><br>'
        f'<span class="muted">{esc(str(item.get("detail", "")))}</span></li>'
        for item in analysis.get('anomalies') or [])

    slow_share_cls = 'bad' if lat.get('slow_share', 0) >= 0.05 else (
        'warn' if lat.get('slow_share', 0) >= 0.01 else 'good')
    p95_cls = 'bad' if lat.get('p95', 0) > 500 else ('warn' if lat.get('p95', 0) > 200 else 'good')
    err_cls = 'bad' if status_groups.get('5xx', 0) > 0 else 'good'
    kpi_html = (
        '<div class="kpi-grid">'
        f'<div class="kpi"><div class="label">总请求数</div>'
        f'<div class="value">{ov.get("total", 0)}</div>'
        f'<div class="sub">独立用户 {ov.get("distinct_users", 0)}</div></div>'
        f'<div class="kpi"><div class="label">平均 QPS</div>'
        f'<div class="value">{ov.get("qps_avg", 0):.2f}</div>'
        f'<div class="sub">峰值分钟 {peak.get("qps", 0):.1f} QPS</div></div>'
        f'<div class="kpi"><div class="label">P95</div>'
        f'<div class="value">{_fmt_ms(lat.get("p95", 0))}</div>'
        f'<div class="sub">P50 {_fmt_ms(lat.get("p50", 0))} / P99 {_fmt_ms(lat.get("p99", 0))}</div></div>'
        f'<div class="kpi {err_cls}"><div class="label">5xx 错误</div>'
        f'<div class="value">{status_groups.get("5xx", 0)}</div>'
        f'<div class="sub">4xx {status_groups.get("4xx", 0)}</div></div>'
        f'<div class="kpi {slow_share_cls}"><div class="label">慢请求占比</div>'
        f'<div class="value">{lat.get("slow_share", 0) * 100:.1f}%</div>'
        f'<div class="sub">阈值 {lat.get("slow_threshold_ms", 1000):.0f} ms</div></div>'
        f'<div class="kpi"><div class="label">独立接口</div>'
        f'<div class="value">{ov.get("distinct_paths", 0)}</div>'
        f'<div class="sub">写请求占比 {ov.get("write_share", 0) * 100:.1f}%</div></div>'
        '</div>')

    overview_rows = [
        ['总请求数', str(ov.get('total', 0))],
        ['平均 QPS', f'{ov.get("qps_avg", 0):.2f}'],
        ['峰值分钟', f'{peak.get("count", 0)} 次 / 约 {peak.get("qps", 0):.1f} QPS'
                     f'（{peak.get("bucket") or "—"}）'],
        ['独立用户 / 匿名请求', f'{ov.get("distinct_users", 0)} / {ov.get("anonymous_requests", 0)}'],
        ['独立接口 / IP', f'{ov.get("distinct_paths", 0)} / {ov.get("distinct_ips", 0)}'],
        ['写请求占比', f'{ov.get("write_share", 0) * 100:.1f}%（{ov.get("write_count", 0)} 次）'],
        ['状态分布', f'2xx {status_groups.get("2xx", 0)} / 3xx {status_groups.get("3xx", 0)} / '
                     f'4xx {status_groups.get("4xx", 0)} / 5xx {status_groups.get("5xx", 0)}'],
        ['延迟', f'P50 {lat.get("p50", 0):.0f}ms / P95 {lat.get("p95", 0):.0f}ms / '
                 f'P99 {lat.get("p99", 0):.0f}ms / Max {lat.get("max", 0):.0f}ms'],
        [f'慢请求（>{lat.get("slow_threshold_ms", 1000):.0f}ms）',
         f'{lat.get("slow_count", 0)} 个（{lat.get("slow_share", 0) * 100:.1f}%）'],
    ]
    roles = ov.get('roles') or {}
    if roles:
        overview_rows.append(['角色占比', roles_text(roles)])
    if analysis.get('competitions'):
        overview_rows.append(['比赛分布', '、'.join(
            f'#{c["competitionId"]} {c["count"]} 次' for c in analysis['competitions'])])
    if analysis.get('browsers'):
        overview_rows.append(['浏览器分布', '、'.join(
            f'{b["browser"]} {b["share"] * 100:.0f}%' for b in analysis['browsers'])])
    profile_info = analysis.get('profile') or {}
    profile_html = ''
    if profile_info.get('path'):
        profile_html = (
            f'<p class="muted">已生成流量画像：{esc(str(profile_info["path"]))}'
            f'（{profile_info.get("samples", 0)} 条 2xx GET，'
            f'{profile_info.get("endpoints", 0)} 个接口），压测时可加 --profile 复用。</p>')

    sections = [
        '<section class="card"><h2>关键发现</h2>'
        f'<ul class="findings">{findings}</ul></section>',
        '<section class="card"><h2>每小时请求分布</h2>'
        f'<div class="chart-card">{render_hourly_svg(analysis.get("hourly") or [])}</div>'
        '</section>',
        '<section class="card"><h2>概览</h2>' + kpi_html
        + table(['指标', '数值'], overview_rows) + profile_html + '</section>',
    ]
    slow_paths = analysis.get('slow_paths') or []
    if slow_paths:
        sections.append('<section class="card"><h2>慢接口 Top 10（按 P95 降序）</h2>' + table(
            ['方法', '接口', '请求数', 'P50', 'P95', 'P99', 'Max', '慢请求', '5xx'],
            [[r['method'], r['path'], r['count'], f'{r["p50"]:.1f}', f'{r["p95"]:.1f}',
              f'{r["p99"]:.1f}', f'{r["max"]:.1f}', r['slow'], r['e5xx']]
             for r in slow_paths]) + '</section>')
    else:
        sections.append('<section class="card"><h2>慢接口 Top 10</h2>'
                        '<p class="muted">没有带耗时的样本</p></section>')
    sections.append('<section class="card"><h2>热点接口 Top 15（按请求数降序）</h2>' + table(
        ['方法', '接口', '请求数', '占比', 'P95', '平均', '5xx', '慢请求'],
        [[r['method'], r['path'], r['count'], f'{r["share"] * 100:.1f}%',
          f'{r["p95"]:.1f}', f'{r["avg"]:.1f}', r['e5xx'], r['slow']]
         for r in analysis.get('top_paths') or []]) + '</section>')
    sections.append('<section class="card"><h2>状态码分布</h2>' + table(
        ['状态码', '次数', '占比', '典型接口'],
        [[row['code'], row['count'], f'{row["share"] * 100:.1f}%',
          '、'.join(f'{p["label"]}×{p["count"]}' for p in row.get('top_paths') or [])]
         for row in analysis.get('status_codes') or []]) + '</section>')
    error_paths = analysis.get('error_paths') or []
    if error_paths:
        sections.append('<section class="card"><h2>错误接口</h2>' + table(
            ['方法', '接口', '请求数', '4xx', '5xx', '429', '5xx 率'],
            [[r['method'], r['path'], r['count'], r['e4xx'], r['e5xx'], r['e429'],
              f'{r["e5xx_rate"] * 100:.1f}%'] for r in error_paths]) + '</section>')
    else:
        sections.append('<section class="card"><h2>错误接口</h2>'
                        '<p class="muted">样本内没有 4xx/5xx 错误请求。</p></section>')
    hourly = [h for h in (analysis.get('hourly') or []) if h.get('count')]
    if hourly:
        top_hours = sorted(hourly, key=lambda h: -h['count'])[:8]
        sections.append('<section class="card"><h2>高峰时段</h2>' + table(
            ['时段', '请求数', '4xx', '5xx', 'P95'],
            [[h.get('label') or h.get('hour'), h['count'], h['e4xx'], h['e5xx'],
              f'{h["p95"]:.0f}'] for h in top_hours]) + '</section>')
    users = analysis.get('users') or []
    if users:
        sections.append('<section class="card"><h2>活跃用户 Top 5</h2>' + table(
            ['用户', '请求数', '占比', '5xx'],
            [[u['username'], u['count'], f'{u["share"] * 100:.1f}%', u['e5xx']]
             for u in users]) + '</section>')

    ltc = analysis.get('loadtest_compare')
    if ltc:
        lt_parts = ['<section class="card"><h2>与压测结果对照</h2>',
                    f'<p class="muted">对照压测：{esc(str(ltc["config"].get("mode")))} @ '
                    f'{esc(str(ltc["config"].get("started_at") or "?"))}；日志 '
                    f'{ltc["log_endpoints"]} 个接口中压测覆盖 {ltc["covered_endpoints"]} 个'
                    f'（覆盖日志流量 {ltc["log_covered_share"] * 100:.1f}%）</p>']
        if ltc.get('under_covered'):
            lt_parts.append('<h3>真实流量高但压测覆盖不足</h3>' + table(
                ['接口', '日志占比', '压测占比', '日志 P95'],
                [[it['label'], f'{it["log_share"] * 100:.1f}%', f'{it["load_share"] * 100:.1f}%',
                  f'{it["log_p95"]:.0f}ms'] for it in ltc['under_covered']]))
        if ltc.get('over_weighted'):
            lt_parts.append('<h3>压测偏重但真实几乎无流量</h3>' + table(
                ['接口', '压测占比', '日志占比'],
                [[it['label'], f'{it["load_share"] * 100:.1f}%', f'{it["log_share"] * 100:.2f}%']
                 for it in ltc['over_weighted']]))
        if ltc.get('latency_diff'):
            lt_parts.append('<h3>延迟差异较大（日志 P95 vs 压测 P95）</h3>' + table(
                ['接口', '日志 P95', '压测 P95'],
                [[it['label'], f'{it["log_p95"]:.0f}ms', f'{it["load_p95"]:.0f}ms']
                 for it in ltc['latency_diff']]))
        lt_parts.append('</section>')
        sections.append(''.join(lt_parts))
    if compare:
        compare_parts = ['<section class="card"><h2>与上次对比</h2>']
        compare_parts.append(
            f'<p class="muted">基线：{esc(str(compare.get("baseline_path") or "?"))}'
            f'（{esc(str(compare.get("baseline_generated_at") or "时间未知"))}）<br>'
            f'参数差异：{esc("；".join(compare.get("config_diffs") or []) or "无")}</p>')
        compare_metric_rows = []
        for metric in compare.get('metrics') or []:
            if metric['percent']:
                before = f'{metric["before"] * 100:.2f}%'
                after = f'{metric["after"] * 100:.2f}%'
                delta = f'{metric["delta"] * 100:+.2f}pp'
            else:
                before = f'{metric["before"]:.1f}'
                after = f'{metric["after"]:.1f}'
                delta = (f'{metric["delta_pct"]:+.1f}%'
                         if metric['delta_pct'] is not None else '—')
            tag = {'better': ' 改善', 'worse': ' 变差'}.get(metric['state'], '')
            compare_metric_rows.append([metric['name'], before, after, delta + tag])
        compare_parts.append(table(['指标', '上次', '本次', '变化'], compare_metric_rows))
        changed = [e for e in compare.get('endpoints') or []
                   if e.get('p95_delta_pct') is not None]
        if changed:
            compare_parts.append('<h3>接口 P95 变化（Top 5）</h3>' + table(
                ['接口', '上次 P95', '本次 P95', '变化', '占比变化'],
                [[e['label'], f'{e["before_p95"]:.1f}', f'{e["after_p95"]:.1f}',
                  f'{e["p95_delta_pct"]:+.1f}%', f'{e["share_delta"] * 100:+.1f}pp']
                 for e in changed[:5]]))
        compare_notes = compare.get('notes') or []
        if compare_notes:
            compare_parts.append('<ul>'
                                 + ''.join(f'<li>{esc(str(n))}</li>' for n in compare_notes)
                                 + '</ul>')
        compare_parts.append('</section>')
        sections.append(''.join(compare_parts))

    sections.append('<section class="card"><h2>建议</h2><ul>'
                    + ''.join(f'<li>{esc(str(s))}</li>' for s in analysis.get('suggestions') or [])
                    + '</ul></section>')

    hero = (
        '<header class="hero"><div><h1>网络日志分析报告</h1>'
        f'<p class="sub">近 {analysis.get("days")} 天 · 样本 {analysis.get("samples", 0)} 条'
        f' · {esc(str(rg.get("from") or "—"))} ~ {esc(str(rg.get("to") or "—"))}</p></div>'
        '<span class="pill">bcm-log-analyzer</span></header>')
    params_section = ('<section class="card"><h2>基本信息</h2>'
                      f'<div class="params">{params_html}</div></section>')
    footer = ('<p class="footer">统计口径：带浏览器 UA 的 API 请求（已排除压测流量 BCM-LoadTest '
              '与日志查询自身）· 生成时间：'
              f'{esc(datetime.now().astimezone().isoformat(timespec="seconds"))}'
              f' · bcm-loadtest v{esc(VERSION)}</p>')
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<title>网络日志分析报告</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<style>{REPORT_CSS}</style></head><body><div class="wrap">'
        + hero + params_section + ''.join(sections) + footer +
        '</div></body></html>')


def write_analysis_reports(analysis: dict, config: dict, report_dir: str,
                           make_html: bool = True, compare: dict | None = None,
                           stamp: str | None = None, anonymize: bool = False) -> dict:
    if anonymize:
        analysis = copy.deepcopy(analysis)
        for index, user in enumerate(analysis.get('users') or []):
            user['username'] = f'用户{index + 1}'
            user['userId'] = None
        config = dict(config)
        config['username'] = '***'
    report_dir = resolve_report_dir(report_dir)
    stamp = stamp or datetime.now().strftime('%Y%m%d_%H%M%S')
    md_path = os.path.join(report_dir, f'logs_analysis_{stamp}.md')
    json_path = os.path.join(report_dir, f'logs_analysis_{stamp}.json')
    with open(md_path, 'w', encoding='utf-8') as fh:
        fh.write(render_analysis_markdown(analysis, config, compare))
    with open(json_path, 'w', encoding='utf-8') as fh:
        json.dump({'version': 1, 'tool': 'bcm-log-analyzer', 'config': config,
                   'analysis': analysis, 'compare': compare}, fh, ensure_ascii=False)
    html_path = None
    if make_html:
        html_path = os.path.join(report_dir, f'logs_analysis_{stamp}.html')
        with open(html_path, 'w', encoding='utf-8') as fh:
            fh.write(render_analysis_html(analysis, config, compare))
    return {'markdown': md_path, 'html': html_path, 'json': json_path, 'dir': report_dir,
            'stamp': stamp}


def _print_analysis_summary(reporter, analysis: dict, paths: dict,
                            compare: dict | None = None) -> None:
    ov = analysis.get('overview') or {}
    lat = analysis.get('latency') or {}
    rg = analysis.get('range') or {}
    peak = ov.get('peak_minute') or {}
    groups = ov.get('status_groups') or {}
    reporter.log(f'\n=== 网络日志分析（近 {analysis.get("days")} 天）===')
    reporter.log(
        f'样本 {analysis.get("samples", 0)} 条（扫描 {analysis.get("scanned", 0)} 条'
        + ('，已达采样上限' if analysis.get('truncated') else '') + '）')
    reporter.log(f'时间范围：{rg.get("from") or "—"} ~ {rg.get("to") or "—"}')
    reporter.log(
        f'总请求 {ov.get("total", 0)}　平均 QPS {ov.get("qps_avg", 0):.2f}　'
        f'峰值分钟 {peak.get("count", 0)} 次（约 {peak.get("qps", 0):.1f} QPS）')
    reporter.log(
        f'状态：2xx {groups.get("2xx", 0)}　3xx {groups.get("3xx", 0)}　'
        f'4xx {groups.get("4xx", 0)}　5xx {groups.get("5xx", 0)}')
    reporter.log(
        f'延迟：P50 {lat.get("p50", 0):.0f}ms　P95 {lat.get("p95", 0):.0f}ms　'
        f'P99 {lat.get("p99", 0):.0f}ms　慢请求 {lat.get("slow_count", 0)} 个'
        f'（{lat.get("slow_share", 0) * 100:.1f}%）')
    reporter.log('关键发现：')
    for item in analysis.get('anomalies') or []:
        reporter.log(f'  [{item.get("level", "提示")}] {item.get("title", "")}')
        if item.get('detail'):
            reporter.log(f'        {item["detail"]}')
    reporter.log('建议：')
    for suggestion in analysis.get('suggestions') or []:
        reporter.log(f'  - {suggestion}')
    ltc = analysis.get('loadtest_compare')
    if ltc:
        reporter.log('\n=== 与压测结果对照 ===')
        reporter.log(f'压测覆盖日志接口 {ltc["covered_endpoints"]}/{ltc["log_endpoints"]}'
                     f'（覆盖日志流量 {ltc["log_covered_share"] * 100:.1f}%）')
        for it in (ltc.get('under_covered') or [])[:3]:
            reporter.log(f'  - 真实热点但压测不足：{it["label"]}'
                         f'（日志 {it["log_share"] * 100:.1f}% vs 压测 {it["load_share"] * 100:.1f}%）')
        for it in (ltc.get('over_weighted') or [])[:3]:
            reporter.log(f'  - 压测偏重但真实少：{it["label"]}'
                         f'（压测 {it["load_share"] * 100:.1f}% vs 日志 {it["log_share"] * 100:.2f}%）')
    if compare:
        reporter.log('\n=== 与上次分析对比 ===')
        reporter.log(f'基线：{compare.get("baseline_path") or "?"}'
                     f'（{compare.get("baseline_generated_at") or "时间未知"}）')
        if compare.get('config_diffs'):
            reporter.log('参数差异：' + '；'.join(compare['config_diffs']))
        for metric in compare.get('metrics') or []:
            if metric['percent']:
                before = f'{metric["before"] * 100:.2f}%'
                after = f'{metric["after"] * 100:.2f}%'
                delta = f'{metric["delta"] * 100:+.2f}pp'
            else:
                before = f'{metric["before"]:.1f}'
                after = f'{metric["after"]:.1f}'
                delta = (f'{metric["delta_pct"]:+.1f}%'
                         if metric['delta_pct'] is not None else '—')
            tag = {'better': ' [改善]', 'worse': ' [变差]'}.get(metric['state'], '')
            reporter.log(f'  {metric["name"]}: {before} → {after}（{delta}）{tag}')
        for note in compare.get('notes') or []:
            reporter.log(f'  - {note}')
    reporter.log(f'\n分析报告已生成：\n  {paths["markdown"]}')
    if paths.get('html'):
        reporter.log(f'  {paths["html"]}')
    reporter.log(f'  {paths["json"]}')


def run_log_analysis(args, reporter, stop_event=None) -> dict:
    """独立任务：登录 → 拉取网络日志 → 智能分析 → 输出 md/html/json 报告。"""
    days = int(getattr(args, 'analyze_logs', None) or 7)
    max_rows = int(getattr(args, 'analyze_max_rows', None) or 10000)
    slow_ms = float(getattr(args, 'slow_threshold_ms', None) or 1000.0)
    client = HttpClient(
        args.base_url, insecure=bool(getattr(args, 'insecure', False)),
        timeout=float(getattr(args, 'timeout', None) or 60.0))
    try:
        reporter.log('正在登录…')
        login_data = api_login(client, args.username, args.password)
        token = login_data['access']
        user = login_data.get('user') or {}
        role = '超级管理员' if user.get('isSuperuser') else (user.get('username') or '已登录用户')
        reporter.log(f'✓ 登录成功：{user.get("username") or args.username}（{role}）')
        explicit_cid = getattr(args, 'cid', None)
        cid = pick_competition(client, token, explicit_cid)
        reporter.log(f'✓ 比赛范围：{cid or "未指定（仅全局接口）"}')
        from_raw = getattr(args, 'analyze_from', None)
        to_raw = getattr(args, 'analyze_to', None)
        now_utc = datetime.now(timezone.utc)
        window_from = _parse_iso_dt(from_raw) if from_raw else (
            now_utc - timedelta(days=days))
        window_to = _parse_iso_dt(to_raw) if to_raw else now_utc
        if window_from is None or window_to is None or window_from >= window_to:
            raise SystemExit('--analyze-from / --analyze-to 时间无效（需 ISO 时间且 from < to）')
        user_id_filter, username_filter = resolve_analyze_user(
            client, token, getattr(args, 'analyze_user', None))
        filters = {
            'comp_id': explicit_cid,
            'path': (getattr(args, 'analyze_path', None) or '').strip() or None,
            'user_id': user_id_filter, 'username': username_filter,
            'from': window_from, 'to': window_to,
        }
        uniform = (getattr(args, 'analyze_sample', None) or 'uniform') == 'uniform'
        reporter.log(
            f'正在拉取网络日志（窗口 {window_from.astimezone().strftime("%Y-%m-%d %H:%M")} ~ '
            f'{window_to.astimezone().strftime("%Y-%m-%d %H:%M")}，最多 {max_rows} 条，'
            f'{"分时均匀抽样" if uniform else "取最新"}'
            + (f'，过滤：{filters["path"]}' if filters.get('path') else '')
            + (f'，比赛 #{explicit_cid}' if explicit_cid else '') + '）…')
        rows, meta = fetch_analysis_rows(
            client, token, days, max_rows, reporter, stop_event,
            filters=filters, uniform=uniform)
        if not rows:
            raise SystemExit('指定时间范围内没有可分析的网络日志（可增大天数或检查服务端是否开启网络日志）')
        role_map: dict = {}
        try:
            role_map = fetch_user_roles(client, token, cid)
        except Exception:
            logger.debug('读取用户角色失败', exc_info=True)
        reporter.log('正在分析日志…')
        analysis = analyze_log_rows(
            rows, role_map=role_map or None, days=days,
            scanned=meta.get('scanned', 0), truncated=meta.get('truncated', False),
            slow_threshold_ms=slow_ms)
        loadtest_compare = None
        compare_loadtest_path = getattr(args, 'analyze_compare_loadtest', None)
        if compare_loadtest_path:
            load_report = load_report_json(compare_loadtest_path)
            if load_report is None:
                reporter.log(f'[警告] 压测报告不可用：{compare_loadtest_path}')
            else:
                try:
                    loadtest_compare = compare_analysis_with_loadtest(analysis, load_report)
                    if loadtest_compare is None:
                        reporter.log('[提示] 该压测报告不含接口路径映射（旧版报告），跳过与压测结果对照')
                    else:
                        analysis['loadtest_compare'] = loadtest_compare
                except Exception as exc:
                    logger.debug('与压测结果对照失败', exc_info=True)
                    reporter.log(f'[警告] 与压测结果对照失败：{exc}')
        config = {
            'base_url': args.base_url,
            'username': args.username,
            'role': role,
            'cid': cid,
            'days': days,
            'max_rows': max_rows,
            'slow_threshold_ms': slow_ms,
            'filter_cid': explicit_cid,
            'analyze_path': filters.get('path') or '',
            'analyze_user': getattr(args, 'analyze_user', None) or '',
            'range_from': meta.get('from'),
            'range_to': meta.get('to'),
            'sample': 'uniform' if uniform else 'latest',
            'slices': meta.get('slices', 1),
            'compare_loadtest': compare_loadtest_path or '',
        }
        report_dir = resolve_report_dir(getattr(args, 'report_dir', 'reports/loadtest'))
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        kept_profile_rows = [item for item in rows if _keep_log_row(item)]
        profile_info = None
        if kept_profile_rows:
            profile = _profile_from_kept_rows(
                kept_profile_rows, days, meta.get('scanned', 0), role_map)
            profile_path = os.path.join(report_dir, f'profile_{stamp}.json')
            try:
                with open(profile_path, 'w', encoding='utf-8') as fh:
                    json.dump(profile, fh, ensure_ascii=False, indent=1)
                profile_info = {
                    'path': profile_path, 'samples': profile['samples'],
                    'endpoints': len(profile['paths']),
                }
                reporter.log(
                    f'✓ 已生成流量画像：{profile_path}（{profile["samples"]} 条 2xx GET，'
                    f'{len(profile["paths"])} 个接口；压测可加 --profile 复用）')
            except OSError as exc:
                reporter.log(f'[警告] 流量画像保存失败：{exc}')
        analysis['profile'] = profile_info

        compare = None
        if not getattr(args, 'no_compare', False):
            base_path = getattr(args, 'analyze_baseline', None)
            base_data = None
            if base_path:
                base_data = load_analysis_json(base_path)
                if base_data is None:
                    reporter.log(f'[警告] 基线分析报告不可用：{base_path}')
            else:
                found = find_latest_analysis(report_dir)
                if found:
                    base_path, base_data = found
            if base_data is not None:
                try:
                    compare = compare_analysis(analysis, config, base_data, base_path or '')
                except Exception as exc:
                    logger.debug('分析对比失败', exc_info=True)
                    reporter.log(f'[警告] 分析对比失败：{exc}')
                    compare = None
        paths = write_analysis_reports(
            analysis, config, report_dir,
            make_html=not bool(getattr(args, 'no_html', False)),
            compare=compare, stamp=stamp,
            anonymize=bool(getattr(args, 'anonymize', False)))
        _print_analysis_summary(reporter, analysis, paths, compare)
        return {
            'kind': 'analyze', 'analysis': analysis, 'paths': paths, 'config': config,
            'compare': compare,
            'profile_path': (profile_info or {}).get('path', ''),
        }
    finally:
        client.close()


def prompt_analyze_if_missing(args) -> None:
    if not args.base_url:
        args.base_url = input('目标网址（如 http://127.0.0.1:8000）：').strip()
    if not args.username:
        args.username = input('超级管理员账号：').strip()
    if not args.password:
        args.password = getpass.getpass('密码（输入不回显）：')
    if args.timeout is None:
        args.timeout = 60.0
    if args.analyze_max_rows is None:
        args.analyze_max_rows = 10000
    if args.slow_threshold_ms is None:
        args.slow_threshold_ms = 1000.0
    if getattr(args, 'analyze_sample', None) is None:
        args.analyze_sample = 'uniform'


def validate_analyze_args(args) -> str | None:
    if not args.base_url or not args.username or not args.password:
        return '缺少网址 / 账号 / 密码'
    if args.analyze_logs is None or args.analyze_logs < 1:
        return '--analyze-logs 的天数必须 ≥ 1'
    if args.analyze_max_rows is None or args.analyze_max_rows < 20:
        return '--analyze-max-rows 必须 ≥ 20'
    if args.slow_threshold_ms is None or args.slow_threshold_ms <= 0:
        return '--slow-threshold-ms 必须 > 0'
    if args.timeout is None or args.timeout <= 0:
        return '请求超时必须 > 0 秒'
    sample = getattr(args, 'analyze_sample', None)
    if sample not in (None, 'uniform', 'latest'):
        return '--analyze-sample 只能是 uniform 或 latest'
    from_raw = getattr(args, 'analyze_from', None)
    to_raw = getattr(args, 'analyze_to', None)
    if from_raw or to_raw:
        parsed_from = _parse_iso_dt(from_raw) if from_raw else None
        parsed_to = _parse_iso_dt(to_raw) if to_raw else None
        if (from_raw and parsed_from is None) or (to_raw and parsed_to is None):
            return '--analyze-from / --analyze-to 需为 ISO 时间（如 2026-12-17T00:00:00）'
        if parsed_from and parsed_to and parsed_from >= parsed_to:
            return '--analyze-from 必须早于 --analyze-to'
    return None


# ---------------------------------------------------------------- 入口
DEFAULT_CONFIG = Path.home() / '.bcm_loadtest.json'
CONFIG_FIELDS = (
    'base_url', 'username', 'mode', 'users', 'duration', 'requests', 'rps',
    'think', 'think_dist', 'timeout', 'cid', 'weights', 'journeys', 'phases',
    'learn_logs', 'log_max_rows', 'auto_start', 'auto_factor', 'auto_max',
    'auto_step_seconds', 'slo_p95', 'slo_error_rate', 'auto_dimension',
    'auto_refine', 'auto_warmup_seconds', 'auto_confirm', 'auto_baseline_seconds',
    'client_procs', 'accounts', 'write_ratio', 'static_paths', 'ws_path', 'ws_url',
    'profile', 'baseline',
)


def load_saved_config(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except OSError as exc:
        raise SystemExit(f'配置文件读取失败：{exc}') from exc
    except ValueError as exc:
        raise SystemExit(f'配置文件不是合法 JSON：{exc}') from exc
    if not isinstance(data, dict):
        raise SystemExit('配置文件顶层必须是对象')
    return data


def apply_saved_config(args) -> None:
    """把上次配置填到未显式传入的参数上；密码始终不保存、需要重新输入。"""
    explicit = bool(args.config)
    path = Path(args.config) if explicit else DEFAULT_CONFIG
    auto_last = (not args.base_url and not args.username
                 and not getattr(args, 'password', None))
    if not (explicit or args.last or auto_last):
        return
    if not path.exists():
        if explicit:
            raise SystemExit(f'配置文件不存在：{path}')
        if args.last:
            print(f'未找到上次配置：{path}')
        return
    data = load_saved_config(path)
    for key in CONFIG_FIELDS:
        if getattr(args, key, None) is None and data.get(key) not in (None, ''):
            setattr(args, key, data[key])
    if not args.insecure and data.get('insecure'):
        args.insecure = True
    if not args.no_html and data.get('no_html'):
        args.no_html = True
    if not args.no_compare and data.get('no_compare'):
        args.no_compare = True
    if not getattr(args, 'writes', False) and data.get('writes'):
        args.writes = True
    if not getattr(args, 'anonymize', False) and data.get('anonymize'):
        args.anonymize = True
    args._loaded_config = True
    print(f'已载入上次配置：{path}（密码仍需输入）')
    print(f'  目标 {args.base_url or "?"} / 账号 {args.username or "?"}')


def save_run_config(args, path: Path, log=print, merge: bool = False) -> None:
    data = {key: getattr(args, key, None) for key in CONFIG_FIELDS}
    data['insecure'] = bool(getattr(args, 'insecure', False))
    data['no_html'] = bool(getattr(args, 'no_html', False))
    data['no_compare'] = bool(getattr(args, 'no_compare', False))
    data['writes'] = bool(getattr(args, 'writes', False))
    data['anonymize'] = bool(getattr(args, 'anonymize', False))
    if merge:
        # 图形界面不管理的字段（自定义动作/画像/基线）保留磁盘上已有值
        try:
            existing = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        except Exception:
            existing = {}
        if isinstance(existing, dict):
            for key in ('journeys', 'profile', 'baseline'):
                if not data.get(key) and existing.get(key):
                    data[key] = existing[key]
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        try:
            path.chmod(0o600)
        except OSError:
            pass
        log(f'已保存本次配置：{path}（下次可直接 --last 重测，密码不保存）')
    except OSError as exc:
        log(f'[警告] 配置保存失败：{exc}')


def _ask_number(label: str, default, cast):
    raw = input(f'{label}（默认 {default}）：').strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except (TypeError, ValueError):
        print(f'  输入无效，使用默认值 {default}')
        return default


def _ask_auto_slo(current):
    label = f'{current:g}ms' if current is not None else '自动推导'
    raw = input(f'  P95 停止阈值（ms，回车/0=按基线自动推导；当前 {label}）：').strip()
    if not raw:
        return current
    try:
        value = float(raw)
    except ValueError:
        print('  输入无效，沿用当前值')
        return current
    return None if value <= 0 else value


def prompt_if_missing(args):
    if not args.base_url:
        args.base_url = input('目标网址（如 http://127.0.0.1:8000）：').strip()
    if not args.username:
        args.username = input('超级管理员账号：').strip()
    if not args.password:
        args.password = getpass.getpass('密码（输入不回显）：')

    interactive = sys.stdin.isatty() and not args.yes
    edit = bool(getattr(args, 'edit', False) or getattr(args, '_loaded_config', False))

    if args.mode is None:
        if args.rps is not None:
            args.mode = 'rps'
        elif args.requests is not None:
            args.mode = 'requests'
        elif args.duration is not None:
            args.mode = 'duration'
        elif interactive:
            print('压测模式：1 = 按时长  2 = 按请求总数  3 = 固定 RPS（开环）  4 = 自动容量探测  5 = WebSocket 长连接')
            choice = input('选择（默认 1）：').strip()
            args.mode = {'2': 'requests', '3': 'rps', '4': 'auto', '5': 'ws'}.get(
                choice, 'duration')
        else:
            args.mode = 'duration'

    if edit and interactive:
        print('调整本次压测参数（回车沿用上次值）：')
        current = args.mode or 'duration'
        names = {'1': 'duration', '2': 'requests', '3': 'rps', '4': 'auto', '5': 'ws'}
        choice = input(f'  模式 [1=时长 2=请求数 3=RPS 4=自动容量探测 5=WebSocket]（当前 {current}）：').strip()
        args.mode = names.get(choice, current)
        if args.mode == 'auto':
            args.users = _ask_number('  并发上限（RPS 模式 worker 数）', args.users or 100, int)
            dim_choice = input(
                '  加压方式 [1=RPS（开环） 2=并发用户（真实页面流）]（当前 '
                f'{args.auto_dimension or "rps"}）：').strip()
            args.auto_dimension = {'1': 'rps', '2': 'users'}.get(
                dim_choice, args.auto_dimension or 'rps')
            unit = 'RPS' if args.auto_dimension == 'rps' else '并发用户'
            args.auto_start = _ask_number(f'  起始 {unit}', args.auto_start or 10.0, float)
            args.auto_factor = _ask_number('  每档倍率', args.auto_factor or 2.0, float)
            args.auto_max = _ask_number(f'  最高 {unit}', args.auto_max or 300.0, float)
            args.auto_step_seconds = _ask_number('  每档持续秒数', args.auto_step_seconds or 15.0, float)
            args.auto_refine = _ask_number(
                '  临界细化次数（0=不细化）',
                args.auto_refine if args.auto_refine is not None else 2, int)
            args.auto_warmup_seconds = _ask_number(
                '  预热秒数（0=不预热）',
                args.auto_warmup_seconds if args.auto_warmup_seconds is not None else 2.0, float)
            args.slo_p95 = _ask_auto_slo(args.slo_p95)
            args.slo_error_rate = _ask_number('  错误率停止阈值（%）', args.slo_error_rate or 1.0, float)
            args.think = _ask_number(
                '  思考均值（并发用户模式生效，秒）',
                args.think if args.think is not None else 1.0, float)
            args.timeout = _ask_number('  单请求超时（秒）', args.timeout or 60.0, float)
            args.duration = None
            args.requests = None
            args.rps = None
            args.phases = None
        else:
            args.users = _ask_number(
                '  WebSocket 并发连接数' if args.mode == 'ws' else '  并发用户数',
                args.users or 10, int)
            if args.mode == 'ws':
                args.duration = _ask_number('  持续时间（秒）', args.duration or 30.0, float)
                args.requests = None
                args.rps = None
                args.phases = None
            elif args.mode == 'requests':
                args.requests = _ask_number(
                    '  请求总数', args.requests or max(100, args.users * 10), int)
                args.duration = None
                args.rps = None
                args.phases = None
            elif args.mode == 'rps':
                args.rps = _ask_number('  目标 RPS（请求/秒）', args.rps or 50.0, float)
                if not args.phases:
                    args.duration = _ask_number('  持续压测秒数', args.duration or 30.0, float)
                args.requests = None
            else:
                if not args.phases:
                    args.duration = _ask_number('  持续压测秒数', args.duration or 30.0, float)
                args.requests = None
                args.rps = None
            if args.mode != 'ws':
                args.think = _ask_number(
                    '  每轮思考时间（秒）', args.think if args.think is not None else 1.0, float)
            args.timeout = _ask_number('  单请求超时（秒）', args.timeout or 60.0, float)
        if args.think_dist is None:
            args.think_dist = 'lognormal'
        if args.log_max_rows is None:
            args.log_max_rows = 3000
        if args.client_procs is None:
            args.client_procs = 1
        if getattr(args, 'write_ratio', None) is None:
            args.write_ratio = 0.1
        if getattr(args, 'auto_confirm', None) is None:
            args.auto_confirm = True
        if getattr(args, 'auto_baseline_seconds', None) is None:
            args.auto_baseline_seconds = 2.0
        if getattr(args, 'ws_path', None) is None:
            args.ws_path = '/ws/notifications'
        return

    if args.mode == 'auto':
        if args.users is None:
            args.users = (_ask_number('并发上限（RPS 模式 worker 数）', 100, int)
                          if interactive else 100)
        if args.auto_dimension is None:
            if interactive:
                print('加压方式：1 = 目标 RPS（开环）  2 = 并发用户（真实页面行为流）')
                choice = input('选择（默认 1）：').strip()
                args.auto_dimension = {'2': 'users'}.get(choice, 'rps')
            else:
                args.auto_dimension = 'rps'
        unit = 'RPS' if args.auto_dimension == 'rps' else '并发用户'
        auto_defaults = (
            ('auto_start', f'起始 {unit}', 10.0, float),
            ('auto_factor', '每档倍率', 2.0, float),
            ('auto_max', f'最高 {unit}', 300.0, float),
            ('auto_step_seconds', '每档持续秒数', 15.0, float),
            ('auto_refine', '临界细化次数（0=不细化）', 2, int),
            ('auto_warmup_seconds', '预热秒数（0=不预热）', 2.0, float),
            ('slo_error_rate', '错误率停止阈值（%）', 1.0, float),
            ('auto_baseline_seconds', '基线采样秒数（自动推导 SLO 用）', 2.0, float),
        )
        for attr, label, default, cast in auto_defaults:
            if getattr(args, attr, None) is None:
                setattr(args, attr, _ask_number(label, default, cast) if interactive else default)
        if args.slo_p95 is None and interactive:
            args.slo_p95 = _ask_auto_slo(None)
        if getattr(args, 'auto_confirm', None) is None:
            args.auto_confirm = True
        if args.think is None:
            args.think = (_ask_number('思考时间均值（并发用户模式生效，秒）', 1.0, float)
                          if interactive else 1.0)
        args.requests = None
        args.rps = None
        args.duration = None
        args.phases = None
    else:
        if args.users is None:
            args.users = _ask_number('并发用户数', 10, int) if interactive else 10
        if args.mode == 'requests':
            if args.requests is None:
                default = max(100, args.users * 10)
                args.requests = _ask_number('请求总数', default, int) if interactive else default
            args.duration = None
            args.rps = None
            args.phases = None
        elif args.mode == 'rps':
            if args.rps is None:
                args.rps = _ask_number('目标 RPS（请求/秒）', 50.0, float) if interactive else 50.0
            if args.duration is None and not args.phases:
                args.duration = _ask_number('持续压测秒数', 30, float) if interactive else 30.0
            args.requests = None
        else:
            if args.duration is None and not args.phases:
                args.duration = _ask_number('持续压测秒数', 30, float) if interactive else 30.0
            args.requests = None
            args.rps = None
        if args.think is None:
            args.think = _ask_number('每轮思考时间（秒）', 1.0, float) if interactive else 1.0
    if getattr(args, 'think_dist', None) is None:
        args.think_dist = 'lognormal'
    if getattr(args, 'log_max_rows', None) is None:
        args.log_max_rows = 3000
    if getattr(args, 'timeout', None) is None:
        args.timeout = 60.0
    if getattr(args, 'client_procs', None) is None:
        args.client_procs = 1
    if getattr(args, 'write_ratio', None) is None:
        args.write_ratio = 0.1
    if getattr(args, 'auto_confirm', None) is None:
        args.auto_confirm = True
    if getattr(args, 'auto_baseline_seconds', None) is None:
        args.auto_baseline_seconds = 2.0
    if getattr(args, 'ws_path', None) is None:
        args.ws_path = '/ws/notifications'


def validate_args(args) -> str | None:
    if not args.base_url or not args.username or not args.password:
        return '缺少网址 / 账号 / 密码'
    if args.users is None or args.users < 1:
        return '并发数必须 ≥ 1'
    if args.client_procs is None:
        args.client_procs = 1
    if args.client_procs < 1 or args.client_procs > 32:
        return '--client-procs 必须在 1~32 之间'
    if args.timeout is None or args.timeout <= 0:
        return '请求超时必须 > 0 秒'
    if args.think_dist not in ('lognormal', 'uniform', 'fixed'):
        return '未知的思考时间分布'
    if getattr(args, 'accounts', None) and not os.path.isfile(args.accounts):
        return f'账号池文件不存在：{args.accounts}'
    write_ratio = getattr(args, 'write_ratio', None)
    if write_ratio is not None and not (0 <= write_ratio <= 1):
        return '--write-ratio 必须在 0~1 之间'
    if args.weights and (args.profile or args.learn_logs):
        return '--weights 不能与 --profile / --learn-logs 同时使用'
    if args.profile and args.learn_logs:
        return '--profile 与 --learn-logs 只能选一个'
    if args.learn_logs is not None and args.learn_logs < 1:
        return '--learn-logs 的天数必须 ≥ 1'
    if args.mode == 'auto':
        if args.auto_dimension not in ('rps', 'users'):
            return '--auto-dimension 只能是 rps 或 users'
        if args.auto_factor is None or args.auto_factor <= 1.05:
            return '--auto-factor 必须 > 1.05'
        if args.auto_start is None or args.auto_start <= 0:
            return '--auto-start 必须 > 0'
        if args.auto_max is None or args.auto_max < args.auto_start:
            return '--auto-max 必须 ≥ --auto-start'
        if args.auto_step_seconds is None or args.auto_step_seconds <= 0:
            return '--auto-step-seconds 必须 > 0'
        if args.auto_refine is None or args.auto_refine < 0:
            return '--auto-refine 不能为负数'
        if args.auto_warmup_seconds is None or args.auto_warmup_seconds < 0:
            return '--auto-warmup-seconds 不能为负数'
        if args.slo_p95 is not None and args.slo_p95 <= 0:
            return '--slo-p95 必须 > 0（不填则按基线自动推导）'
        if args.slo_error_rate is None or args.slo_error_rate <= 0:
            return '--slo-error-rate 必须 > 0'
        if (getattr(args, 'auto_baseline_seconds', None) is not None
                and args.auto_baseline_seconds < 0):
            return '--auto-baseline-seconds 不能为负数'
        if args.think is not None and args.think < 0:
            return '思考时间不能为负数'
        return None
    if args.mode == 'ws' and getattr(args, 'ws_path', None) and not str(args.ws_path).startswith('/'):
        return '--ws-path 必须以 / 开头'
    if args.mode in ('duration', 'requests') and (args.think is None or args.think < 0):
        return '思考时间不能为负数'
    if args.phases:
        try:
            parse_phases(args.phases)
        except ValueError as exc:
            return str(exc)
    if args.mode == 'requests':
        if not args.requests or args.requests < 1:
            return '请求总数必须 ≥ 1'
        return None
    if args.mode == 'rps':
        if not args.rps or args.rps <= 0:
            return 'RPS 必须 > 0'
        if not args.phases and (args.duration is None or args.duration <= 0):
            return 'RPS 模式必须指定 > 0 的持续秒数（或 --phases）'
        return None
    if not args.phases and (args.duration is None or args.duration <= 0):
        return '压测时长必须 > 0 秒（或 --phases）'
    return None


def describe_plan(args) -> list[str]:
    mode = args.mode
    lines = []
    if mode == 'auto':
        dimension = getattr(args, 'auto_dimension', None) or 'rps'
        unit = _capacity_unit(dimension)
        dim_desc = ('并发用户（真实页面行为流）' if dimension == 'users' else '目标 RPS（开环）')
        worker = f'，worker 上限 {args.users}' if dimension == 'rps' else ''
        procs = int(getattr(args, 'client_procs', None) or 1)
        proc_txt = f'，多进程发压×{procs}' if procs > 1 else ''
        lines.append(
            f'计划：自动容量探测 · {dim_desc} {args.auto_start:g} → {args.auto_max:g} {unit}'
            f'（×{args.auto_factor:g}，每档 {args.auto_step_seconds:g}s，'
            f'临界细化 {args.auto_refine} 次，预热 {args.auto_warmup_seconds:g}s{worker}{proc_txt}）')
        slo_txt = (f'P95 > {args.slo_p95:g}ms' if getattr(args, 'slo_p95', None) is not None
                   else 'P95 按基线自动推导（基线 P95×3，≥200ms）')
        confirm_txt = '；上限档自动复测确认' if getattr(args, 'auto_confirm', True) is not False else ''
        lines.append(
            f'停止阈值：{slo_txt} 或 错误率 > {args.slo_error_rate:g}%'
            + (' 或吞吐进入平台期' if dimension == 'users' else ' 或吞吐不达标')
            + confirm_txt)
    elif mode == 'ws':
        lines.append(
            f'计划：WebSocket {args.users} 个并发连接 × {args.duration:g}s → '
            f'{getattr(args, "ws_path", None) or "/ws/notifications"}')
    elif mode == 'requests':
        lines.append(
            f'计划：{args.users} 并发 × {args.requests} 请求（思考 {args.think:g}s {args.think_dist}）')
    elif mode == 'rps':
        plan = PhasePlan.from_parts(
            parse_phases(args.phases) if args.phases else None, args.duration)
        approx = max(1, int(round(args.rps * plan.integral())))
        extra = f'，阶段：{plan.describe()}' if args.phases else ''
        procs = int(getattr(args, 'client_procs', None) or 1)
        proc_txt = f'，多进程发压×{procs}' if procs > 1 else ''
        lines.append(
            f'计划：{args.users} 并发上限 × {args.rps:g} RPS × {plan.total_seconds:g}s'
            f'（约 {approx} 请求{extra}{proc_txt}）')
    else:
        plan = PhasePlan.from_parts(
            parse_phases(args.phases) if args.phases else None, args.duration)
        extra = f'，阶段：{plan.describe()}' if args.phases else ''
        lines.append(
            f'计划：{args.users} 并发 × {plan.total_seconds:g}s'
            f'（思考 {args.think:g}s {args.think_dist}{extra}）')
    if mode == 'ws':
        lines.append('流量模型：WebSocket 长连接（不探测接口、不发送业务请求）')
    elif args.weights:
        lines.append(f'流量模型：接口权重文件 {args.weights}')
    elif args.journeys:
        lines.append(f'流量模型：自定义页面动作 {args.journeys}')
    elif args.learn_logs:
        lines.append(f'流量模型：从近 {args.learn_logs} 天网络日志学习画像')
    elif args.profile:
        lines.append(f'流量模型：流量画像 {args.profile}')
    else:
        lines.append('流量模型：页面行为流（贴近真实操作）')
    if getattr(args, 'static_paths', None):
        lines.append(f'静态资源：{args.static_paths}')
    if getattr(args, 'accounts', None):
        lines.append(f'账号池：{args.accounts}（虚拟用户轮流使用各自账号与 token）')
    if getattr(args, 'writes', False):
        lines.append('写路径：已开启（股票资金账户 创建→修改→删除，标记 [loadtest]，结束自动清理）')
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=f'独立压测工具（只读接口） v{VERSION}')
    parser.add_argument('--base-url', help='目标网址，如 http://127.0.0.1:8000')
    parser.add_argument('--username', help='超级管理员账号')
    parser.add_argument('--password', help='密码（不传则交互输入）')
    parser.add_argument('--mode', choices=('duration', 'requests', 'rps', 'auto', 'ws'),
                        default=None,
                        help='压测模式：duration=按时长，requests=固定请求总数，'
                             'rps=固定 RPS（开环），auto=自动容量探测，ws=WebSocket 长连接')
    parser.add_argument('--requests', type=int, default=None,
                        help='固定请求总数（设置后默认进入 requests 模式）')
    parser.add_argument('--rps', type=float, default=None,
                        help='固定 RPS（设置后默认进入 rps 模式，需配合 --duration）')
    parser.add_argument('--weights', default=None,
                        help='流量权重 JSON：{"接口label": 权重}；未列出接口默认 1')
    parser.add_argument('--journeys', default=None,
                        help='自定义页面动作 JSON（journeys 列表：label/weight/think/requests）')
    parser.add_argument('--profile', default=None,
                        help='使用已有的流量画像 JSON（--learn-logs 生成）')
    parser.add_argument('--learn-logs', dest='learn_logs', type=int, default=None, metavar='DAYS',
                        help='从服务器网络日志学习最近 DAYS 天的真实流量生成画像')
    parser.add_argument('--log-max-rows', dest='log_max_rows', type=int, default=None,
                        help='日志画像最多采样行数（默认 3000）')
    parser.add_argument('--profile-out', dest='profile_out', default=None,
                        help='日志画像保存路径（默认报告目录 profile_*.json）')
    parser.add_argument('--think-dist', dest='think_dist',
                        choices=('lognormal', 'uniform', 'fixed'), default=None,
                        help='思考时间分布：lognormal=长尾（默认），uniform=±30%% 抖动，fixed=固定')
    parser.add_argument('--phases', default=None,
                        help='多阶段压力曲线："渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3"'
                             '（仅 duration/rps 模式）')
    parser.add_argument('--auto-dimension', dest='auto_dimension',
                        choices=('rps', 'users'), default=None,
                        help='自动容量探测的加压方式：rps=目标 RPS（开环，默认），'
                             'users=并发用户（闭环真实页面行为流）')
    parser.add_argument('--auto-start', dest='auto_start', type=float, default=None,
                        help='容量探测起始档位（RPS 或并发用户，默认 10）')
    parser.add_argument('--auto-factor', dest='auto_factor', type=float, default=None,
                        help='容量探测每档倍率（默认 2.0）')
    parser.add_argument('--auto-max', dest='auto_max', type=float, default=None,
                        help='容量探测最高档位（RPS 或并发用户，默认 300）')
    parser.add_argument('--auto-step-seconds', dest='auto_step_seconds', type=float, default=None,
                        help='容量探测每档持续秒数（默认 15）')
    parser.add_argument('--auto-refine', dest='auto_refine', type=int, default=None,
                        help='在临界区间二分细化逼近上限的次数（0=不细化，默认 2）')
    parser.add_argument('--auto-warmup-seconds', dest='auto_warmup_seconds', type=float,
                        default=None, help='容量探测前的预热秒数（0=不预热，默认 2）')
    parser.add_argument('--slo-p95', dest='slo_p95', type=float, default=None,
                        help='容量探测 P95 停止阈值 ms（不填=按基线自动推导：基线 P95×3 且 ≥200ms）')
    parser.add_argument('--slo-error-rate', dest='slo_error_rate', type=float, default=None,
                        help='容量探测错误率停止阈值 %%（默认 1）')
    parser.add_argument('--no-auto-confirm', dest='auto_confirm', action='store_false',
                        default=None, help='关闭容量探测结束时对上限档的复测确认')
    parser.add_argument('--auto-baseline-seconds', dest='auto_baseline_seconds', type=float,
                        default=None, help='自动推导 SLO 时的基线采样秒数（默认 2）')
    parser.add_argument('--analyze-logs', dest='analyze_logs', type=int, default=None, metavar='DAYS',
                        help='智能分析最近 DAYS 天的网络日志并输出分析报告（独立运行，不发起压测）')
    parser.add_argument('--analyze-max-rows', dest='analyze_max_rows', type=int, default=None,
                        help='网络日志分析最多采样行数（默认 10000）')
    parser.add_argument('--slow-threshold-ms', dest='slow_threshold_ms', type=float, default=None,
                        help='日志分析中慢请求阈值 ms（默认 1000）')
    parser.add_argument('--analyze-baseline', dest='analyze_baseline', default=None,
                        help='日志分析与指定分析 JSON 对比（默认自动找报告目录上一份）')
    parser.add_argument('--analyze-path', dest='analyze_path', default=None,
                        help='日志分析仅看路径包含该关键字的请求（如 stock/contracts）')
    parser.add_argument('--analyze-user', dest='analyze_user', default=None,
                        help='日志分析仅看指定用户（用户名或 userId）')
    parser.add_argument('--analyze-from', dest='analyze_from', default=None,
                        help='日志分析起始时间（ISO，如 2026-12-17T00:00:00），替代按天回溯')
    parser.add_argument('--analyze-to', dest='analyze_to', default=None,
                        help='日志分析截止时间（ISO）')
    parser.add_argument('--analyze-sample', dest='analyze_sample', choices=('uniform', 'latest'),
                        default=None,
                        help='日志采样方式：uniform=按时间分片均匀抽样（默认），latest=只取最新')
    parser.add_argument('--analyze-compare-loadtest', dest='analyze_compare_loadtest',
                        default=None,
                        help='把日志分析与某次压测报告 loadtest_*.json 对照（流量覆盖/延迟差异）')
    parser.add_argument('--from-analysis', dest='from_analysis', default=None,
                        help='从 logs_analysis_*.json 载入峰值 QPS/P95 建议，自动填充容量探测参数')
    parser.add_argument('--client-procs', dest='client_procs', type=int, default=None,
                        help='多进程发压进程数（仅 rps / auto 模式，默认 1；压测端单进程打满时设 2~4）')
    parser.add_argument('--accounts', default=None,
                        help='多账号池 JSON：[{"username":"...","password":"..."}]；'
                             '虚拟用户轮流绑定各自账号（按首个账号权限探测接口）')
    parser.add_argument('--writes', action='store_true',
                        help='可选写路径：股票资金账户 创建→修改→删除（标记 [loadtest] 并自动清理；'
                             '仅 duration / requests / auto(users)）')
    parser.add_argument('--write-ratio', dest='write_ratio', type=float, default=None,
                        help='开启 --writes 时每轮有该概率执行一次写周期（默认 0.1）')
    parser.add_argument('--static-paths', dest='static_paths', default=None,
                        help='追加探测/压测的静态资源路径（逗号分隔，如 /,/favicon.ico）')
    parser.add_argument('--ws-path', dest='ws_path', default=None,
                        help='WebSocket 模式连接路径（默认 /ws/notifications，token 自动拼接）')
    parser.add_argument('--ws-url', dest='ws_url', default=None,
                        help='WebSocket 模式完整地址覆盖（如 ws://127.0.0.1:8001/ws/notifications）；'
                             '默认按 base-url 同源推导')
    parser.add_argument('--anonymize', action='store_true',
                        help='报告匿名化：隐藏账号名与日志分析中的用户名')
    parser.add_argument('--baseline', default=None,
                        help='与指定 JSON 报告对比（默认自动找同模式上一份报告）')
    parser.add_argument('--no-compare', dest='no_compare', action='store_true',
                        help='不与上次报告对比')
    parser.add_argument('--users', type=int, default=None,
                        help='并发虚拟用户数（auto 模式为并发上限；不传则交互询问）')
    parser.add_argument('--duration', type=float, default=None,
                        help='持续压测秒数（不传则交互询问，默认 30）')
    parser.add_argument('--think', type=float, default=None,
                        help='每轮请求后的思考时间均值（秒，不传则交互询问，默认 1）')
    parser.add_argument('--timeout', type=float, default=None,
                        help='单请求超时秒数（默认 60）')
    parser.add_argument('--cid', type=int, help='指定比赛 ID（默认自动挑选）')
    parser.add_argument('--report-dir', default='reports/loadtest', help='报告输出目录')
    parser.add_argument('--insecure', action='store_true', help='HTTPS 忽略证书校验')
    parser.add_argument('--no-html', action='store_true', help='只生成 Markdown + JSON 报告')
    parser.add_argument('--yes', action='store_true', help='跳过开始前确认')
    parser.add_argument('--fail-on-error', action='store_true', help='有错误时退出码非 0')
    parser.add_argument('--last', action='store_true',
                        help='载入上次配置（URL/账号/模式/并发等，密码仍需输入）')
    parser.add_argument('--edit', action='store_true',
                        help='载入配置后逐项询问本次参数（回车沿用上次值）')
    parser.add_argument('--config', help='从指定 JSON 配置载入参数（CLI 显式参数优先）')
    parser.add_argument('--save-config', help='把本次参数保存到指定 JSON')
    parser.add_argument('--no-save', action='store_true', help='不保存本次配置')
    parser.add_argument('--gui', action='store_true', help='打开图形界面')
    parser.add_argument('--cli', action='store_true', help='强制走命令行（bat 无参数默认打开图形界面）')
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.gui and not args.cli:
        try:
            import loadtest_gui
        except ImportError as exc:
            parser.error(f'无法加载图形界面模块 loadtest_gui.py：{exc}')
        return loadtest_gui.launch_gui(sys.modules[__name__], initial_report_dir=args.report_dir)

    if args.analyze_logs is not None:
        apply_saved_config(args)
        prompt_analyze_if_missing(args)
        error = validate_analyze_args(args)
        if error:
            parser.error(error)
        reporter = ConsoleReporter()
        reporter.log(f'\n目标：{args.base_url}　账号：{args.username}')
        reporter.log(f'任务：智能分析近 {args.analyze_logs} 天网络日志'
                     f'（最多 {args.analyze_max_rows} 条，慢请求阈值 {args.slow_threshold_ms:g}ms）')
        try:
            run_log_analysis(args, reporter)
        except KeyboardInterrupt:
            reporter.log('\n已中断')
            return 130
        return 0

    apply_from_analysis(args)
    apply_saved_config(args)
    prompt_if_missing(args)
    error = validate_args(args)
    if error:
        parser.error(error)

    reporter = ConsoleReporter()
    reporter.log(f'\n目标：{args.base_url}　账号：{args.username}')
    for line in describe_plan(args):
        reporter.log(line)
    if not args.yes:
        confirm = input('将产生真实请求，确认开始？[y/N] ').strip().lower()
        if confirm not in ('y', 'yes'):
            print('已取消')
            return 0

    if not args.no_save:
        save_path = Path(args.save_config or args.config or DEFAULT_CONFIG)
        save_run_config(args, save_path)

    try:
        session = prepare_session(args, reporter)
        result = run_loadtest(session, args, reporter)
        finalize_run(session, args, result, reporter)
    except KeyboardInterrupt:
        reporter.log('\n已中断（未开始采集，无报告）')
        return 130
    if result['config'].get('interrupted'):
        return 130
    if args.fail_on_error and result['summary']['errors']:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())









# ---PYTHON-GUI---
"""BCM 压测工具图形界面（tkinter，标准库无第三方依赖）。

由 loadtest.py 在 --gui（或双击 loadtest.bat）时加载；核心逻辑全部复用 loadtest 模块。
"""

from __future__ import annotations

import math
import os
import queue
import sys
import threading
import traceback
import types
from pathlib import Path

BG = '#eef2f7'
CARD = '#ffffff'
TEXT = '#1f2937'
MUTED = '#6b7280'
ACCENT = '#2563eb'
ACCENT_DARK = '#1d4ed8'
BORDER = '#dbe1ea'


def launch_gui(core, initial_report_dir: str | None = None):
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception as exc:  # pragma: no cover - 缺少 tk 时退回命令行
        print(f'无法启动图形界面（缺少 tkinter）：{exc}\n请改用命令行参数运行（--help）。')
        return 1
    try:
        app = LoadTestApp(core, tk, ttk, filedialog, messagebox, initial_report_dir)
    except Exception as exc:  # pragma: no cover
        print(f'启动图形界面失败：{exc}\n请改用命令行参数运行（--help）。')
        return 1
    app.mainloop()
    return 0


class GuiReporter:
    """把引擎日志/进度转成队列事件，由主线程安全地更新界面。"""

    def __init__(self, event_queue: queue.Queue):
        self.event_queue = event_queue

    def log(self, message: str = '') -> None:
        self.event_queue.put(('log', str(message)))

    def progress(self, current: float, total: float, detail: str = '', label: str = '压测') -> None:
        self.event_queue.put(('progress', float(current), float(total), str(detail), str(label)))

    def finish_progress(self, detail: str = '') -> None:
        self.event_queue.put(('progress_done', str(detail)))

    def status(self, info: dict) -> None:
        self.event_queue.put(('status', dict(info)))


SAMPLE_PHASES = '渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3'


def _fmt_num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f'{value:.3f}'.rstrip('0').rstrip('.')


class LoadTestApp:
    MODES = [
        ('duration', '按时长'),
        ('requests', '按请求数量'),
        ('rps', '固定 RPS（开环）'),
        ('auto', '自动容量探测'),
        ('ws', 'WebSocket 长连接'),
    ]
    THINK_DISTS = [
        ('lognormal', '长尾（贴近真人）'),
        ('uniform', '均匀抖动 ±30%'),
        ('fixed', '固定'),
    ]

    def __init__(self, core, tk, ttk, filedialog, messagebox, initial_report_dir=None):
        self.core = core
        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = tk.Tk()
        self.root.title(f'BCM 压测工具 v{core.VERSION}')
        self.root.geometry('1140x860')
        self.root.minsize(1020, 720)
        self.root.configure(bg=BG)

        self.saved = self._read_saved_config()
        self.event_queue: queue.Queue = queue.Queue()
        self.worker = None
        self.stop_event = None
        self.live_holder: dict = {}
        self.running = False
        self.last_result = None
        self.report_paths = {}
        self._chart_drawn = False
        self._last_series: list = []
        self.phases: list[dict] = []

        self._setup_styles()
        self._build_vars(initial_report_dir)
        self._build_ui()
        self._apply_mode_state()
        self._apply_traffic_state()
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.root.after(100, self._poll_queue)
        self.root.after(400, self._poll_live)

    # ------------------------------------------------------------ 配置 / 变量
    def _read_saved_config(self) -> dict:
        path = Path(self.core.DEFAULT_CONFIG)
        try:
            return self.core.load_saved_config(path)
        except SystemExit:
            return {}

    def _build_vars(self, initial_report_dir):
        tk = self.tk
        s = self.saved

        def text_or(value, default):
            return str(value) if value not in (None, '') else str(default)

        self.v_base_url = tk.StringVar(value=s.get('base_url') or 'http://127.0.0.1:8000')
        self.v_username = tk.StringVar(value=s.get('username') or '')
        self.v_password = tk.StringVar(value='')
        self.v_cid = tk.StringVar(
            value='' if s.get('cid') in (None, '') else str(s.get('cid')))
        self.v_insecure = tk.BooleanVar(value=bool(s.get('insecure')))
        mode = (s.get('mode') if s.get('mode') in ('duration', 'requests', 'rps', 'auto', 'ws')
                else 'duration')
        self.v_mode = tk.StringVar(value=mode)
        self.v_users = tk.StringVar(
            value=text_or(s.get('users'), 100 if mode == 'auto' else 10))
        self.v_duration = tk.StringVar(value=text_or(s.get('duration'), 30))
        self.v_requests = tk.StringVar(value=text_or(s.get('requests'), 500))
        self.v_rps = tk.StringVar(value=text_or(s.get('rps'), 50))
        self.v_think = tk.StringVar(value=text_or(s.get('think'), 1.0))
        dist = s.get('think_dist') if s.get('think_dist') in ('lognormal', 'uniform', 'fixed') else 'lognormal'
        self.think_labels = {label: key for key, label in self.THINK_DISTS}
        self.think_keys = {key: label for key, label in self.THINK_DISTS}
        self.v_think_dist = tk.StringVar(value=self.think_keys[dist])
        self.v_timeout = tk.StringVar(value=text_or(s.get('timeout'), 60))
        self.v_auto_start = tk.StringVar(value=text_or(s.get('auto_start'), 10))
        self.v_auto_factor = tk.StringVar(value=text_or(s.get('auto_factor'), 2.0))
        self.v_auto_max = tk.StringVar(value=text_or(s.get('auto_max'), 300))
        self.v_auto_step = tk.StringVar(value=text_or(s.get('auto_step_seconds'), 15))
        self.v_slo_p95 = tk.StringVar(
            value='' if s.get('slo_p95') is None else str(s.get('slo_p95')))
        self.v_slo_err = tk.StringVar(value=text_or(s.get('slo_error_rate'), 1.0))
        self.v_auto_confirm = tk.BooleanVar(value=s.get('auto_confirm') is not False)
        self.v_client_procs = tk.StringVar(value=text_or(s.get('client_procs'), 1))
        self.auto_dims = [('rps', '目标 RPS（开环）'), ('users', '并发用户（真实页面流）')]
        self.auto_dim_labels = {label: key for key, label in self.auto_dims}
        self.auto_dim_keys = {key: label for key, label in self.auto_dims}
        saved_dim = s.get('auto_dimension') if s.get('auto_dimension') in ('rps', 'users') else 'rps'
        self.v_auto_dim = tk.StringVar(value=self.auto_dim_keys[saved_dim])
        self.v_auto_refine = tk.StringVar(value=text_or(s.get('auto_refine'), 2))
        self.v_auto_warmup = tk.StringVar(value=text_or(s.get('auto_warmup_seconds'), 2.0))
        self.v_traffic = tk.StringVar(value='weights' if s.get('weights') else 'journeys')
        self.v_weights = tk.StringVar(value=s.get('weights') or '')
        self.v_learn_logs = tk.BooleanVar(value=bool(s.get('learn_logs')))
        self.v_log_days = tk.StringVar(value=text_or(s.get('learn_logs'), 7))
        self.v_log_rows = tk.StringVar(value=text_or(s.get('log_max_rows'), 3000))
        self.v_report_dir = tk.StringVar(value=initial_report_dir or 'reports/loadtest')
        self.v_html = tk.BooleanVar(value=not bool(s.get('no_html')))
        self.v_compare = tk.BooleanVar(value=not bool(s.get('no_compare')))
        self.v_accounts = tk.StringVar(value=s.get('accounts') or '')
        self.v_static_paths = tk.StringVar(value=s.get('static_paths') or '')
        self.v_ws_path = tk.StringVar(value=s.get('ws_path') or '/ws/notifications')
        self.v_writes = tk.BooleanVar(value=bool(s.get('writes')))
        self.v_anonymize = tk.BooleanVar(value=bool(s.get('anonymize')))
        self.v_p_name = tk.StringVar(value='')
        self.v_p_seconds = tk.StringVar(value='')
        self.v_p_from = tk.StringVar(value='0')
        self.v_p_to = tk.StringVar(value='1')
        saved_phases = s.get('phases')
        if isinstance(saved_phases, str) and saved_phases.strip():
            try:
                self.phases = self.core.parse_phases(saved_phases)
            except ValueError:
                self.phases = []

    # ------------------------------------------------------------ 界面搭建
    def _setup_styles(self):
        style = self.ttk.Style(self.root)
        try:
            if 'clam' in style.theme_names():
                style.theme_use('clam')
        except Exception:
            pass
        base_font = ('Microsoft YaHei UI', 9)
        bold_font = ('Microsoft YaHei UI', 9, 'bold')
        self.root.option_add('*Font', base_font)
        style.configure('.', font=base_font, background=BG, foreground=TEXT)
        style.configure('TFrame', background=BG)
        style.configure('Card.TFrame', background=CARD)
        style.configure('TLabel', background=BG, foreground=TEXT)
        style.configure('Card.TLabel', background=CARD, foreground=TEXT)
        style.configure('Muted.TLabel', background=CARD, foreground=MUTED)
        style.configure('Card.TLabelframe', background=CARD, bordercolor=BORDER,
                        relief='solid', borderwidth=1, padding=10)
        style.configure('Card.TLabelframe.Label', background=CARD, foreground=TEXT,
                        font=bold_font)
        style.configure('Card.TRadiobutton', background=CARD, foreground=TEXT)
        style.map('Card.TRadiobutton', background=[('active', CARD)])
        style.configure('Card.TCheckbutton', background=CARD, foreground=TEXT)
        style.map('Card.TCheckbutton', background=[('active', CARD)])
        style.configure('TNotebook', background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure('TNotebook.Tab', padding=(16, 8), font=bold_font,
                        background='#dde4ee', foreground='#475569')
        style.map('TNotebook.Tab',
                  background=[('selected', CARD), ('active', '#e8eef7')],
                  foreground=[('selected', ACCENT), ('!selected', '#475569')])
        style.configure('Primary.TButton', background=ACCENT, foreground='#ffffff',
                        font=bold_font, padding=(16, 6), borderwidth=0)
        style.map('Primary.TButton',
                  background=[('disabled', '#9dbaf3'), ('active', ACCENT_DARK)],
                  foreground=[('disabled', '#eff6ff'), ('pressed', '#ffffff')])
        style.configure('TButton', padding=(10, 5))
        style.configure('TEntry', fieldbackground='#ffffff', padding=3)
        style.configure('TCombobox', fieldbackground='#ffffff', padding=3)
        style.configure('TProgressbar', troughcolor='#e2e8f0', background=ACCENT)
        style.configure('Treeview', rowheight=24, font=base_font,
                        background='#ffffff', fieldbackground='#ffffff')

    def _build_ui(self):
        tk, ttk = self.tk, self.ttk
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        outer = ttk.Frame(root, padding=(14, 12, 14, 10))
        outer.grid(row=0, column=0, sticky='nsew')
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = tk.Frame(outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        header.grid(row=0, column=0, sticky='ew', pady=(0, 10))
        header.columnconfigure(0, weight=1)
        tk.Label(header, text='BCM 压测工具', bg=CARD, fg=TEXT,
                 font=('Microsoft YaHei UI', 15, 'bold')).grid(
            row=0, column=0, sticky='w', padx=14, pady=(8, 0))
        tk.Label(header, text='页面行为流 · 自动容量探测与复测 · 日志画像/分析 · 多进程 · WebSocket',
                 bg=CARD, fg=MUTED, font=('Microsoft YaHei UI', 9)).grid(
            row=1, column=0, sticky='w', padx=14, pady=(0, 8))
        tk.Label(header, text=f'v{self.core.VERSION}', bg=CARD, fg=ACCENT,
                 font=('Microsoft YaHei UI', 10, 'bold')).grid(
            row=0, column=1, rowspan=2, sticky='e', padx=14)

        notebook = ttk.Notebook(outer)
        notebook.grid(row=1, column=0, sticky='ew')
        self.notebook = notebook
        tab1 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        tab2 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        tab3 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        tab4 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        notebook.add(tab1, text=' ① 连接与负载 ')
        notebook.add(tab2, text=' ② 流量与阶段 ')
        notebook.add(tab3, text=' ③ 容量探测 ')
        notebook.add(tab4, text=' ④ 高级与输出 ')
        self._build_tab_connection(tab1)
        self._build_tab_traffic(tab2)
        self._build_tab_auto(tab3)
        self._build_tab_advanced(tab4)

        controls = ttk.Frame(outer)
        controls.grid(row=2, column=0, sticky='nsew')
        controls.columnconfigure(0, weight=1)
        controls.rowconfigure(2, weight=1)
        btn_row = ttk.Frame(controls)
        btn_row.grid(row=0, column=0, sticky='ew', pady=(12, 6))
        self.btn_start = ttk.Button(btn_row, text='开始压测', command=self._start,
                                    style='Primary.TButton')
        self.btn_start.pack(side='left')
        self.btn_stop = ttk.Button(btn_row, text='停止', command=self._stop, state='disabled')
        self.btn_stop.pack(side='left', padx=(8, 0))
        self.btn_analyze = ttk.Button(btn_row, text='分析网络日志', command=self._start_analysis)
        self.btn_analyze.pack(side='left', padx=(8, 0))
        self.btn_from_analysis = ttk.Button(
            btn_row, text='载入分析建议…', command=self._load_analysis_suggestion)
        self.btn_from_analysis.pack(side='left', padx=(8, 0))
        self.btn_open = ttk.Button(btn_row, text='打开报告', command=self._open_report,
                                   state='disabled')
        self.btn_open.pack(side='left', padx=(8, 0))
        self.lbl_status = ttk.Label(btn_row, text='填写参数后点击「开始压测」',
                                    foreground='#475569')
        self.lbl_status.pack(side='left', padx=(16, 0))
        self.progress = ttk.Progressbar(controls, mode='determinate', maximum=100, value=0)
        self.progress.grid(row=1, column=0, sticky='ew', pady=(0, 8))

        bottom = ttk.Frame(controls)
        bottom.grid(row=2, column=0, sticky='nsew')
        bottom.columnconfigure(0, weight=2, uniform='bottom')
        bottom.columnconfigure(1, weight=3, uniform='bottom')
        bottom.rowconfigure(0, weight=1)
        chart_card = tk.Frame(bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        chart_card.grid(row=0, column=0, sticky='nsew', padx=(0, 8))
        chart_card.columnconfigure(0, weight=1)
        chart_card.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(chart_card, width=360, height=140, bg=CARD, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.canvas.bind('<Configure>', self._on_canvas_configure)
        log_card = tk.Frame(bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        log_card.grid(row=0, column=1, sticky='nsew')
        log_card.columnconfigure(0, weight=1)
        log_card.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_card, width=30, height=6, state='disabled', wrap='word',
            font=('Consolas', 9), bg='#fbfcfe', fg=TEXT, relief='flat', padx=8, pady=6)
        self.log_text.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(log_card, orient='vertical', command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.log_text.configure(yscrollcommand=scroll.set)
        self._refresh_phase_tree()
        self._reset_chart()

    def _build_tab_connection(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        conn = ttk.LabelFrame(tab, text='连接', style='Card.TLabelframe')
        conn.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        for col, weight in ((1, 3), (3, 2), (5, 1)):
            conn.columnconfigure(col, weight=weight)
        ttk.Label(conn, text='目标网址', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_base_url).grid(
            row=0, column=1, columnspan=4, sticky='ew', padx=(0, 10), pady=(0, 7))
        ttk.Checkbutton(conn, text='忽略 HTTPS 证书', variable=self.v_insecure,
                        style='Card.TCheckbutton').grid(row=0, column=5, sticky='e', pady=(0, 7))
        ttk.Label(conn, text='账号', style='Card.TLabel').grid(
            row=1, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_username).grid(
            row=1, column=1, sticky='ew', padx=(0, 10), pady=(0, 7))
        ttk.Label(conn, text='密码', style='Card.TLabel').grid(
            row=1, column=2, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_password, show='*').grid(
            row=1, column=3, sticky='ew', padx=(0, 10), pady=(0, 7))
        ttk.Label(conn, text='比赛 ID', style='Card.TLabel').grid(
            row=1, column=4, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_cid, width=8).grid(
            row=1, column=5, sticky='w', pady=(0, 7))
        ttk.Label(conn, text='超时(秒)', style='Card.TLabel').grid(
            row=2, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(conn, textvariable=self.v_timeout, width=7).grid(row=2, column=1, sticky='w')
        ttk.Label(conn, text='密码仅本次使用、不保存；比赛 ID 留空自动挑选；超时默认 60 秒',
                  style='Muted.TLabel').grid(row=2, column=2, columnspan=4, sticky='w', padx=(10, 0))

        mode_frame = ttk.LabelFrame(tab, text='模式与负载', style='Card.TLabelframe')
        mode_frame.grid(row=1, column=0, sticky='ew')
        mode_frame.columnconfigure(0, weight=1)
        radios = ttk.Frame(mode_frame, style='Card.TFrame')
        radios.grid(row=0, column=0, sticky='w')
        for key, label in self.MODES:
            ttk.Radiobutton(radios, text=label, value=key, variable=self.v_mode,
                            command=self._apply_mode_state,
                            style='Card.TRadiobutton').pack(side='left', padx=(0, 14))
        fields = ttk.Frame(mode_frame, style='Card.TFrame')
        fields.grid(row=1, column=0, sticky='ew', pady=(10, 0))
        row1 = ttk.Frame(fields, style='Card.TFrame')
        row1.pack(fill='x', pady=(0, 6))
        self.e_users = self._labeled_entry(row1, '并发用户 / 自动上限', self.v_users, 8)
        self.e_duration = self._labeled_entry(row1, '持续秒数', self.v_duration, 7)
        self.e_requests = self._labeled_entry(row1, '请求总数', self.v_requests, 8)
        self.e_rps = self._labeled_entry(row1, '目标 RPS', self.v_rps, 7)
        row2 = ttk.Frame(fields, style='Card.TFrame')
        row2.pack(fill='x')
        self.e_think = self._labeled_entry(row2, '思考均值(秒)', self.v_think, 6)
        dist_wrap = ttk.Frame(row2, style='Card.TFrame')
        dist_wrap.pack(side='left', padx=(0, 14))
        ttk.Label(dist_wrap, text='思考分布', style='Card.TLabel').pack(side='left', padx=(0, 5))
        self.cb_think_dist = ttk.Combobox(
            dist_wrap, textvariable=self.v_think_dist, state='readonly', width=16,
            values=[label for _, label in self.THINK_DISTS])
        self.cb_think_dist.pack(side='left')
        self.e_client_procs = self._labeled_entry(row2, '发压进程', self.v_client_procs, 4)
        ttk.Label(row2, text='（rps / auto 生效；WS 模式并发用户=连接数）',
                  style='Muted.TLabel').pack(side='left', padx=(4, 0))

    def _build_tab_traffic(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        traffic = ttk.LabelFrame(tab, text='流量与节奏', style='Card.TLabelframe')
        traffic.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        traffic.columnconfigure(2, weight=1)
        ttk.Radiobutton(traffic, text='页面行为流（真实，推荐）', value='journeys',
                        variable=self.v_traffic, command=self._apply_traffic_state,
                        style='Card.TRadiobutton').grid(row=0, column=0, sticky='w', padx=(0, 12))
        ttk.Radiobutton(traffic, text='接口权重文件', value='weights',
                        variable=self.v_traffic, command=self._apply_traffic_state,
                        style='Card.TRadiobutton').grid(row=0, column=1, sticky='w', padx=(0, 8))
        self.e_weights = ttk.Entry(traffic, textvariable=self.v_weights)
        self.e_weights.grid(row=0, column=2, sticky='ew', padx=(0, 6))
        self.btn_weights = ttk.Button(traffic, text='浏览…', command=self._browse_weights)
        self.btn_weights.grid(row=0, column=3, sticky='e')
        log_row = ttk.Frame(traffic, style='Card.TFrame')
        log_row.grid(row=1, column=0, columnspan=4, sticky='w', pady=(10, 0))
        self.cb_learn = ttk.Checkbutton(
            log_row, text='从网络日志学习真实流量（近', variable=self.v_learn_logs,
            command=self._apply_traffic_state, style='Card.TCheckbutton')
        self.cb_learn.pack(side='left')
        self.e_log_days = ttk.Entry(log_row, textvariable=self.v_log_days, width=5)
        self.e_log_days.pack(side='left', padx=6)
        ttk.Label(log_row, text='天，最多', style='Card.TLabel').pack(side='left')
        self.e_log_rows = ttk.Entry(log_row, textvariable=self.v_log_rows, width=7)
        self.e_log_rows.pack(side='left', padx=6)
        ttk.Label(log_row, text='条）', style='Card.TLabel').pack(side='left')
        ttk.Label(traffic, text='勾选学习 = 按浏览器访问占比重排接口权重；「分析网络日志」= 生成分析报告（天数/行数共用）',
                  style='Muted.TLabel', wraplength=980, justify='left').grid(
            row=2, column=0, columnspan=4, sticky='w', pady=(6, 0))

        phase_frame = ttk.LabelFrame(
            tab, text='多阶段压力曲线（可选，仅按时长 / 固定 RPS 模式生效）', style='Card.TLabelframe')
        phase_frame.grid(row=1, column=0, sticky='ew')
        phase_frame.columnconfigure(0, weight=1)
        self.phase_tree = ttk.Treeview(
            phase_frame, columns=('name', 'seconds', 'from', 'to'), show='headings', height=3)
        for col, text, width in (
                ('name', '阶段', 170), ('seconds', '秒数', 80),
                ('from', '起始倍率', 90), ('to', '结束倍率', 90)):
            self.phase_tree.heading(col, text=text)
            self.phase_tree.column(col, width=width, anchor='center' if col != 'name' else 'w')
        self.phase_tree.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        phase_btns = ttk.Frame(phase_frame, style='Card.TFrame')
        phase_btns.grid(row=0, column=1, sticky='n')
        self.btn_phase_del = ttk.Button(phase_btns, text='删除选中', command=self._delete_phase)
        self.btn_phase_del.pack(fill='x', pady=(0, 4))
        self.btn_phase_sample = ttk.Button(phase_btns, text='填入示例', command=self._sample_phases)
        self.btn_phase_sample.pack(fill='x')
        phase_add = ttk.Frame(phase_frame, style='Card.TFrame')
        phase_add.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        ttk.Label(phase_add, text='名称', style='Card.TLabel').pack(side='left')
        self.e_p_name = ttk.Entry(phase_add, textvariable=self.v_p_name, width=12)
        self.e_p_name.pack(side='left', padx=(4, 10))
        ttk.Label(phase_add, text='秒数', style='Card.TLabel').pack(side='left')
        self.e_p_seconds = ttk.Entry(phase_add, textvariable=self.v_p_seconds, width=7)
        self.e_p_seconds.pack(side='left', padx=(4, 10))
        ttk.Label(phase_add, text='起始倍率', style='Card.TLabel').pack(side='left')
        self.e_p_from = ttk.Entry(phase_add, textvariable=self.v_p_from, width=6)
        self.e_p_from.pack(side='left', padx=(4, 10))
        ttk.Label(phase_add, text='结束倍率', style='Card.TLabel').pack(side='left')
        self.e_p_to = ttk.Entry(phase_add, textvariable=self.v_p_to, width=6)
        self.e_p_to.pack(side='left', padx=(4, 10))
        self.btn_phase_add = ttk.Button(phase_add, text='添加阶段', command=self._add_phase)
        self.btn_phase_add.pack(side='left')
        self.phase_input_widgets = [
            self.e_p_name, self.e_p_seconds, self.e_p_from, self.e_p_to, self.btn_phase_add]
        self.lbl_phase_note = ttk.Label(phase_frame, text='', style='Muted.TLabel')
        self.lbl_phase_note.grid(row=2, column=0, columnspan=2, sticky='w', pady=(6, 0))

    def _build_tab_auto(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        auto_frame = ttk.LabelFrame(
            tab, text='自动容量探测（预热 → 逐档升压粗扫 → 临界细化 → 上限复测）',
            style='Card.TLabelframe')
        auto_frame.grid(row=0, column=0, sticky='ew')
        auto_frame.columnconfigure(0, weight=1)
        dim_row = ttk.Frame(auto_frame, style='Card.TFrame')
        dim_row.grid(row=0, column=0, sticky='w', pady=(0, 10))
        ttk.Label(dim_row, text='加压方式', style='Card.TLabel').pack(side='left', padx=(0, 6))
        self.cb_auto_dim = ttk.Combobox(
            dim_row, textvariable=self.v_auto_dim, state='readonly', width=22,
            values=[label for _, label in self.auto_dims])
        self.cb_auto_dim.pack(side='left')
        self.cb_auto_confirm = ttk.Checkbutton(
            dim_row, text='上限档复测确认', variable=self.v_auto_confirm,
            style='Card.TCheckbutton')
        self.cb_auto_confirm.pack(side='left', padx=(16, 0))
        grid = ttk.Frame(auto_frame, style='Card.TFrame')
        grid.grid(row=1, column=0, sticky='ew')
        self.auto_entries = []
        specs = (
            ('起始档位', self.v_auto_start, 7), ('每档倍率', self.v_auto_factor, 7),
            ('最高档位', self.v_auto_max, 7), ('每档秒数', self.v_auto_step, 7),
            ('细化次数', self.v_auto_refine, 6), ('预热秒数', self.v_auto_warmup, 6),
            ('P95阈值(空=自动)', self.v_slo_p95, 8), ('错误率阈值(%)', self.v_slo_err, 7),
        )
        for index, (label, var, width) in enumerate(specs):
            entry = self._grid_labeled_entry(grid, label, var, width, index // 4, index % 4)
            self.auto_entries.append(entry)
        ttk.Label(auto_frame, style='Muted.TLabel', wraplength=980, justify='left',
                  text='加压方式=目标 RPS：上方「并发用户」作 worker 上限；加压方式=并发用户：'
                       '按上方并发/思考时间跑真实页面行为流，起始/最高档位即用户数；'
                       'P95 阈值留空则按基线 P95×3（≥200ms）自动推导').grid(
            row=2, column=0, sticky='w', pady=(8, 0))

    def _build_tab_advanced(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        adv = ttk.LabelFrame(tab, text='多账号 / 静态资源 / WebSocket / 写路径',
                             style='Card.TLabelframe')
        adv.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        adv.columnconfigure(1, weight=1)
        ttk.Label(adv, text='账号池文件', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(adv, textvariable=self.v_accounts).grid(
            row=0, column=1, sticky='ew', padx=(0, 6), pady=(0, 7))
        ttk.Button(adv, text='浏览…', command=self._browse_accounts).grid(
            row=0, column=2, sticky='e', pady=(0, 7))
        ttk.Label(adv, text='静态资源路径', style='Card.TLabel').grid(
            row=1, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(adv, textvariable=self.v_static_paths).grid(
            row=1, column=1, columnspan=2, sticky='ew', pady=(0, 7))
        ttk.Label(adv, text='WS 路径', style='Card.TLabel').grid(
            row=2, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(adv, textvariable=self.v_ws_path, width=36).grid(
            row=2, column=1, sticky='w', pady=(0, 7))
        ttk.Label(adv, text='/ws/notifications（WebSocket 模式）', style='Muted.TLabel').grid(
            row=2, column=2, sticky='w', pady=(0, 7))
        opts = ttk.Frame(adv, style='Card.TFrame')
        opts.grid(row=3, column=0, columnspan=3, sticky='w', pady=(2, 0))
        ttk.Checkbutton(opts, text='开启写路径（股票资金账户 CRUD，自动清理）',
                        variable=self.v_writes, style='Card.TCheckbutton').pack(
            side='left', padx=(0, 18))
        ttk.Checkbutton(opts, text='报告匿名化（隐藏账号/用户名）', variable=self.v_anonymize,
                        style='Card.TCheckbutton').pack(side='left')

        output = ttk.LabelFrame(tab, text='输出与报告', style='Card.TLabelframe')
        output.grid(row=1, column=0, sticky='ew')
        output.columnconfigure(1, weight=1)
        ttk.Label(output, text='报告目录', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(output, textvariable=self.v_report_dir).grid(
            row=0, column=1, sticky='ew', pady=(0, 7))
        ttk.Button(output, text='浏览…', command=self._browse_report_dir).grid(
            row=0, column=2, padx=(6, 0), pady=(0, 7))
        checks = ttk.Frame(output, style='Card.TFrame')
        checks.grid(row=1, column=0, columnspan=3, sticky='w')
        ttk.Checkbutton(checks, text='生成 HTML 报告', variable=self.v_html,
                        style='Card.TCheckbutton').pack(side='left', padx=(0, 18))
        ttk.Checkbutton(checks, text='与上次同模式报告对比', variable=self.v_compare,
                        style='Card.TCheckbutton').pack(side='left')

    def _labeled_entry(self, parent, label, var, width):
        wrap = self.ttk.Frame(parent, style='Card.TFrame')
        wrap.pack(side='left', padx=(0, 14))
        self.ttk.Label(wrap, text=label, style='Card.TLabel').pack(side='left', padx=(0, 5))
        entry = self.ttk.Entry(wrap, textvariable=var, width=width)
        entry.pack(side='left')
        return entry

    def _grid_labeled_entry(self, parent, label, var, width, row, col):
        wrap = self.ttk.Frame(parent, style='Card.TFrame')
        wrap.grid(row=row, column=col, sticky='w', padx=(0, 20), pady=(0, 8))
        self.ttk.Label(wrap, text=label, style='Card.TLabel').pack(side='left', padx=(0, 5))
        entry = self.ttk.Entry(wrap, textvariable=var, width=width)
        entry.pack(side='left')
        return entry

    @staticmethod
    def _set_enabled(widget, enabled: bool):
        try:
            widget.configure(state='normal' if enabled else 'disabled')
        except Exception:
            pass

    # ------------------------------------------------------------ 状态切换
    def _apply_mode_state(self, *args):
        mode = self.v_mode.get()
        auto = mode == 'auto'
        has_phases = bool(self.phases)
        phases_ok = mode in ('duration', 'rps')
        self._set_enabled(self.e_duration, mode in ('duration', 'rps', 'ws') and not has_phases)
        self._set_enabled(self.e_requests, mode == 'requests')
        self._set_enabled(self.e_rps, mode == 'rps')
        think_ok = mode in ('duration', 'requests')
        self._set_enabled(self.e_think, think_ok)
        try:
            self.cb_think_dist.configure(state='readonly' if think_ok else 'disabled')
        except Exception:
            pass
        for entry in self.auto_entries:
            self._set_enabled(entry, auto)
        self._set_enabled(self.e_client_procs, mode in ('rps', 'auto'))
        try:
            self.cb_auto_dim.configure(state='readonly' if auto else 'disabled')
        except Exception:
            pass
        phase_state = phases_ok
        for widget in self.phase_input_widgets:
            self._set_enabled(widget, phase_state)
        self._set_enabled(self.btn_phase_del, phase_state)
        self._set_enabled(self.btn_phase_sample, phase_state)
        if not phases_ok:
            self.lbl_phase_note.configure(text='当前模式不使用阶段曲线（仅按时长 / 固定 RPS 模式生效）')
        elif has_phases:
            total = sum(float(p['seconds']) for p in self.phases)
            self.lbl_phase_note.configure(
                text=f'已设置 {len(self.phases)} 个阶段，总时长 {_fmt_num(total)}s（持续秒数不生效）')
        else:
            self.lbl_phase_note.configure(
                text='未设置阶段：按「持续秒数」稳态压测；倍率相对基准并发 / 基准 RPS（如 0-1 渐增）')

    def _apply_traffic_state(self, *args):
        weights_mode = self.v_traffic.get() == 'weights'
        self._set_enabled(self.e_weights, weights_mode)
        self._set_enabled(self.btn_weights, weights_mode)
        try:
            self.cb_learn.configure(state='disabled' if weights_mode else 'normal')
        except Exception:
            pass
        learn_on = (not weights_mode) and bool(self.v_learn_logs.get())
        self._set_enabled(self.e_log_days, True)
        self._set_enabled(self.e_log_rows, True)

    # ------------------------------------------------------------ 阶段编辑
    def _refresh_phase_tree(self):
        tree = self.phase_tree
        for item in tree.get_children():
            tree.delete(item)
        for phase in self.phases:
            tree.insert('', 'end', values=(
                phase['name'], _fmt_num(float(phase['seconds'])),
                _fmt_num(float(phase['from'])), _fmt_num(float(phase['to']))))

    def _add_phase(self):
        name = self.v_p_name.get().strip() or f'阶段{len(self.phases) + 1}'
        raw_seconds = self.v_p_seconds.get().strip()
        try:
            seconds = float(raw_seconds)
            if seconds <= 0:
                raise ValueError
        except ValueError:
            self.messagebox.showwarning('参数有误', '阶段秒数必须是大于 0 的数字')
            return
        try:
            start = float(self.v_p_from.get().strip() or 0)
            end = float(self.v_p_to.get().strip() or start)
            if start < 0 or end < 0:
                raise ValueError
        except ValueError:
            self.messagebox.showwarning('参数有误', '起始/结束倍率必须是非负数字')
            return
        self.phases.append({'name': name, 'seconds': seconds, 'from': start, 'to': end})
        self.v_p_name.set('')
        self.v_p_seconds.set('')
        self.v_p_from.set('0')
        self.v_p_to.set('1')
        self._refresh_phase_tree()
        self._apply_mode_state()

    def _delete_phase(self):
        selection = self.phase_tree.selection()
        if not selection:
            return
        rows = list(self.phase_tree.get_children())
        indexes = sorted((rows.index(item) for item in selection), reverse=True)
        for index in indexes:
            if 0 <= index < len(self.phases):
                self.phases.pop(index)
        self._refresh_phase_tree()
        self._apply_mode_state()

    def _sample_phases(self):
        try:
            self.phases = self.core.parse_phases(SAMPLE_PHASES)
        except ValueError as exc:
            self.messagebox.showerror('示例无效', str(exc))
            return
        self._refresh_phase_tree()
        self._apply_mode_state()

    # ------------------------------------------------------------ 文件选择
    def _browse_weights(self):
        path = self.filedialog.askopenfilename(
            title='选择接口权重 JSON', filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if path:
            self.v_weights.set(path)
            self.v_traffic.set('weights')
            self._apply_traffic_state()

    def _browse_report_dir(self):
        path = self.filedialog.askdirectory(
            title='选择报告目录', initialdir=self.v_report_dir.get() or '.')
        if path:
            self.v_report_dir.set(path)

    def _browse_accounts(self):
        path = self.filedialog.askopenfilename(
            title='选择账号池 JSON', filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if path:
            self.v_accounts.set(path)

    # ------------------------------------------------------------ 开始 / 停止
    def _collect_args(self) -> types.SimpleNamespace:
        def num(var, label, cast=float, allow_empty=False):
            raw = var.get().strip()
            if raw == '':
                if allow_empty:
                    return None
                raise ValueError(f'「{label}」不能为空')
            try:
                return cast(raw)
            except ValueError:
                raise ValueError(f'「{label}」必须是数字：{raw}') from None

        mode = self.v_mode.get()
        base_url = self.v_base_url.get().strip()
        username = self.v_username.get().strip()
        password = self.v_password.get()
        if not base_url or not username or not password:
            raise ValueError('目标网址、账号、密码都必须填写')
        cid_raw = self.v_cid.get().strip()
        cid = None
        if cid_raw:
            try:
                cid = int(cid_raw)
            except ValueError:
                raise ValueError('「比赛 ID」必须是整数（或留空自动选择）') from None
        phases_spec = None
        if self.phases and mode in ('duration', 'rps'):
            phases_spec = self.core.format_phase_spec(self.phases)
        weights = self.v_weights.get().strip() if self.v_traffic.get() == 'weights' else ''
        if self.v_traffic.get() == 'weights' and not weights:
            raise ValueError('选择了「接口权重文件」但还没有选择文件')
        learn_days = None
        if self.v_traffic.get() != 'weights' and self.v_learn_logs.get():
            learn_days = num(self.v_log_days, '学习日志天数', int)
        args = types.SimpleNamespace(
            base_url=base_url,
            username=username,
            password=password,
            cid=cid,
            insecure=bool(self.v_insecure.get()),
            mode=mode,
            users=num(self.v_users, '并发用户', int),
            duration=num(self.v_duration, '持续秒数', float, allow_empty=True),
            requests=num(self.v_requests, '请求总数', int) if mode == 'requests' else None,
            rps=num(self.v_rps, '目标 RPS', float) if mode == 'rps' else None,
            think=num(self.v_think, '思考均值', float),
            think_dist=self.think_labels.get(self.v_think_dist.get(), 'lognormal'),
            timeout=num(self.v_timeout, '单请求超时', float),
            phases=phases_spec,
            weights=weights or None,
            journeys=None,
            profile=None,
            learn_logs=learn_days,
            log_max_rows=num(self.v_log_rows, '日志采样行数', int) if learn_days else 3000,
            profile_out=None,
            auto_start=num(self.v_auto_start, '起始 RPS', float),
            auto_factor=num(self.v_auto_factor, '每档倍率', float),
            auto_max=num(self.v_auto_max, '最高 RPS', float),
            auto_step_seconds=num(self.v_auto_step, '每档秒数', float),
            slo_p95=num(self.v_slo_p95, 'P95 阈值', float, allow_empty=True),
            slo_error_rate=num(self.v_slo_err, '错误率阈值', float),
            auto_dimension=self.auto_dim_labels.get(self.v_auto_dim.get(), 'rps'),
            auto_refine=num(self.v_auto_refine, '细化次数', int),
            auto_warmup_seconds=num(self.v_auto_warmup, '预热秒数', float),
            auto_confirm=bool(self.v_auto_confirm.get()),
            auto_baseline_seconds=2.0,
            client_procs=num(self.v_client_procs, '发压进程', int),
            accounts=self.v_accounts.get().strip() or None,
            static_paths=self.v_static_paths.get().strip() or None,
            ws_path=self.v_ws_path.get().strip() or '/ws/notifications',
            ws_url=None,
            writes=bool(self.v_writes.get()),
            write_ratio=0.1,
            anonymize=bool(self.v_anonymize.get()),
            baseline=None,
            no_compare=not bool(self.v_compare.get()),
            report_dir=self.v_report_dir.get().strip() or 'reports/loadtest',
            no_html=not bool(self.v_html.get()),
            fail_on_error=False,
            yes=True,
            no_save=True,
        )
        return args

    def _start(self):
        if self.running:
            return
        try:
            args = self._collect_args()
        except ValueError as exc:
            self.messagebox.showerror('参数有误', str(exc))
            return
        error = self.core.validate_args(args)
        if error:
            self.messagebox.showerror('参数有误', error)
            return
        try:
            self.core.save_run_config(
                args, self.core.DEFAULT_CONFIG, log=self._append_log, merge=True)
        except Exception:
            pass
        self._clear_log()
        self._append_log(f'目标：{args.base_url}　账号：{args.username}')
        for line in self.core.describe_plan(args):
            self._append_log(line)

        self.running = True
        self.live_holder = {}
        self.last_result = None
        self.report_paths = {}
        self.stop_event = threading.Event()
        self.btn_start.configure(state='disabled')
        self.btn_stop.configure(state='normal')
        self.btn_open.configure(state='disabled')
        self.btn_analyze.configure(state='disabled')
        self.progress.configure(value=0, maximum=100)
        self.lbl_status.configure(text='准备中…')
        self._reset_chart()
        run_queue: queue.Queue = queue.Queue()
        self.event_queue = run_queue

        def worker():
            reporter = GuiReporter(run_queue)
            try:
                session = self.core.prepare_session(args, reporter, self.stop_event)
                if self.stop_event.is_set():
                    run_queue.put(('done', {'cancelled': True}))
                    return
                result = self.core.run_loadtest(
                    session, args, reporter, self.stop_event, self.live_holder)
                info = self.core.finalize_run(session, args, result, reporter)
                run_queue.put(('done', info))
            except SystemExit as exc:
                run_queue.put(('error', str(exc) or '已终止'))
            except Exception:
                run_queue.put(('error', traceback.format_exc()))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def _start_analysis(self):
        """智能分析网络日志（复用连接区与流量区的天数/采样行数/报告目录设置）。"""
        if self.running:
            return
        base_url = self.v_base_url.get().strip()
        username = self.v_username.get().strip()
        password = self.v_password.get()
        if not base_url or not username or not password:
            self.messagebox.showerror('参数有误', '目标网址、账号、密码都必须填写')
            return
        try:
            days = int(self.v_log_days.get().strip() or 7)
            max_rows = int(self.v_log_rows.get().strip() or 3000)
            timeout = float(self.v_timeout.get().strip() or 60)
            cid_raw = self.v_cid.get().strip()
            cid = int(cid_raw) if cid_raw else None
        except ValueError:
            self.messagebox.showerror('参数有误', '日志天数 / 采样行数 / 超时 / 比赛 ID 必须是数字')
            return
        if days < 1 or max_rows < 20:
            self.messagebox.showerror('参数有误', '日志天数需 ≥ 1，采样行数需 ≥ 20')
            return
        args = types.SimpleNamespace(
            base_url=base_url, username=username, password=password, cid=cid,
            insecure=bool(self.v_insecure.get()), timeout=timeout,
            analyze_logs=days, analyze_max_rows=max_rows, slow_threshold_ms=1000.0,
            analyze_sample='uniform',
            anonymize=bool(self.v_anonymize.get()),
            report_dir=self.v_report_dir.get().strip() or 'reports/loadtest',
            no_html=not bool(self.v_html.get()))
        self._clear_log()
        self._append_log(
            f'开始分析近 {days} 天网络日志（目标 {base_url}，最多 {max_rows} 条）…')
        self.running = True
        self.last_result = None
        self.report_paths = {}
        self.stop_event = threading.Event()
        self.btn_start.configure(state='disabled')
        self.btn_analyze.configure(state='disabled')
        self.btn_stop.configure(state='normal')
        self.btn_open.configure(state='disabled')
        self.progress.configure(value=0, maximum=100)
        self.lbl_status.configure(text='日志分析中…')
        self._reset_chart()
        run_queue: queue.Queue = queue.Queue()
        self.event_queue = run_queue

        def worker():
            reporter = GuiReporter(run_queue)
            try:
                info = self.core.run_log_analysis(args, reporter, self.stop_event)
                run_queue.put(('done', info))
            except SystemExit as exc:
                message = str(exc) or '已终止'
                if message == '已取消分析':
                    run_queue.put(('done', {'cancelled': True}))
                else:
                    run_queue.put(('error', message))
            except Exception:
                run_queue.put(('error', traceback.format_exc()))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def _stop(self):
        if not self.running or self.stop_event is None:
            return
        self.stop_event.set()
        self.btn_stop.configure(state='disabled')
        self.lbl_status.configure(text='正在停止（等待在途请求结束）…')
        self._append_log('正在停止…')

    # ------------------------------------------------------------ 队列 / 界面刷新
    def _poll_queue(self):
        try:
            while True:
                event = self.event_queue.get_nowait()
                kind = event[0]
                if kind == 'log':
                    self._append_log(event[1])
                elif kind == 'progress':
                    _, current, total, detail, label = event
                    if total > 0:
                        self.progress.configure(maximum=total, value=min(current, total))
                    self.lbl_status.configure(text=f'{label}：{detail}')
                elif kind == 'progress_done':
                    if event[1]:
                        self.lbl_status.configure(text=event[1])
                elif kind == 'status':
                    pass
                elif kind == 'done':
                    self._on_done(event[1])
                elif kind == 'error':
                    self._on_error(event[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _load_analysis_suggestion(self):
        """从 logs_analysis_*.json 载入峰值 QPS / P95 建议，填入自动容量探测参数。"""
        if self.running:
            return
        path = self.filedialog.askopenfilename(
            title='选择日志分析报告（logs_analysis_*.json）',
            filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        data = self.core.load_analysis_json(path)
        if not data:
            self.messagebox.showerror('报告不可用', '不是有效的 logs_analysis_*.json 分析报告')
            return
        analysis = data.get('analysis') or {}
        cfg = data.get('config') or {}
        ov = analysis.get('overview') or {}
        latency = analysis.get('latency') or {}
        peak = ov.get('peak_minute') or {}
        if cfg.get('base_url'):
            self.v_base_url.set(str(cfg['base_url']))
        if cfg.get('username'):
            self.v_username.set(str(cfg['username']))
        if cfg.get('cid') is not None:
            self.v_cid.set(str(cfg['cid']))
        self.v_mode.set('auto')
        self.v_auto_dim.set(self.auto_dim_keys['rps'])
        peak_qps = float(peak.get('qps') or 0)
        start = max(1, int(round(peak_qps / 2.0))) if peak_qps >= 2 else 1
        target_max = max(10, int(math.ceil(peak_qps * 2))) if peak_qps > 0 else 100
        self.v_auto_start.set(str(start))
        self.v_auto_max.set(str(target_max))
        if float(latency.get('p95') or 0) > 0:
            self.v_slo_p95.set(str(max(200, int(math.ceil(float(latency['p95']))))))
        self._apply_mode_state()
        self._apply_traffic_state()
        self._append_log(
            f'已从分析报告载入建议：峰值分钟 {peak_qps:.1f} QPS，'
            f'P95 {float(latency.get("p95") or 0):.0f}ms → 模式=自动容量探测，'
            f'起始 {start} RPS，最高 {target_max} RPS，P95 阈值 {self.v_slo_p95.get()}ms')
        self.lbl_status.configure(text='已载入日志分析建议，填好密码后点击「开始压测」')

    def _on_done(self, info):
        self.running = False
        self.btn_start.configure(state='normal')
        self.btn_analyze.configure(state='normal')
        self.btn_stop.configure(state='disabled')
        if not isinstance(info, dict) or info.get('cancelled'):
            self.lbl_status.configure(text='已停止')
            self._append_log('已停止')
            return
        self.last_result = info
        self.report_paths = info.get('paths') or {}
        self.progress.configure(value=self.progress['maximum'])
        if info.get('kind') == 'analyze':
            self.lbl_status.configure(
                text=f'分析完成：{info.get("analysis", {}).get("samples", 0)} 条样本')
            if self.report_paths.get('markdown') or self.report_paths.get('html'):
                self.btn_open.configure(state='normal')
            self._append_log('日志分析完成')
            return
        self.lbl_status.configure(
            text=f'完成：{info.get("summary", {}).get("total", 0)} 请求')
        if self.report_paths.get('markdown') or self.report_paths.get('html'):
            self.btn_open.configure(state='normal')
        self._append_log('压测完成')

    def _on_error(self, message):
        self.running = False
        self.btn_start.configure(state='normal')
        self.btn_analyze.configure(state='normal')
        self.btn_stop.configure(state='disabled')
        self.lbl_status.configure(text='失败')
        text = str(message)
        self._append_log(f'[错误] {text}')
        self.messagebox.showerror('操作失败', text[:2000])

    def _poll_live(self):
        try:
            stats = self.live_holder.get('stats')
            if self.running and stats is not None:
                series = stats.live_series(window=90)
                self._last_series = series
                self._draw_live_chart(series)
        except Exception:
            pass
        self.root.after(400, self._poll_live)

    def _on_canvas_configure(self, event=None):
        try:
            if getattr(self, '_last_series', None):
                self._draw_live_chart(self._last_series)
            elif not self._chart_drawn:
                self._reset_chart()
        except Exception:
            pass

    def _reset_chart(self):
        self._last_series = []
        self._chart_drawn = False
        self._draw_chart_message('实时吞吐曲线（开始压测后显示）')

    def _draw_chart_message(self, text):
        canvas = self.canvas
        canvas.delete('all')
        w = max(canvas.winfo_width(), 240)
        h = max(canvas.winfo_height(), 100)
        canvas.create_text(w // 2, h // 2, text=text, fill='#94a3b8',
                           font=('Microsoft YaHei UI', 9))

    @staticmethod
    def _nice_axis_top(value: float) -> float:
        value = max(1.0, float(value))
        magnitude = 10 ** math.floor(math.log10(value))
        for mult in (1, 2, 2.5, 4, 5, 8, 10):
            top = mult * magnitude
            if top >= value * 1.05:
                return top
        return 10 * magnitude

    def _draw_live_chart(self, series):
        canvas = self.canvas
        canvas.delete('all')
        w = max(canvas.winfo_width(), 240)
        h = max(canvas.winfo_height(), 110)
        if not series:
            self._draw_chart_message('等待请求…')
            return
        left, right, top, bottom = 40, 12, 26, 22
        plot_w = max(60, w - left - right)
        plot_h = max(40, h - top - bottom)
        counts = [c for _, c, _ in series]
        max_count = max(counts) or 1
        y_max = self._nice_axis_top(max_count)
        canvas.create_text(left, 12, anchor='w', text='实时吞吐（每秒请求数，最近 90s）',
                           fill='#475569', font=('Microsoft YaHei UI', 9))
        recent_err = sum(e for _, _, e in series[-10:])
        if recent_err:
            canvas.create_text(w - right, 12, anchor='e', text=f'近 10s 错误 {recent_err}',
                               fill='#dc2626', font=('Microsoft YaHei UI', 9, 'bold'))
        for frac in (0.0, 0.5, 1.0):
            y = top + plot_h * (1 - frac)
            canvas.create_line(left, y, left + plot_w, y, fill='#eef2f7')
            canvas.create_text(left - 6, y, anchor='e', text=f'{y_max * frac:g}',
                               fill='#94a3b8', font=('Microsoft YaHei UI', 8))
        n = max(1, len(series))
        slot = plot_w / n
        bar_w = max(1.5, slot - 1.2)
        y_base = top + plot_h
        for index, (_, count, errors) in enumerate(series):
            x0 = left + index * slot
            bar_h = plot_h * min(1.0, count / y_max) if count else 0
            if bar_h > 0:
                canvas.create_rectangle(x0, y_base - bar_h, x0 + bar_w, y_base,
                                        fill='#3b82f6', outline='')
            if errors:
                err_h = max(2.0, plot_h * min(1.0, errors / y_max))
                canvas.create_rectangle(x0, y_base - err_h, x0 + bar_w, y_base,
                                        fill='#ef4444', outline='')
        canvas.create_line(left, y_base, left + plot_w, y_base, fill='#cbd5e1')
        canvas.create_text(left + plot_w, y_base + 10, anchor='se',
                           text=f'峰值 {max_count}/s', fill='#64748b',
                           font=('Microsoft YaHei UI', 8))
        self._chart_drawn = True

    # ------------------------------------------------------------ 日志 / 报告
    def _append_log(self, message):
        self.root.after(0, self._append_log_main, str(message))

    def _append_log_main(self, message):
        text = self.log_text
        text.configure(state='normal')
        text.insert('end', message + '\n')
        text.see('end')
        text.configure(state='disabled')

    def _clear_log(self):
        text = self.log_text
        text.configure(state='normal')
        text.delete('1.0', 'end')
        text.configure(state='disabled')

    def _open_report(self):
        paths = self.report_paths or {}
        target = paths.get('html') or paths.get('markdown') or paths.get('dir')
        if not target:
            return
        try:
            if hasattr(os, 'startfile'):
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                import webbrowser
                webbrowser.open(Path(target).resolve().as_uri())
        except Exception as exc:
            self.messagebox.showwarning('打开报告失败', str(exc))

    def _on_close(self):
        if self.running:
            if not self.messagebox.askokcancel('退出', '压测进行中，确定停止并退出？'):
                return
            if self.stop_event is not None:
                self.stop_event.set()
        self.root.destroy()

    def mainloop(self):
        self.root.mainloop()
