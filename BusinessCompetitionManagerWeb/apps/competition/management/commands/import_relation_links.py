"""按 JSON 文件批量建立动态数据关系（配比 / 前置依赖 / 燃料等任意关系键）。

数据管理的原生文件导入只覆盖「记录」（CSV/XLSX），关系需要本命令补导：
    python manage.py import_relation_links --competition <cid> --file relations.json --apply

JSON 结构：{"links": [{"relation": "parts.materials", "from": "记录A",
                        "to": "记录B", "attrs": {"ratio": 1.0}}, ...]}
按「关系键 + 两端记录名」建立链接；已存在的关系跳过（幂等），两端缺记录计入 errors。
默认只输出报告，`--apply` 才写库。
"""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.common import context as ctx
from apps.competition import provisioning
from apps.competition.basedata import dataschema as svc
from apps.competition.basedata.models import DataModelRelationType
from apps.global_.competitions.models import Competition


class Command(BaseCommand):
    help = '按 JSON 文件批量建立动态数据关系（幂等；默认只报告，--apply 写库）'

    def add_arguments(self, parser):
        parser.add_argument('--competition', required=True, metavar='CID_OR_DB',
                            help='比赛 id 或比赛库名')
        parser.add_argument('--file', required=True, metavar='JSON',
                            help='关系定义 JSON 文件路径')
        parser.add_argument('--apply', action='store_true', help='真正写库（默认只输出报告）')

    def handle(self, *args, **options):
        path = Path(options['file'])
        if not path.exists():
            raise CommandError(f'文件不存在：{path}')
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
        except ValueError as exc:
            raise CommandError(f'JSON 解析失败：{exc}') from None
        links = doc.get('links') if isinstance(doc, dict) else None
        if not isinstance(links, list):
            raise CommandError('JSON 需包含 {"links": [...]} 数组')

        market = options['competition']
        competition = Competition.objects.using('default').filter(pk=market).first() \
            if str(market).isdigit() else None
        if competition is None:
            competition = Competition.objects.using('default').filter(db_name=market).first()
        if competition is None:
            raise CommandError(f'找不到比赛：{market}')

        alias = provisioning.ensure_competition_db(competition.db_name)
        previous = ctx.get_competition_id(), ctx.get_competition_alias()
        ctx.set_competition_context(competition.id, alias)
        try:
            report = self._run(links, apply=bool(options['apply']))
        finally:
            if previous[1]:
                ctx.set_competition_context(*previous)
            else:
                ctx.clear_request_context()

        for item in report['errors']:
            self.stderr.write(self.style.ERROR(f'  ✗ {item}'))
        self.stdout.write(
            f"关系导入{'完成' if options['apply'] else '报告'}：共 {report['total']} 条，"
            f"新建 {report['created']}，已存在跳过 {report['skipped']}，"
            f"缺失 {report['missing']}，错误 {len(report['errors'])}")

    def _run(self, links: list, *, apply: bool) -> dict:
        report = {'total': len(links), 'created': 0, 'skipped': 0,
                  'missing': 0, 'errors': []}
        relation_cache = {}
        record_cache = {}

        def relation_type(key):
            if key not in relation_cache:
                relation_cache[key] = DataModelRelationType.objects.filter(
                    key=key, is_active=True).first()
            return relation_cache[key]

        def record(type_key, name):
            cache_key = (type_key, name)
            if cache_key not in record_cache:
                record_cache[cache_key] = svc.record_by_name(type_key, name)
            return record_cache[cache_key]

        def link_exists(rel, from_rec, to_rec) -> bool:
            for link in svc.links_for_record(from_rec):
                if link.get('relationKey') != rel.key:
                    continue
                if ((link.get('fromRecord') or {}).get('id') == from_rec.pk
                        and (link.get('toRecord') or {}).get('id') == to_rec.pk):
                    return True
            return False

        for index, item in enumerate(links, start=1):
            if not isinstance(item, dict):
                report['errors'].append(f'第 {index} 条不是对象')
                continue
            rel_key = str(item.get('relation') or '')
            from_name = str(item.get('from') or '')
            to_name = str(item.get('to') or '')
            attrs = item.get('attrs') if isinstance(item.get('attrs'), dict) else {}
            rel = relation_type(rel_key)
            if rel is None:
                report['errors'].append(
                    f'第 {index} 条：关系定义不存在或已停用：{rel_key}')
                continue
            from_rec = record(rel.from_type_key, from_name)
            to_rec = record(rel.to_type_key, to_name)
            if from_rec is None or to_rec is None:
                report['missing'] += 1
                lacked = '、'.join(
                    name for name, rec in ((from_name, from_rec), (to_name, to_rec))
                    if rec is None)
                report['errors'].append(
                    f'第 {index} 条（{rel_key} {from_name} → {to_name}）：缺少记录 {lacked}')
                continue
            if not apply:
                # 报告模式只读预检，不写库
                if link_exists(rel, from_rec, to_rec):
                    report['skipped'] += 1
                else:
                    report['created'] += 1
                continue
            try:
                svc.create_relation_link(rel, from_rec, to_rec, attrs)
            except svc.DataSchemaConflict:
                report['skipped'] += 1
                continue
            except svc.DataSchemaError as exc:
                report['errors'].append(
                    f'第 {index} 条（{rel_key} {from_name} → {to_name}）：{exc}')
                continue
            report['created'] += 1
        return report
