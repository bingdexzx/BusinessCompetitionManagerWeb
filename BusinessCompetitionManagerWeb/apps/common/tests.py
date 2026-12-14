"""公共层单测：脱敏、设备解析、中间件输入校验。"""

from io import BytesIO

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from openpyxl import load_workbook

from apps.common import context as ctx
from apps.common.devices import UNKNOWN_DEVICE, localize_snapshot, parse_user_agent
from apps.common.middleware import NetworkLogMiddleware, _parse_competition_id
from apps.common.redaction import REDACTED, digest, redact
from apps.common.xlsx import xlsx_response


class RedactionTests(SimpleTestCase):
    def test_sensitive_keys_redacted(self):
        data = {
            'username': 'alice',
            'password': 'p@ss',
            'token': 'abc',
            'Authorization': 'Bearer x',
            'invite_code': 'XYZ',
            'nested': {'secret_key': 's', 'ok': 1},
        }
        out = redact(data)
        self.assertEqual(out['username'], 'alice')
        self.assertEqual(out['password'], REDACTED)
        self.assertEqual(out['token'], REDACTED)
        self.assertEqual(out['Authorization'], REDACTED)
        self.assertEqual(out['invite_code'], REDACTED)
        self.assertEqual(out['nested']['secret_key'], REDACTED)
        self.assertEqual(out['nested']['ok'], 1)

    def test_digest_json_body(self):
        text = digest(b'{"username": "a", "password": "raw"}')
        self.assertIn(REDACTED, text)
        self.assertNotIn('raw', text)

    def test_digest_unparsed_text_never_stored(self):
        self.assertTrue(digest('password=raw&x=1').startswith('<unparsed'))


class DeviceParseTests(SimpleTestCase):
    def test_windows_chrome(self):
        parsed = parse_user_agent(
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
            '(KHTML, like Gecko) Chrome/120.0 Safari/537.36'
        )
        self.assertEqual(parsed['os'], 'Windows 10/11')
        self.assertEqual(parsed['browser'], 'Chrome')

    def test_unknown(self):
        parsed = parse_user_agent('')
        self.assertEqual(parsed['os'], UNKNOWN_DEVICE)
        self.assertEqual(parsed['browser'], UNKNOWN_DEVICE)
        self.assertEqual(UNKNOWN_DEVICE, '未知')
        # 存量数据里的 'Unknown' 展示时也要变成中文
        self.assertEqual(localize_snapshot({'os': 'Unknown', 'browser': ''})['browser'], '未知')


class MiddlewareInputTests(SimpleTestCase):
    def test_huge_competition_header_is_ignored(self):
        self.assertIsNone(_parse_competition_id('9' * 5000))

    def test_competition_id_is_ascii_digits_only(self):
        self.assertEqual(_parse_competition_id('123'), 123)
        self.assertIsNone(_parse_competition_id('²'))
        self.assertIsNone(_parse_competition_id(''))
        self.assertIsNone(_parse_competition_id('123x'))

    def test_oversized_trace_id_is_replaced(self):
        request = RequestFactory().get('/api/anything', HTTP_X_TRACE_ID='A' * 65)
        middleware = NetworkLogMiddleware(lambda _request: HttpResponse())
        middleware.process_request(request)
        trace_id = ctx.get_trace_id()
        ctx.clear_request_context()
        self.assertNotEqual(trace_id, 'A' * 65)
        self.assertEqual(len(trace_id), 32)

    def test_valid_trace_id_is_kept(self):
        request = RequestFactory().get('/api/anything', HTTP_X_TRACE_ID='trace-1:abc')
        middleware = NetworkLogMiddleware(lambda _request: HttpResponse())
        middleware.process_request(request)
        self.assertEqual(ctx.get_trace_id(), 'trace-1:abc')
        ctx.clear_request_context()


class XlsxExportTests(SimpleTestCase):
    def test_formula_like_cells_are_stored_as_text(self):
        response = xlsx_response(
            filename='test.xlsx',
            sheet='测试',
            headers=['名称'],
            rows=[['=HYPERLINK("http://example.invalid/","点我")']],
        )
        workbook = load_workbook(BytesIO(response.content))
        cell = workbook.active['A2']
        self.assertTrue(cell.value.startswith('='))
        self.assertEqual(cell.data_type, 's')
