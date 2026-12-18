#!/usr/bin/env python3
"""loadtest 自测（标准库 unittest，不依赖 Django）：纯逻辑 + 本地模拟服务端端到端。"""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loadtest as lt  # noqa: E402


class ListReporter:
    def __init__(self):
        self.logs: list[str] = []

    def log(self, message: str = '') -> None:
        self.logs.append(str(message))

    def progress(self, *args, **kwargs) -> None:
        pass

    def finish_progress(self, detail: str = '') -> None:
        pass

    def status(self, info: dict) -> None:
        pass


# ---------------------------------------------------------------- 模拟服务端
def _log_row(path, ua='Mozilla/5.0 (Windows NT 10.0) Chrome/122.0 Safari/537.36',
             user_id=2, username='stu', status=200, duration=20, method='GET'):
    return {
        'id': 1, 'traceId': 'trace', 'occurredAt': '2026-12-17T10:00:00+08:00',
        'method': method, 'path': path, 'query': '', 'status': status,
        'durationMs': duration, 'ip': '127.0.0.1', 'userId': user_id,
        'username': username, 'competitionId': 1,
        'deviceSnapshot': {'ua': ua, 'os': 'Windows 10/11', 'browser': 'Chrome',
                           'screen': '1920x1080', 'ip': '127.0.0.1'},
    }


DEFAULT_LOG_ROWS = [
    _log_row('/api/competitions/1/contracts', duration=15),
    _log_row('/api/competitions/1/contracts', duration=25),
    _log_row('/api/competitions/1/contracts', duration=35),
    _log_row('/api/competitions/1/stock/stocks', duration=40),
    _log_row('/api/competitions/1/contracts', ua='Mozilla/5.0 BCM-LoadTest/2.0', user_id=1,
             username='admin'),
    _log_row('/api/health'),
    _log_row('/api/competitions/1/contracts', ua=''),
    _log_row('/api/auth/login', method='POST'),
    _log_row('/api/competitions/1/contracts', status=500),
]


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def _send(self, status, payload):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        if length:
            self.rfile.read(length)
        if self.path == '/api/auth/login':
            self._send(200, {'access': 'mock-token',
                             'user': {'username': 'admin', 'isSuperuser': True}})
        else:
            self._send(404, {'detail': 'not found'})

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        self.server.requests.append(path)
        if self.server.fail_after is not None:
            self.server.served += 1
            if self.server.served > self.server.fail_after:
                return self._send(503, {'detail': 'simulated overload'})
        if path == '/api/competitions':
            return self._send(200, {'items': [{'id': 1, 'status': 'PACKAGE_IMPORTED'}]})
        if path == '/api/competitions/1/companies':
            return self._send(200, {'items': [{'id': 11}]})
        if path == '/api/competitions/1/contracts':
            return self._send(200, {'items': [{'id': 22}]})
        if path == '/api/competitions/1/regions':
            return self._send(200, [{'id': 33}])
        if path == '/api/competitions/1/fiscal-years':
            return self._send(200, [{'id': 44}])
        if path == '/api/competitions/1/stock/stocks':
            return self._send(200, {'items': [{'code': 'S001'}]})
        if path == '/api/competitions/1/teams':
            return self._send(200, {'items': [{'id': 55}]})
        if path == '/api/logs/network':
            return self._handle_logs(query)
        if path == '/api/users':
            return self._send(200, {'items': [
                {'id': 1, 'username': 'admin', 'isSuperuser': True, 'memberships': []},
                {'id': 2, 'username': 'stu', 'isSuperuser': False,
                 'memberships': [{'competitionId': 1, 'identity': 'PLAYER',
                                  'managedCompanies': []}]},
            ], 'total': 2})
        return self._send(200, {'ok': True})

    def _handle_logs(self, query):
        items = list(self.server.log_rows)
        if (query.get('hasUa') or [''])[0].lower() in ('1', 'true', 'yes'):
            items = [r for r in items if (r.get('deviceSnapshot') or {}).get('ua')]
        exclude = (query.get('excludeUa') or [''])[0]
        if exclude:
            items = [r for r in items
                     if exclude.lower() not in
                     ((r.get('deviceSnapshot') or {}).get('ua') or '').lower()]
        limit = min(int((query.get('limit') or ['50'])[0] or 50), 200)
        offset = max(0, int((query.get('offset') or ['0'])[0] or 0))
        rows = items[offset:offset + limit]
        self._send(200, {'items': rows, 'total': len(items)})


def parse_args(base_url: str, *argv: str):
    parser = lt.build_parser()
    args = parser.parse_args([
        '--base-url', base_url, '--username', 'admin', '--password', 'pw',
        '--yes', '--no-save', *argv,
    ])
    lt.prompt_if_missing(args)
    error = lt.validate_args(args)
    if error:
        raise AssertionError(error)
    return args


