"""PARTY_ROLES[].optional、普通输入 min/max 与 LIST 数量校验。"""

from unittest import mock

from django.test import SimpleTestCase

from apps.competition.contracts import engine, inputs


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


class ListQuantityTests(SimpleTestCase):
    schema = {
        'key': 'materials', 'label': '原料清单', 'type': 'LIST:materials',
        'itemLabel': '原料',
    }

    @mock.patch.object(
        inputs, '_selection_item',
        return_value={'id': 1, 'name': '铁', 'data': {}})
    def test_positive_quantity_passes(self, _selection_item):
        rows = [{'id': 1, 'name': '铁', 'quantity': 3}]
        self.assertEqual(engine._validate_list_input(self.schema, rows), [])

    @mock.patch.object(
        inputs, '_selection_item',
        return_value={'id': 1, 'name': '铁', 'data': {}})
    def test_non_positive_quantity_rejected(self, _selection_item):
        rows = [{'id': 1, 'name': '铁', 'quantity': 0}]
        problems = engine._validate_list_input(self.schema, rows)
        self.assertTrue(any('数量必须大于 0' in p for p in problems), problems)

    def test_quantity_is_required(self):
        rows = [{'id': 1, 'name': '铁'}]
        problems = engine._validate_list_input(self.schema, rows)
        self.assertTrue(any('数量' in p for p in problems), problems)
