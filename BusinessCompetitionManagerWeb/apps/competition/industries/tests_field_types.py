"""产业字段类型：字典(DICT)/列表(LIST)的默认值归一与插件校验。"""

from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.competition.industries.models import IndustryField
from apps.competition.industries.services import TYPE_MAP, _normalize_default
from plugins_runtime.loader import validate_industry_plugin


def _module(fields):
    return SimpleNamespace(
        INDUSTRY_KEY='container_industry',
        INDUSTRY_NAME='容器字段产业',
        FIELDS=fields,
    )


class IndustryFieldTypeTests(SimpleTestCase):
    def test_type_map_contains_containers(self):
        self.assertEqual(TYPE_MAP['DICT'], IndustryField.FieldType.DICT)
        self.assertEqual(TYPE_MAP['LIST'], IndustryField.FieldType.LIST)
        self.assertEqual(TYPE_MAP['BOOLEAN'], IndustryField.FieldType.BOOL)

    def test_normalize_container_defaults(self):
        self.assertEqual(
            _normalize_default(IndustryField.FieldType.DICT, '{"A": 1}'), {'A': 1})
        self.assertEqual(
            _normalize_default(IndustryField.FieldType.LIST, '[1, 2]'), [1, 2])
        self.assertEqual(_normalize_default(IndustryField.FieldType.DICT, 'bad'), {})
        self.assertEqual(_normalize_default(IndustryField.FieldType.LIST, 'bad'), [])
        self.assertIsNone(_normalize_default(IndustryField.FieldType.DICT, None))

    def test_validate_accepts_container_fields(self):
        problems = validate_industry_plugin(_module([
            {'key': 'guquan', 'name': '股权结构', 'type': 'DICT', 'table': 'entity'},
            {'key': 'tags', 'name': '标签', 'type': 'LIST', 'table': 'entity'},
        ]))
        self.assertEqual(problems, [])

    def test_validate_rejects_unknown_type_and_non_number_formula(self):
        problems = validate_industry_plugin(_module([
            {'key': 'bad', 'name': '未知', 'type': 'OBJECT', 'table': 'entity'},
            {'key': 'tags', 'name': '标签', 'type': 'LIST', 'table': 'entity',
             'formula': 'a + b'},
        ]))
        self.assertTrue(any('type 非法' in item for item in problems), problems)
        self.assertTrue(any('只有 NUMBER 字段可以写 formula' in item for item in problems),
                        problems)