# ---------------------------------------------------------------- 纯逻辑测试
class CoreHelperTests(unittest.TestCase):
    def test_parse_and_format_phases_roundtrip(self):
        spec = '渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3'
        phases = lt.parse_phases(spec)
        self.assertEqual([p['name'] for p in phases], ['渐增', '稳态', '突发', '回落'])
        self.assertEqual(phases[0]['seconds'], 20.0)
        self.assertEqual(phases[0]['from'], 0.0)
        self.assertEqual(phases[0]['to'], 1.0)
        self.assertEqual(phases[2]['from'], 1.5)
        self.assertEqual(lt.format_phase_spec(phases), spec)

    def test_parse_phases_accepts_short_forms(self):
        phases = lt.parse_phases('10:1-2; 高峰：5：2')
        self.assertEqual(phases[0]['name'], '阶段1')
        self.assertEqual(phases[0]['from'], 1.0)
        self.assertEqual(phases[1]['name'], '高峰')
        self.assertEqual(phases[1]['to'], 2.0)

    def test_parse_phases_invalid(self):
        for bad in ('渐增', '渐增:0:1', '渐增:-5:1', '渐增:10:abc', '渐增:10:1-2-3'):
            with self.assertRaises(ValueError):
                lt.parse_phases(bad)

    def test_phase_plan(self):
        phases = lt.parse_phases('渐增:20:0-1,稳态:60:1,回落:20:1-0.3')
        plan = lt.PhasePlan.from_parts(phases, None)
        self.assertAlmostEqual(plan.total_seconds, 100.0)
        self.assertAlmostEqual(plan.max_factor, 1.0)
        self.assertEqual(plan.factor_at(10), ('渐增', 0.5))
        self.assertEqual(plan.factor_at(30), ('稳态', 1.0))
        self.assertAlmostEqual(plan.factor_at(90)[1], 0.65)
        self.assertEqual(plan.factor_at(200), ('回落', 0.3))
        self.assertEqual(plan.active_users(10, 5), 2)
        self.assertEqual(plan.active_users(10, 30), 10)
        self.assertAlmostEqual(plan.integral(), 10 + 60 + 13)
        steady = lt.PhasePlan.from_parts(None, 30)
        self.assertAlmostEqual(steady.total_seconds, 30.0)
        self.assertEqual(steady.active_users(7, 10), 7)
        self.assertEqual(len(steady.to_config()), 1)

    def test_normalize_path(self):
        self.assertEqual(
            lt.normalize_path('/api/competitions/62/contracts?page=1'),
            '/api/competitions/{id}/contracts')
        self.assertEqual(
            lt.normalize_path('/api/competitions/62/stock/stocks/S001/candles'),
            '/api/competitions/{id}/stock/stocks/{code}/candles')
        self.assertEqual(
            lt.normalize_path('/api/competitions/62/stock/stocks'),
            '/api/competitions/{id}/stock/stocks')
        self.assertEqual(lt.normalize_path('/api/logs/network'), '/api/logs/network')

    def test_sample_think(self):
        self.assertEqual(lt.sample_think(0, 0.8, 'lognormal'), 0.0)
        self.assertEqual(lt.sample_think(2.0, 0.8, 'fixed'), 2.0)
        values = [lt.sample_think(2.0, 0.8, 'lognormal') for _ in range(4000)]
        self.assertAlmostEqual(statistics.mean(values), 2.0, delta=0.15)
        self.assertGreater(max(values), 4.0)
        self.assertTrue(all(0 <= v <= 2.0 * (1 + 6 * 0.8) + 1e-6 for v in values))
        uniform = [lt.sample_think(2.0, 0.8, 'uniform') for _ in range(500)]
        self.assertTrue(all(1.4 - 1e-9 <= v <= 2.6 + 1e-9 for v in uniform))

    def test_build_default_journeys(self):
        endpoints = lt.build_endpoints(1, {
            'company_id': 11, 'contract_id': 22, 'region_id': 33,
            'fiscal_id': 44, 'stock_code': 'S001', 'team_id': 55,
        })
        journeys = lt.build_default_journeys(endpoints)
        self.assertGreaterEqual(len(journeys), 10)
        covered = {label for j in journeys for label in j.requests}
        self.assertNotIn('健康检查', covered)
        all_labels = {e['label'] for e in endpoints}
        self.assertEqual(covered, all_labels - {'健康检查'})
        weights = lt.derive_endpoint_weights(journeys, endpoints)
        self.assertGreater(sum(weights), 0)
        by_label = {e['label']: w for e, w in zip(endpoints, weights)}
        self.assertEqual(by_label['健康检查'], 0.0)

    def test_custom_journeys_file(self):
        endpoints = lt.build_endpoints(1, {})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'journeys.json')
            Path(path).write_text(json.dumps({
                'journeys': [
                    {'label': '看盘', 'weight': 5, 'think': 0.5, 'requests': ['股票行情', '不存在的接口']},
                    {'label': '空的', 'weight': 1, 'requests': ['不存在的接口2']},
                ],
            }, ensure_ascii=False), encoding='utf-8')
            journeys = lt.load_journeys_file(path, endpoints)
        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0].label, '看盘')
        self.assertEqual(journeys[0].requests, ['股票行情'])
        self.assertEqual(journeys[0].think, 0.5)

    def test_apply_profile_to_traffic(self):
        endpoints = lt.build_endpoints(1, {})
        journeys = lt.build_default_journeys(endpoints)
        profile = {'paths': [
            {'method': 'GET', 'path': '/api/competitions/{id}/contracts', 'share': 0.5},
            {'method': 'GET', 'path': '/api/competitions/{id}/stock/stocks', 'share': 0.3},
            {'method': 'GET', 'path': '/api/unknown/pattern', 'share': 0.2},
        ]}
        weighted, ep_weights, matched = lt.apply_profile_to_traffic(journeys, endpoints, profile)
        labels = [j.label for j in weighted]
        self.assertIn('合同业务', labels)
        self.assertIn('股票看盘', labels)
        self.assertNotIn('日志审计', labels)
        self.assertGreaterEqual(matched, 2)
        self.assertGreater(sum(ep_weights), 0)
        none, _, matched0 = lt.apply_profile_to_traffic(
            journeys, endpoints, {'paths': [{'method': 'GET', 'path': '/nope', 'share': 1}]})
        self.assertIsNone(none)
        self.assertEqual(matched0, 0)

    def test_keep_log_row(self):
        self.assertTrue(lt._keep_log_row(_log_row('/api/competitions/1/contracts')))
        self.assertFalse(lt._keep_log_row(_log_row('/api/competitions/1/contracts', ua='')))
        self.assertFalse(lt._keep_log_row(_log_row('/api/competitions/1/contracts',
                                                  ua='Mozilla BCM-LoadTest/2.0')))
        self.assertFalse(lt._keep_log_row(_log_row('/api/competitions/1/contracts',
                                                  ua='curl/8.21.0')))
        self.assertFalse(lt._keep_log_row(_log_row('/api/health')))
        self.assertFalse(lt._keep_log_row(_log_row('/api/competitions/1/contracts', status=500)))
        self.assertFalse(lt._keep_log_row(_log_row('/api/competitions/1/contracts', method='POST')))

    def test_analyze_log_rows(self):
        def row(path, status=200, duration=20, method='GET', user_id=2, username='stu',
                occurred='2026-12-17T10:00:10+08:00', browser='Chrome', comp=1):
            return {
                'method': method, 'path': path, 'status': status, 'durationMs': duration,
                'occurredAt': occurred, 'userId': user_id, 'username': username,
                'competitionId': comp,
                'deviceSnapshot': {'ua': 'Mozilla/5.0 Chrome/122', 'browser': browser},
            }

        rows = [
            row('/api/competitions/1/contracts', duration=20, occurred='2026-12-17T10:00:05+08:00'),
            row('/api/competitions/1/contracts', duration=30, occurred='2026-12-17T10:00:20+08:00'),
            row('/api/competitions/1/contracts', duration=40, occurred='2026-12-17T10:01:20+08:00'),
            row('/api/competitions/1/contracts', duration=50, occurred='2026-12-17T10:01:40+08:00'),
            row('/api/competitions/1/contracts', status=500, duration=1500,
                occurred='2026-12-17T10:02:10+08:00'),
            row('/api/competitions/1/stock/stocks', duration=30, occurred='2026-12-17T10:02:20+08:00'),
            row('/api/competitions/1/stock/stocks', duration=40, user_id=1, username='admin',
                occurred='2026-12-17T10:02:30+08:00'),
            row('/api/competitions/1/contracts', duration=25, method='POST',
                occurred='2026-12-17T10:02:40+08:00'),
        ]
        analysis = lt.analyze_log_rows(
            rows, role_map={1: 'SUPERUSER', 2: 'PLAYER'}, days=7, scanned=10,
            truncated=True, slow_threshold_ms=1000)
        self.assertEqual(analysis['samples'], 8)
        self.assertTrue(analysis['truncated'])
        ov = analysis['overview']
        self.assertEqual(ov['total'], 8)
        self.assertEqual(ov['status_groups']['5xx'], 1)
        self.assertEqual(ov['write_count'], 1)
        self.assertEqual(ov['distinct_users'], 2)
        self.assertEqual(ov['roles']['PLAYER'], 0.875)
        self.assertEqual(ov['roles']['SUPERUSER'], 0.125)
        self.assertEqual(ov['peak_minute']['count'], 4)
        self.assertEqual(ov['peak_minute']['bucket'], '2026-12-17T10:02+08:00')
        self.assertEqual(len(analysis['hourly']), 1)
        self.assertEqual(analysis['hourly'][0]['count'], 8)
        self.assertEqual(analysis['hourly'][0]['e5xx'], 1)
        top = analysis['top_paths'][0]
        self.assertEqual(top['method'], 'GET')
        self.assertEqual(top['path'], '/api/competitions/{id}/contracts')
        self.assertEqual(top['count'], 5)
        self.assertEqual(top['e5xx'], 1)
        self.assertEqual(top['p95'], 1500.0)
        self.assertEqual(analysis['slow_paths'][0]['label'], 'GET /api/competitions/{id}/contracts')
        self.assertEqual(analysis['error_paths'][0]['e5xx'], 1)
        self.assertEqual(analysis['latency']['slow_count'], 1)
        titles = ' '.join(item['title'] for item in analysis['anomalies'])
        self.assertIn('5xx', titles)
        self.assertIn('P95 ≥ 500ms', titles)
        self.assertIn('慢请求', titles)
        self.assertEqual(analysis['anomalies'][0]['level'], '高')
        suggestions = '\n'.join(analysis['suggestions'])
        self.assertIn('--mode auto', suggestions)
        self.assertIn('--learn-logs 7', suggestions)
        self.assertIn('--analyze-max-rows', suggestions)
        # 健康样本：无异常
        clean_rows = [row(path, duration=10, occurred='2026-12-17T10:00:00+08:00')
                      for path in ('/api/a', '/api/b', '/api/c', '/api/d')]
        clean = lt.analyze_log_rows(clean_rows, role_map=None, days=1)
        self.assertEqual(len(clean['anomalies']), 1)
        self.assertEqual(clean['anomalies'][0]['title'], '未发现明显异常')
        self.assertEqual(clean['overview']['roles'], {})
        self.assertEqual(lt.analyze_log_rows([])['samples'], 0)

    def test_analyze_renders(self):
        analysis = lt.analyze_log_rows([
            {'method': 'GET', 'path': '/api/competitions/1/contracts', 'status': 200,
             'durationMs': 20, 'occurredAt': '2026-12-17T10:00:00+08:00', 'userId': 2,
             'username': 'stu', 'competitionId': 1,
             'deviceSnapshot': {'ua': 'Mozilla/5.0 Chrome/122', 'browser': 'Chrome'}},
        ], role_map={2: 'PLAYER'}, days=7)
        config = {'base_url': 'http://x', 'username': 'admin', 'role': '超级管理员',
                  'days': 7}
        md = lt.render_analysis_markdown(analysis, config)
        html = lt.render_analysis_html(analysis, config)
        for needle in ('# 网络日志分析报告', '## 关键发现', '## 概览', '## 慢接口',
                       '## 热点接口', '## 状态码分布', '## 建议'):
            self.assertIn(needle, md)
        self.assertIn('<svg', html)
        self.assertIn('每小时请求分布', html)
        self.assertIn('badge', html)

    def test_stats_timeline_and_steps(self):
        stats = lt.Stats()
        stats.started_at = 1000.0
        stats.ended_at = 1003.0
        stats.begin_step(0)
        stats.record('接口A', 10.0, 200, at=1000.2)
        stats.record('接口A', 30.0, 200, at=1000.8)
        stats.record('接口A', 50.0, 503, at=1001.4)
        stats.begin_step(1)
        stats.record('接口A', 5.0, 200, at=1002.0)
        summary = lt.summarize(stats)
        timeline = summary['timeline']
        self.assertEqual([t['count'] for t in timeline], [2, 1, 1])
        self.assertEqual(timeline[0]['p95'], 30.0)
        self.assertEqual(timeline[1]['errors'], 1)
        self.assertEqual(summary['total'], 4)
        self.assertEqual(summary['errors'], 1)
        step0 = stats.step_summary(0)
        step1 = stats.step_summary(1)
        self.assertEqual(step0['count'], 3)
        self.assertEqual(step0['errors'], 1)
        self.assertEqual(step1['count'], 1)
        self.assertEqual(step1['errors'], 0)

    def test_verdict_and_compare(self):
        def summary(qps=100, p95=120, errors=0, total=1000, statuses=None):
            return {
                'duration': 10.0, 'total': total, 'qps': qps,
                'errors': errors, 'error_rate': errors / total if total else 0,
                'p50': 40.0, 'p95': p95, 'p99': p95 * 1.5,
                'rows': [{'label': 'A', 'count': total, 'qps': qps, 'p50': 40,
                          'p95': p95, 'p99': p95 * 1.5, 'max': p95 * 2,
                          'errors': errors, 'statuses': statuses or {200: total}}],
                'timeline': [],
            }

        current = summary(qps=100, p95=200, errors=5, statuses={200: 995, 429: 5})
        base = {'config': {'mode': 'duration', 'users': 10, 'started_at': 't0'},
                'summary': summary(qps=120, p95=100)}
        compare = lt.compare_with_baseline(current, {'mode': 'duration', 'users': 20},
                                          None, base, 'base.json')
        states = {m['key']: m['state'] for m in compare['metrics']}
        self.assertEqual(states['qps'], 'worse')
        self.assertEqual(states['p95'], 'worse')
        self.assertEqual(states['error_rate'], 'worse')
        self.assertTrue(any('并发用户' in d for d in compare['config_diffs']))
        notes = lt.verdict(current, steps=[], compare=compare)
        self.assertTrue(any('429' in n for n in notes))
        self.assertTrue(any('较上次基线' in n for n in notes))
        steps = [
            {'target_rps': 20, 'qps': 20, 'p95': 50, 'passed': True, 'stop_reason': None},
            {'target_rps': 40, 'qps': 38, 'p95': 60, 'passed': True, 'stop_reason': None},
            {'target_rps': 80, 'qps': 60, 'p95': 1500, 'passed': False,
             'stop_reason': 'P95 1500ms 超过阈值 1000ms'},
        ]
        notes = lt.verdict(summary(), steps=steps)
        self.assertTrue(any('服务器性能上限约 40 RPS' in n for n in notes))
        self.assertTrue(any('建议日常按 ≤ 32 RPS' in n for n in notes))
        failed_first = [dict(steps[2], target_rps=10)]
        notes = lt.verdict(summary(), steps=failed_first)
        self.assertTrue(any('首档 10 RPS 即未通过' in n for n in notes))

    def test_capacity_summary_users_and_refine(self):
        steps = [
            {'kind': 'coarse', 'dimension': 'users', 'target_users': 10, 'target': 10,
             'qps': 30.0, 'p95': 40.0, 'passed': True, 'stop_reason': None},
            {'kind': 'coarse', 'dimension': 'users', 'target_users': 20, 'target': 20,
             'qps': 55.0, 'p95': 70.0, 'passed': True, 'stop_reason': None},
            {'kind': 'coarse', 'dimension': 'users', 'target_users': 40, 'target': 40,
             'qps': 56.0, 'p95': 90.0, 'passed': False,
             'stop_reason': '吞吐进入平台期（QPS 较上一档仅提升 1.8%）'},
            {'kind': 'refine', 'dimension': 'users', 'target_users': 30, 'target': 30,
             'qps': 58.0, 'p95': 85.0, 'passed': True, 'stop_reason': None},
            {'kind': 'refine', 'dimension': 'users', 'target_users': 35, 'target': 35,
             'qps': 57.0, 'p95': 110.0, 'passed': False,
             'stop_reason': 'P95 110ms 超过阈值 100ms'},
        ]
        cap = lt.capacity_summary(steps, {'mode': 'auto'})
        self.assertTrue(cap['supported'])
        self.assertEqual(cap['dimension'], 'users')
        self.assertEqual(cap['best_target'], 30)
        self.assertEqual(cap['limit_target'], 35)
        self.assertEqual(cap['safe_target'], 24)
        self.assertIn('延迟超出 SLO', cap['bottleneck'])
        self.assertEqual(lt.step_target_label(steps[-1]), '35 用户')
        notes = lt.verdict(
            {'duration': 1, 'total': 10, 'qps': 10, 'errors': 0, 'error_rate': 0,
             'p50': 1, 'p95': 2, 'p99': 3, 'rows': [], 'timeline': []},
            steps=steps, capacity=cap)
        self.assertTrue(any('服务器性能上限约 30 并发用户' in n for n in notes))
        self.assertTrue(any('下一档 35 并发用户 未通过' in n for n in notes))
        self.assertTrue(any('建议日常按 ≤ 24 并发用户' in n for n in notes))
        # 首档失败
        first_fail = [dict(steps[2], target_users=5)]
        cap_fail = lt.capacity_summary(first_fail, {'mode': 'auto'})
        self.assertFalse(cap_fail['supported'])
        self.assertIn('首档 5 并发用户 即未通过', cap_fail['reason'])

    def test_render_reports(self):
        config = {
            'version': '2.0', 'base_url': 'http://x', 'username': 'admin',
            'role': '超级管理员', 'cid': 1, 'started_at': '2026-12-17T10:00:00+08:00',
            'users': 10, 'think': 1.0, 'think_dist': 'lognormal', 'mode': 'duration',
            'requests': 0, 'rps': 0, 'duration': 30.0, 'traffic': '页面行为流（1 个动作）',
            'phases': lt.PhasePlan.steady(30).to_config(), 'auto': None, 'stopped': False,
        }
        summary = {
            'duration': 30.0, 'total': 300, 'qps': 10.0, 'errors': 0, 'error_rate': 0.0,
            'p50': 20.0, 'p95': 40.0, 'p99': 60.0,
            'rows': [{'label': '合同列表', 'count': 300, 'qps': 10.0, 'p50': 20.0,
                      'p95': 40.0, 'p99': 60.0, 'max': 80.0, 'errors': 0,
                      'statuses': {200: 300}}],
            'timeline': [
                {'t': 0, 'count': 10, 'qps': 10.0, 'errors': 0, 'p50': 20.0, 'p95': 40.0, 'p99': 60.0},
                {'t': 1, 'count': 0, 'qps': 0.0, 'errors': 0, 'p50': 0.0, 'p95': 0.0, 'p99': 0.0},
                {'t': 2, 'count': 12, 'qps': 12.0, 'errors': 1, 'p50': 22.0, 'p95': 45.0, 'p99': 66.0},
            ],
        }
        ctx = {
            'config': config, 'summary': summary,
            'steps': [{'target_rps': 10, 'qps': 10.0, 'p50': 20.0, 'p95': 40.0, 'p99': 60.0,
                       'error_rate': 0.0, 'passed': True, 'stop_reason': None, 'reached_max': True}],
            'journeys': [{'label': '合同业务', 'weight': 1.0, 'share': 1.0, 'think': 1.0,
                          'requests': ['合同列表', '合同类型']}],
            'endpoints': [{'label': '合同列表'}, {'label': '合同类型'}],
            'notes': ['整体 P95 = 40ms，处于健康区间（<200ms）。'],
            'capacity': {
                'dimension': 'rps', 'supported': True, 'best_target': 10,
                'best_qps': 10.0, 'best_p95': 40.0, 'limit_target': 20,
                'limit_reason': 'P95 1500ms 超过阈值 1000ms',
                'bottleneck': '延迟超出 SLO（响应变慢/排队）',
                'safe_target': 8.0, 'stages_total': 1, 'reached_max': False,
            },
            'compare': lt.compare_with_baseline(
                summary, config, None,
                {'config': {'mode': 'duration', 'started_at': 't0'},
                 'summary': dict(summary, qps=11.0, p95=36.0)}, 'base.json'),
        }
        md = lt.render_markdown(ctx)
        html = lt.render_html(ctx)
        for needle in ('# 压测报告', '## 阶梯结果', '## 容量探测结论', '## 流量模型',
                       '## 与上次对比', '阶段曲线', '约 10 RPS', '≤ 8 RPS'):
            self.assertIn(needle, md)
        self.assertIn('<svg', html)
        self.assertIn('吞吐时序图', html)
        self.assertIn('延迟时序图', html)
        self.assertIn('阶梯结果', html)
        self.assertIn('容量探测结论', html)
        self.assertIn('与上次对比', html)


