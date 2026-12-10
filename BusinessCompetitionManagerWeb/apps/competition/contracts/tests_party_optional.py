"""PARTY_ROLES[].optional 与 INPUT_SCHEMA.max / LIST 行字段 max 的校验。"""

from unittest import mock

from django.test import SimpleTestCase

from apps.competition.contracts import engine


class _OptionalPartyModule:
    PARTY_ROLES = [
        {'role': 'BUYER', 'label': '买方'},
        {'role': 'SELLER', 'label': '卖方'},
        {'role': 'GUARANTOR', 'label': '担保方', 'optional': True},
    ]
    INPUT_SCHEMA = [
        {'key': 'quantity', 'label': '数量', 'type': 'NUMBER', 'min': 1, 'max': 10},
    ]


PARTIES = [
    {'role': 'BUYER', 'companyId': 1},
    {'role': 'SELLER', 'companyId': 2},
]


class OptionalPartyTests(SimpleTestCase):
    def test_optional_party_can_be_missing(self):
        problems = engine._validate_inputs(
            _OptionalPartyModule, PARTIES, {'quantity': 3})
        self.assertEqual(problems, [])

    def test_required_party_missing_is_rejected(self):
        problems = engine._validate_inputs(
            _OptionalPartyModule, PARTIES[:1], {'quantity': 3})
        self.assertTrue(any('缺少必选参与方' in p and '卖方' in p for p in problems), problems)

    def test_import_can_skip_party_completeness(self):
        """导入草稿允许参与方不齐（提交时才校验必选参与方）。"""
        problems = engine._validate_inputs(
            _OptionalPartyModule, PARTIES[:1], {'quantity': 3},
            require_party_roles=False)
        self.assertEqual(problems, [])

    def test_max_is_enforced(self):
        problems = engine._validate_inputs(
            _OptionalPartyModule, PARTIES, {'quantity': 11})
        self.assertTrue(any('大于最大值 10' in p for p in problems), problems)

    def test_value_at_max_passes(self):
        problems = engine._validate_inputs(
            _OptionalPartyModule, PARTIES, {'quantity': 10})
        self.assertEqual(problems, [])


class ListSubFieldMaxTests(SimpleTestCase):
    def test_list_row_field_max(self):
        schema = {
            'key': 'materials', 'label': '原料清单', 'type': 'LIST:materials',
            'fields': [{'key': 'quantity', 'label': '数量', 'type': 'NUMBER',
                        'min': 1, 'max': 5}],
        }
        rows = [{'item': '铁', 'quantity': 9}]
        problems = engine._validate_list_input(schema, rows)
        self.assertTrue(any('大于最大值 5' in p for p in problems), problems)

    @mock.patch.object(engine, '_ref_exists', return_value=True)
    def test_list_row_field_within_max(self, _ref_exists):
        schema = {
            'key': 'materials', 'label': '原料清单', 'type': 'LIST:materials',
            'fields': [{'key': 'quantity', 'label': '数量', 'type': 'NUMBER',
                        'min': 1, 'max': 5}],
        }
        rows = [{'item': '铁', 'quantity': 3}]
        self.assertEqual(engine._validate_list_input(schema, rows), [])
