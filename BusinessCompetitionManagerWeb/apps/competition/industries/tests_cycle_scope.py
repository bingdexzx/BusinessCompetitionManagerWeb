"""公式环检测作用域测试（拷问决策②）：依赖图为全局图，节点 (industry_key, field_key)，
「产业字段 ↔ 共享字段」的跨组环能检出且保留同名隔离；同产业环的返回格式保持平铺键不变。
"""

from django.test import TestCase

from apps.common import context as ctx
from apps.competition.industries.models import IndustryField
from apps.competition.industries.services import flag_formula_cycles
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class CrossIndustryCycleTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='环检测作用域赛', code='CYS', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)

    @staticmethod
    def _owned(key, industry, formula, plugin_key=None):
        return IndustryField.objects.create(
            field_key=key, name=key, field_type='NUMBER',
            industry_key=industry, plugin_key=plugin_key or industry,
            is_calculated=True, formula=formula)

    @staticmethod
    def _shared(key, formula, plugin_key=None):
        return IndustryField.objects.create(
            field_key=key, name=key, field_type='NUMBER',
            industry_key='', plugin_key=plugin_key or '',
            is_calculated=True, formula=formula)

    def test_owned_shared_cross_group_cycle_is_flagged(self):
        # 产业 A 的 a 引用共享 s，共享 s 又引用产业 A 的 a：跨组环（旧实现漏检）
        a = self._owned('a', 'cycA', 's + 1')
        s = self._shared('s', 'a + 1', plugin_key='cycA')
        cycles = flag_formula_cycles()
        self.assertEqual(len(cycles), 1)
        # 跨组环用限定名：产业字段 'cycA/a'，共享字段 '/s'
        self.assertCountEqual(cycles[0], ['cycA/a', '/s'])
        a.refresh_from_db()
        s.refresh_from_db()
        self.assertTrue(a.meta.get('formulaCycle'))
        self.assertTrue(s.meta.get('formulaCycle'))

    def test_same_industry_cycle_keeps_plain_key_format(self):
        self._owned('a', 'cycB', 'b + 1')
        self._owned('b', 'cycB', 'a + 1')
        cycles = flag_formula_cycles()
        self.assertEqual(cycles, [['a', 'b']])

    def test_chain_through_shared_field_without_cycle_not_flagged(self):
        # 产业字段 → 共享字段 → 另一产业字段：无环，不标记
        self._owned('base', 'cycC', '1', plugin_key='cycC')
        self._shared('s', 'base + 1', plugin_key='cycC')
        self._owned('final', 'cycD', 's * 2', plugin_key='cycD')
        cycles = flag_formula_cycles()
        self.assertEqual(cycles, [])
        for field in IndustryField.objects.all():
            self.assertFalse((field.meta or {}).get('formulaCycle'), field.field_key)

    def test_shared_field_visible_only_to_owner_industry(self):
        # 共享字段 plugin_key=cycE 只对产业 E 可见：产业 F 引用同名共享字段不成边
        self._shared('s', 'x + 1', plugin_key='cycE')
        self._owned('x', 'cycE', '1')
        f_owned = self._owned('f', 'cycF', 's + 1')
        flag_formula_cycles()
        f_owned.refresh_from_db()
        self.assertFalse(f_owned.meta.get('formulaCycle'))