# ---------------------------------------------------------------- 端到端（模拟服务端）
class MockServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), MockHandler)
        cls.server.daemon_threads = True
        cls.server.requests = []
        cls.server.log_rows = list(DEFAULT_LOG_ROWS)
        cls.server.fail_after = None
        cls.server.served = 0
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.log_rows = list(DEFAULT_LOG_ROWS)
        self.server.requests.clear()
        self.server.fail_after = None
        self.server.served = 0

    def _run(self, *argv, report_dir=None):
        tmp = None
        if report_dir is None:
            tmp = tempfile.TemporaryDirectory()
            report_dir = tmp.name
        args = parse_args(self.base_url, '--report-dir', report_dir, *argv)
        reporter = ListReporter()
        session = lt.prepare_session(args, reporter)
        result = lt.run_loadtest(session, args, reporter)
        info = lt.finalize_run(session, args, result, reporter)
        if tmp is not None:
            self.addCleanup(tmp.cleanup)
        return session, result, info, reporter

    def test_duration_with_phases_end_to_end(self):
        session, result, info, _ = self._run(
            '--mode', 'duration', '--users', '3', '--phases',
            '渐增:0.4:0-1,稳态:0.5:1', '--think', '0', '--think-dist', 'fixed',
            '--no-compare')
        summary = result['summary']
        self.assertGreater(summary['total'], 0)
        self.assertEqual(len(result['config']['phases']), 2)
        self.assertAlmostEqual(result['config']['duration'], 0.9)
        self.assertGreater(summary['duration'], 0.7)
        self.assertLess(summary['duration'], 3.0)
        self.assertTrue(result['timeline'])
        self.assertTrue(any(j['label'] == '股票看盘' for j in result['traffic_summary']))
        paths = info['paths']
        for key in ('markdown', 'html', 'json'):
            self.assertTrue(os.path.exists(paths[key]), key)
        saved = json.loads(Path(paths['json']).read_text(encoding='utf-8'))
        self.assertEqual(saved['config']['mode'], 'duration')
        self.assertEqual(len(saved['steps']), 0)
        self.assertIn('<svg', Path(paths['html']).read_text(encoding='utf-8'))

    def test_requests_mode(self):
        _, result, _, _ = self._run(
            '--mode', 'requests', '--users', '3', '--requests', '40',
            '--think', '0', '--think-dist', 'fixed', '--no-compare')
        self.assertEqual(result['summary']['total'], 40)

    def test_rps_mode(self):
        _, result, _, _ = self._run(
            '--mode', 'rps', '--rps', '25', '--duration', '0.6', '--users', '6',
            '--no-compare')
        total = result['summary']['total']
        self.assertGreater(total, 6)
        self.assertLess(total, 40)
        self.assertTrue(result['timeline'])

    def test_auto_mode_reaches_max(self):
        _, result, info, _ = self._run(
            '--mode', 'auto', '--users', '20', '--auto-start', '10',
            '--auto-factor', '2', '--auto-max', '40', '--auto-step-seconds', '0.35',
            '--auto-warmup-seconds', '0', '--auto-refine', '2',
            '--slo-p95', '5000', '--slo-error-rate', '10', '--no-compare')
        steps = result['steps']
        self.assertEqual([s['target_rps'] for s in steps], [10, 20, 40])
        self.assertTrue(all(s['passed'] for s in steps))
        self.assertTrue(all(s['kind'] == 'coarse' for s in steps))
        self.assertTrue(steps[-1].get('reached_max'))
        self.assertTrue(any('服务器性能上限约 40 RPS' in n for n in info['verdict']))
        self.assertTrue(info['capacity']['supported'])
        self.assertEqual(info['capacity']['best_target'], 40)
        self.assertTrue(info['capacity']['reached_max'])
        saved = json.loads(Path(info['paths']['json']).read_text(encoding='utf-8'))
        self.assertEqual(len(saved['steps']), 3)
        self.assertEqual(saved['capacity']['best_target'], 40)
        md = Path(info['paths']['markdown']).read_text(encoding='utf-8')
        self.assertIn('## 容量探测结论', md)
        self.assertIn('容量探测', md)

    def test_auto_mode_stops_on_threshold(self):
        _, result, info, _ = self._run(
            '--mode', 'auto', '--users', '10', '--auto-start', '10',
            '--auto-factor', '2', '--auto-max', '80', '--auto-step-seconds', '0.35',
            '--auto-warmup-seconds', '0', '--slo-p95', '0.0001', '--slo-error-rate', '10',
            '--no-compare')
        steps = result['steps']
        self.assertEqual(len(steps), 1)
        self.assertFalse(steps[0]['passed'])
        self.assertIn('P95', steps[0]['stop_reason'])
        self.assertFalse(info['capacity']['supported'])
        self.assertTrue(any('首档' in n for n in info['verdict']))

    def test_auto_mode_users_dimension(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        journey_path = os.path.join(tmp.name, 'journeys.json')
        Path(journey_path).write_text(json.dumps({
            'journeys': [{'label': '单接口', 'weight': 1, 'requests': ['股票行情']}],
        }, ensure_ascii=False), encoding='utf-8')
        _, result, info, _ = self._run(
            '--mode', 'auto', '--auto-dimension', 'users', '--users', '20',
            '--auto-start', '5', '--auto-factor', '2', '--auto-max', '20',
            '--auto-step-seconds', '0.5', '--auto-warmup-seconds', '0',
            '--auto-refine', '1', '--slo-p95', '5000', '--slo-error-rate', '10',
            '--think', '0.1', '--think-dist', 'fixed', '--journeys', journey_path,
            '--no-compare')
        steps = result['steps']
        self.assertEqual([s['target_users'] for s in steps], [5, 10, 20])
        self.assertTrue(all(s['passed'] for s in steps))
        self.assertEqual(result['config']['auto']['dimension'], 'users')
        self.assertEqual(info['capacity']['dimension'], 'users')
        self.assertEqual(info['capacity']['best_target'], 20)
        self.assertEqual(info['capacity']['safe_target'], 16)
        self.assertTrue(any('服务器性能上限约 20 并发用户' in n for n in info['verdict']))
        md = Path(info['paths']['markdown']).read_text(encoding='utf-8')
        self.assertIn('并发用户（真实页面行为流）', md)
        self.assertIn('5 用户', md)

    def test_auto_mode_refines_between_pass_and_fail(self):
        reporter = ListReporter()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = parse_args(
            self.base_url, '--report-dir', tmp.name,
            '--mode', 'auto', '--users', '20', '--auto-start', '5',
            '--auto-factor', '2', '--auto-max', '80', '--auto-step-seconds', '0.5',
            '--auto-warmup-seconds', '0', '--auto-refine', '2',
            '--slo-p95', '1000', '--slo-error-rate', '10', '--no-compare')
        session = lt.prepare_session(args, reporter)
        # 前 5 个请求正常，之后全部 503 → 5 RPS 档通过、10 RPS 档错误率超标
        self.server.served = 0
        self.server.fail_after = 5
        stats = lt.Stats()
        stats.started_at = __import__('time').time()
        token_holder = {'token': session.token, 'lock': threading.Lock(),
                        'credentials': (session.username, session.password)}
        steps = lt.run_auto_mode(session, args, stats, token_holder, reporter,
                                 threading.Event())
        stats.ended_at = __import__('time').time()
        self.assertEqual([(s['kind'], s['target_rps']) for s in steps],
                         [('coarse', 5.0), ('coarse', 10.0), ('refine', 7.5), ('refine', 6.2)])
        self.assertTrue(steps[0]['passed'])
        self.assertFalse(steps[1]['passed'])
        self.assertIn('错误率', steps[1]['stop_reason'])
        self.assertTrue(all(not s['passed'] for s in steps[2:]))
        self.assertEqual(steps[2]['refine_range'], [5.0, 10.0])
        config = {'mode': 'auto', 'auto': {'dimension': 'rps'}}
        cap = lt.capacity_summary(steps, config)
        self.assertTrue(cap['supported'])
        self.assertEqual(cap['best_target'], 5.0)
        self.assertEqual(cap['limit_target'], 6.2)
        self.assertIn('服务端错误', cap['bottleneck'])
        self.assertEqual(cap['safe_target'], 4.0)

    def test_learn_logs_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, result, info, reporter = self._run(
                '--mode', 'requests', '--users', '2', '--requests', '20',
                '--think', '0', '--think-dist', 'fixed', '--learn-logs', '7',
                '--no-compare', report_dir=tmp)
            session_config = result['config']
            self.assertIn('网络日志', session_config['traffic'])
            journeys = {j['label'] for j in result['traffic_summary']}
            self.assertIn('合同业务', journeys)
            self.assertNotIn('日志审计', journeys)
            profiles = [n for n in os.listdir(tmp) if n.startswith('profile_') and n.endswith('.json')]
            self.assertEqual(len(profiles), 1)
            profile = json.loads(Path(tmp, profiles[0]).read_text(encoding='utf-8'))
            self.assertEqual(profile['samples'], 4)
            self.assertEqual(profile['roles']['PLAYER'], 1.0)
        logs = '\n'.join(reporter.logs)
        self.assertIn('日志角色占比', logs)

    def test_baseline_auto_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, first, _ = self._run(
                '--mode', 'duration', '--users', '2', '--duration', '0.25',
                '--think', '0', '--think-dist', 'fixed', report_dir=tmp)
            self.assertIsNone(first['compare'])
            _, _, second, _ = self._run(
                '--mode', 'duration', '--users', '2', '--duration', '0.25',
                '--think', '0', '--think-dist', 'fixed', report_dir=tmp)
            self.assertIsNotNone(second['compare'])
            self.assertEqual(second['compare']['config_diffs'], [])
            md = Path(second['paths']['markdown']).read_text(encoding='utf-8')
            self.assertIn('## 与上次对比', md)

    def test_analyze_logs_report(self):
        self.server.log_rows = [
            _log_row('/api/competitions/1/contracts', duration=20, user_id=2, username='stu'),
            _log_row('/api/competitions/1/contracts', duration=30, user_id=2, username='stu'),
            _log_row('/api/competitions/1/contracts', duration=35, user_id=2, username='stu'),
            _log_row('/api/competitions/1/contracts', duration=40, user_id=2, username='stu'),
            _log_row('/api/competitions/1/contracts', duration=1500, status=500,
                     user_id=2, username='stu'),
            _log_row('/api/competitions/1/stock/stocks', duration=30, user_id=2, username='stu'),
            _log_row('/api/competitions/1/stock/stocks', duration=40, user_id=1, username='admin'),
            _log_row('/api/logs/network', duration=10, user_id=2, username='stu'),
        ]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = lt.build_parser().parse_args([
            '--base-url', self.base_url, '--username', 'admin', '--password', 'pw',
            '--analyze-logs', '7', '--report-dir', tmp.name, '--yes', '--no-save'])
        lt.prompt_analyze_if_missing(args)
        self.assertIsNone(lt.validate_analyze_args(args))
        reporter = ListReporter()
        info = lt.run_log_analysis(args, reporter)
        self.assertEqual(info['kind'], 'analyze')
        analysis = info['analysis']
        self.assertEqual(analysis['samples'], 7)          # 排除 /api/logs/network 自身
        self.assertEqual(analysis['overview']['status_groups']['5xx'], 1)
        self.assertEqual(analysis['overview']['roles']['PLAYER'], round(6 / 7, 4))
        self.assertEqual(analysis['overview']['roles']['SUPERUSER'], round(1 / 7, 4))
        self.assertTrue(any('5xx' in item['title'] for item in analysis['anomalies']))
        self.assertTrue(any('--mode auto' in text for text in analysis['suggestions']))
        paths = info['paths']
        for key in ('markdown', 'html', 'json'):
            self.assertTrue(os.path.exists(paths[key]), key)
        md = Path(paths['markdown']).read_text(encoding='utf-8')
        self.assertIn('# 网络日志分析报告', md)
        self.assertIn('关键发现', md)
        self.assertIn('慢接口', md)
        html = Path(paths['html']).read_text(encoding='utf-8')
        self.assertIn('<svg', html)
        saved = json.loads(Path(paths['json']).read_text(encoding='utf-8'))
        self.assertEqual(saved['analysis']['samples'], 7)
        self.assertTrue(any('网络日志分析' in line for line in reporter.logs))

    def test_weights_file_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            weights_path = os.path.join(tmp, 'w.json')
            Path(weights_path).write_text(
                json.dumps({'合同列表': 3, '股票行情': 2}, ensure_ascii=False), encoding='utf-8')
            session, result, _, _ = self._run(
                '--mode', 'requests', '--users', '2', '--requests', '20',
                '--think', '0', '--think-dist', 'fixed', '--weights', weights_path,
                '--no-compare', report_dir=tmp)
            self.assertIn('接口权重', session.traffic.description)
            self.assertEqual(result['summary']['total'], 20)


if __name__ == '__main__':
    unittest.main(verbosity=2)
