"""区域字段值批量接口：区域总览一次拉取多个区域的可见字段值（去 N+1 请求）。"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.fiscal.models import FiscalYear
from apps.competition.regions.models import Region, RegionField, RegionFieldValue
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_region_batch'
register_competition_db(ALIAS)


class RegionFieldValuesBatchTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='区域批量赛', code='RBATCH', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.east = Region.objects.create(name='华东')
        self.north = Region.objects.create(name='华北')
        RegionField.objects.create(
            field_key='market_capacity', name='市场容量',
            field_type=RegionField.FieldType.NUMBER, default_value=100)
        RegionField.objects.create(
            field_key='hidden_field', name='隐藏字段',
            field_type=RegionField.FieldType.NUMBER, default_value=1, visible=False)
        self.year = FiscalYear.objects.create(year=1, status=FiscalYear.Status.OPEN)
        RegionFieldValue.objects.create(
            region=self.east, field_key='market_capacity', fiscal_year=None, value=150)
        RegionFieldValue.objects.create(
            region=self.east, field_key='market_capacity', fiscal_year=self.year, value=220)
        self.player = get_user_model().objects.create_user(
            username='rb_player', password='x' * 12, email='rb_player@test.local')
        CompetitionMembership.objects.create(
            user=self.player, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)
        self.client = APIClient()

    def tearDown(self):
        ctx.clear_request_context()

    def _url(self):
        return f'/api/competitions/{self.cid}/regions/field-values'

    def _get(self, names):
        self.client.force_authenticate(self.player)
        return self.client.get(self._url(), {'names': json.dumps(names, ensure_ascii=False)})

    def test_batch_returns_values_per_region_with_defaults(self):
        resp = self._get(['华东', '华北', '不存在区域'])
        self.assertEqual(resp.status_code, 200, resp.content)
        values = resp.json()['values']
        self.assertEqual(set(values), {'华东', '华北', '不存在区域'})
        east_fields = {f['key']: f for f in values['华东']}
        self.assertEqual(set(east_fields), {'market_capacity'})  # 隐藏字段不返回
        self.assertEqual(east_fields['market_capacity']['value'], 220)  # 进行中财年覆盖历史行
        self.assertEqual(values['华北'][0]['value'], 100)  # 默认值
        self.assertEqual(values['不存在区域'][0]['value'], 100)

    def test_batch_rejects_malformed_names(self):
        self.client.force_authenticate(self.player)
        resp = self.client.get(self._url(), {'names': 'not-json'})
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get(self._url(), {'names': json.dumps({'a': 1})})
        self.assertEqual(resp.status_code, 400)

    def test_batch_requires_authentication(self):
        resp = self.client.get(self._url(), {'names': '[]'})
        self.assertIn(resp.status_code, (401, 403))
